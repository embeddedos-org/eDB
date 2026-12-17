"""SQL API routes for eDB."""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.api.validation import (
    BodyPageLimit,
    BodyPageOffset,
    FiniteJSONObject,
    PageLimit,
    PageOffset,
)
from edb.auth.models import Permission
from edb.core.engine import StoredTextError

router = APIRouter()

# For each SQLite authorizer action that names a table, which of its two
# arguments holds the table's name.
_TABLE_ARGUMENT = {
    sqlite3.SQLITE_READ: 0,
    sqlite3.SQLITE_INSERT: 0,
    sqlite3.SQLITE_UPDATE: 0,
    sqlite3.SQLITE_DELETE: 0,
    sqlite3.SQLITE_CREATE_TABLE: 0,
    sqlite3.SQLITE_CREATE_TEMP_TABLE: 0,
    sqlite3.SQLITE_DROP_TABLE: 0,
    sqlite3.SQLITE_DROP_TEMP_TABLE: 0,
    sqlite3.SQLITE_ANALYZE: 0,
    sqlite3.SQLITE_CREATE_INDEX: 1,
    sqlite3.SQLITE_CREATE_TEMP_INDEX: 1,
    sqlite3.SQLITE_DROP_INDEX: 1,
    sqlite3.SQLITE_DROP_TEMP_INDEX: 1,
    sqlite3.SQLITE_ALTER_TABLE: 1,
}
# A view or trigger runs later, through routes that do not check what it reads
# or writes, so it could reach an internal table this check refuses.
_VIEW_OR_TRIGGER = {
    sqlite3.SQLITE_CREATE_VIEW,
    sqlite3.SQLITE_CREATE_TEMP_VIEW,
    sqlite3.SQLITE_CREATE_TRIGGER,
    sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
}
# Pragmas that only read a schema, so may be given an argument (a table or
# index name, or a row limit). Any other pragma given a value changes a
# setting of this worker's long-lived connection, such as foreign_keys = OFF,
# for every later request it serves, and is refused.
_READ_ONLY_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "table_list",
    "index_list",
    "index_info",
    "index_xinfo",
    "foreign_key_list",
    "foreign_key_check",
    "integrity_check",
    "quick_check",
}
# SQLite writes its schema table itself for every CREATE, DROP and ALTER, and
# reading it shows names and definitions only, never rows.
_SCHEMA_TABLES = {"sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema"}


class _RawSQLGuard:
    """SQLite authorizer for POST /sql/execute and the table routes (eDB#278).

    Refuses every read or write of an internal table (see
    _reject_internal_table()) however the statement names it: quoted, in
    another case, in a subquery or in the body of a trigger. Also refuses
    creating a view or trigger, ATTACH, DETACH and VACUUM, and setting a pragma
    (see _READ_ONLY_PRAGMAS). Dropping an existing view or trigger is allowed,
    so an admin can remove one created before this check (eDB#278). SQLite
    calls it while preparing each statement; ``refused`` keeps the reason for
    the 403.
    """

    def __init__(self) -> None:
        self.refused: str | None = None
        # One guard serves one call of execute_raw(), and sqlite3 runs only one
        # statement per execute() call, so this flag cannot carry over from a
        # DROP TABLE into a later statement. SQLite reports the DROP TABLE
        # before the reads and deletes it does on sqlite_sequence
        # (test_a_table_of_ones_own_keeps_working pins that order).
        self._dropping_a_user_table = False

    def __call__(
        self, action: int, arg1: str | None, arg2: str | None, db: str | None, trigger: str | None
    ) -> int:
        if action in _VIEW_OR_TRIGGER:
            self.refused = "Views and triggers cannot be created through /sql/execute"
            return sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            # ATTACH would open, or create, any file the server can reach.
            # VACUUM attaches a temporary database and copies every table into
            # it, eDB's included, so it arrives here too and is refused with it.
            self.refused = "ATTACH, DETACH and VACUUM are not allowed through /sql/execute"
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA:
            name = (arg1 or "").lower()
            if name == "writable_schema" or (arg2 is not None and name not in _READ_ONLY_PRAGMAS):
                self.refused = f"PRAGMA {name} cannot be set through /sql/execute"
                return sqlite3.SQLITE_DENY
        index = _TABLE_ARGUMENT.get(action)
        table = None if index is None else (arg1, arg2)[index]
        if table is None or table.lower() in _SCHEMA_TABLES:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_DROP_TABLE and not _is_internal_table(table):
            self._dropping_a_user_table = True
        if (
            action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_DELETE)
            and table.lower() == "sqlite_sequence"
            and self._dropping_a_user_table
        ):
            # Dropping an AUTOINCREMENT table makes SQLite find and delete its
            # counter there.
            return sqlite3.SQLITE_OK
        if _is_internal_table(table):
            self.refused = f"Table '{table}' is internal and cannot be accessed"
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK


@contextmanager
def _guarded(state: AppState, guard: _RawSQLGuard) -> Iterator[None]:
    """Run the block with ``guard`` as this connection's SQLite authorizer.

    The table routes run their store call under it too (eDB#278): a trigger
    created outside the API, by the edb sql CLI or an earlier release, runs its
    statements on an ordinary insert, update or delete, and SQLite checks those
    with the authorizer, so one that reaches an internal table is refused
    without any trigger having to be found first. Keep audit writes outside
    the block: the audit log is an internal table.
    """
    conn = state.database.engine.conn
    conn.set_authorizer(guard)
    try:
        yield
    finally:
        conn.set_authorizer(None)


def _table_route_error(
    state: AppState, user: dict[str, Any], guard: _RawSQLGuard, table: str, error: Exception
) -> HTTPException:
    """The HTTP error for a failed table-route call: 403, audited, if refused."""
    if guard.refused is None:
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    state.audit.log(
        event_type="query",
        action="sql_table_refused",
        user_id=user.get("sub"),
        username=user.get("username"),
        details={"table": table, "reason": guard.refused},
    )
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=guard.refused)


def json_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return ``rows`` with each BLOB value in the form the API answers with.

    Used by every route that returns SQL rows: the SQL routes here and eBot's.

    A BLOB column, or an expression such as randomblob(8), reads as ``bytes``,
    which JSON has no type for. The response encoder decoded them as UTF-8, so
    any other bytes were a 500, on a read of the table and on a RETURNING write
    that was already committed (eDB#463). Each becomes ``{"$base64": "..."}``,
    standard base64 of the bytes. An object rather than a bare string so that a
    BLOB cannot be taken for TEXT: every other SQL value is a JSON scalar, so
    an object in a row is always a BLOB. All bytes take this form, those that
    are valid UTF-8 too, so a value's form does not depend on its content.

    Args:
        rows: Rows as the relational store returns them. Not modified.

    Returns:
        New rows, equal to ``rows`` except that each bytes value is replaced.

    Example::

        json_rows([{"id": 1, "body": b"\x89PNG"}])
        # [{"id": 1, "body": {"$base64": "iVBORw=="}}]
    """
    return [
        {
            name: {"$base64": base64.b64encode(value).decode("ascii")}
            if isinstance(value, bytes)
            else value
            for name, value in row.items()
        }
        for row in rows
    ]


class SQLExecuteRequest(BaseModel):
    sql: str
    params: list[Any] | None = None


class CreateTableRequest(BaseModel):
    name: str
    columns: list[dict[str, Any]]


class InsertRequest(BaseModel):
    data: FiniteJSONObject


class UpdateRequest(BaseModel):
    data: FiniteJSONObject
    where: dict[str, Any]


class DeleteRequest(BaseModel):
    where: dict[str, Any]


class SelectRequest(BaseModel):
    columns: list[str] | None = None
    where: dict[str, Any] | None = None
    order_by: str | None = None
    # Strict: an int only. Without it a JSON true, 1.0 or "2" was converted and
    # passed the range check (eDB#299). Only in request bodies: a query string is
    # always text, so a strict int would refuse ?limit=5 on the GET routes.
    limit: BodyPageLimit | None = None
    offset: BodyPageOffset | None = None


@router.post("/execute")
def execute_sql(
    request: SQLExecuteRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_RAW_SQL))],
) -> dict[str, Any]:
    """Execute raw SQL (admin only: arbitrary SQL bypasses per-table RBAC)."""
    warnings = state.validator.validate_query_input({"sql": request.sql})
    if warnings:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=warnings)

    guard = _RawSQLGuard()
    try:
        params = tuple(request.params) if request.params else ()
        with _guarded(state, guard):
            result = state.database.sql.execute_raw(request.sql, params)
        if state.database.engine.conn.in_transaction:
            # A raw BEGIN/SAVEPOINT would leave this worker's connection in an
            # open transaction, silently swallowing every later commit on it.
            state.database.engine.rollback()
            raise ValueError("Transaction control statements are not allowed via /sql/execute")
        state.log_audit(
            event_type="query",
            action="sql_execute",
            user_id=user.get("sub"),
            username=user.get("username"),
            # Stripped first, so leading spaces cannot push the statement out
            # of the 200 characters kept (eDB#278).
            details={"sql": request.sql.strip()[:200]},
        )
        # QueryResult is a plain dataclass (not pydantic), so serialize
        # with dataclasses.asdict.
        return {**asdict(result), "rows": json_rows(result.rows)}
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        if guard.refused is not None:
            # A refusal is worth a record more than a success: the authorizer
            # is already removed, so this write is not refused itself.
            state.audit.log(
                event_type="query",
                action="sql_execute_refused",
                user_id=user.get("sub"),
                username=user.get("username"),
                details={"sql": request.sql.strip()[:200], "reason": guard.refused},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=guard.refused) from e
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/tables")
def create_table(
    request: CreateTableRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_CREATE_TABLE))],
) -> dict[str, str]:
    """Create a new SQL table."""
    from edb.core.models import ColumnDefinition, TableSchema

    _reject_internal_table(request.name)
    try:
        columns = [ColumnDefinition(**col) for col in request.columns]
        schema = TableSchema(name=request.name, columns=columns)
        state.database.sql.create_table(schema)
        state.log_audit(
            event_type="schema",
            action="table_created",
            user_id=user.get("sub"),
            details={"table": request.name},
        )
        return {"message": f"Table '{request.name}' created"}
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/tables")
def list_tables(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, list[str]]:
    """List all SQL tables."""
    tables = state.database.sql.list_tables()
    return {"tables": tables}


@router.get("/tables/{table_name}")
def get_table_data(
    table_name: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
    limit: PageLimit = 100,
    offset: PageOffset = 0,
) -> dict[str, Any]:
    """Get data from a table."""
    _reject_internal_table(table_name)
    _reject_view(state, table_name)
    guard = _RawSQLGuard()
    try:
        with _guarded(state, guard):
            result = state.database.sql.select(table_name, limit=limit, offset=offset)
        # select() always returns QueryResult; no hasattr fallback needed.
        return {
            "columns": result.columns,
            "rows": json_rows(result.rows),
            "row_count": len(result.rows),
        }
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise _table_route_error(state, user, guard, table_name, e) from e


@router.post("/tables/{table_name}/select")
def select_from_table(
    table_name: str,
    request: SelectRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    """Select rows from a table with filtering."""
    _reject_internal_table(table_name)
    _reject_view(state, table_name)
    guard = _RawSQLGuard()
    try:
        with _guarded(state, guard):
            result = state.database.sql.select(
                table=table_name,
                columns=request.columns,
                where=request.where,
                order_by=request.order_by,
                limit=request.limit,
                offset=request.offset,
            )
        return {
            "columns": result.columns,
            "rows": json_rows(result.rows),
            "row_count": len(result.rows),
        }
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise _table_route_error(state, user, guard, table_name, e) from e


@router.post("/tables/{table_name}/insert")
def insert_into_table(
    table_name: str,
    request: InsertRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Insert a row into a table."""
    _reject_internal_table(table_name)
    _reject_view(state, table_name)
    guard = _RawSQLGuard()
    try:
        with _guarded(state, guard):
            result = state.database.sql.insert(table_name, request.data)
        state.log_audit(
            event_type="query",
            action="sql_insert",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"last_row_id": result.last_row_id, "affected_rows": 1}
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise _table_route_error(state, user, guard, table_name, e) from e


@router.put("/tables/{table_name}/update")
def update_table(
    table_name: str,
    request: UpdateRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Update rows in a table."""
    _reject_internal_table(table_name)
    _reject_view(state, table_name)
    guard = _RawSQLGuard()
    try:
        with _guarded(state, guard):
            result = state.database.sql.update(table_name, request.data, request.where)
        state.log_audit(
            event_type="query",
            action="sql_update",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"affected_rows": result.affected_rows}
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise _table_route_error(state, user, guard, table_name, e) from e


@router.delete("/tables/{table_name}/delete")
def delete_from_table(
    table_name: str,
    request: DeleteRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_DELETE))],
) -> dict[str, Any]:
    """Delete rows from a table."""
    _reject_internal_table(table_name)
    _reject_view(state, table_name)
    guard = _RawSQLGuard()
    try:
        with _guarded(state, guard):
            result = state.database.sql.delete(table_name, request.where)
        state.log_audit(
            event_type="query",
            action="sql_delete",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"affected_rows": result.affected_rows}
    except StoredTextError:
        raise  # Damage to the database, not the request: a 500 (eDB#406).
    except Exception as e:
        raise _table_route_error(state, user, guard, table_name, e) from e


def _reject_internal_table(table_name: str) -> None:
    """Refuse eDB's own tables (_edb_users, _edb_audit_log, _kv, ...).

    Every internal table name starts with "_" and list_tables() already hides
    them; reaching one through these generic routes would expose password
    hashes and the audit log. SQLite's own tables (sqlite_sequence, created by
    the audit log's AUTOINCREMENT) are internal too. Called before each route's
    try block, whose blanket except would otherwise turn this 403 into a 400.
    """
    if _is_internal_table(table_name):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Table '{table_name}' is internal and cannot be accessed",
        )


def _is_internal_table(table_name: str) -> bool:
    """True for eDB's tables (a leading "_") and SQLite's ("sqlite_...")."""
    return table_name.startswith("_") or table_name.lower().startswith("sqlite_")


def _reject_view(state: AppState, table_name: str) -> None:
    """Refuse a name that is a view, not a table (eDB#278).

    The table routes check the name they are given, but SQLite resolves a view
    to the tables it reads, so a view over an internal table, created before
    POST /sql/execute refused views or through the edb sql CLI, would serve
    that table here. Called next to _reject_internal_table(), before each
    route's try block.
    """
    row = state.database.engine.fetchone(
        "SELECT type FROM sqlite_master WHERE name = ? COLLATE NOCASE", (table_name,)
    )
    if row is not None and row["type"] == "view":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"'{table_name}' is a view; the table routes serve tables only",
        )
