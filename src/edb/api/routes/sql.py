"""SQL API routes for eDB."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.api.validation import FiniteJSONObject, PageLimit, PageOffset
from edb.auth.models import Permission

router = APIRouter()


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
    limit: Annotated[PageLimit, Field(strict=True)] | None = None
    offset: Annotated[PageOffset, Field(strict=True)] | None = None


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

    try:
        params = tuple(request.params) if request.params else ()
        result = state.database.sql.execute_raw(request.sql, params)
        if state.database.engine.conn.in_transaction:
            # A raw BEGIN/SAVEPOINT would leave this worker's connection in an
            # open transaction, silently swallowing every later commit on it.
            state.database.engine.rollback()
            raise ValueError("Transaction control statements are not allowed via /sql/execute")
        state.audit.log(
            event_type="query",
            action="sql_execute",
            user_id=user.get("sub"),
            username=user.get("username"),
            details={"sql": request.sql[:200]},
        )
        # QueryResult is a plain dataclass (not pydantic), so serialize
        # with dataclasses.asdict.
        return cast(dict[str, Any], asdict(result))
    except Exception as e:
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
        state.audit.log(
            event_type="schema",
            action="table_created",
            user_id=user.get("sub"),
            details={"table": request.name},
        )
        return {"message": f"Table '{request.name}' created"}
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
    try:
        result = state.database.sql.select(table_name, limit=limit, offset=offset)
        # select() always returns QueryResult; no hasattr fallback needed.
        return {"columns": result.columns, "rows": result.rows, "row_count": len(result.rows)}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/tables/{table_name}/select")
def select_from_table(
    table_name: str,
    request: SelectRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    """Select rows from a table with filtering."""
    _reject_internal_table(table_name)
    try:
        result = state.database.sql.select(
            table=table_name,
            columns=request.columns,
            where=request.where,
            order_by=request.order_by,
            limit=request.limit,
            offset=request.offset,
        )
        return {"columns": result.columns, "rows": result.rows, "row_count": len(result.rows)}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/tables/{table_name}/insert")
def insert_into_table(
    table_name: str,
    request: InsertRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Insert a row into a table."""
    _reject_internal_table(table_name)
    try:
        result = state.database.sql.insert(table_name, request.data)
        state.audit.log(
            event_type="query",
            action="sql_insert",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"last_row_id": result.last_row_id, "affected_rows": 1}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.put("/tables/{table_name}/update")
def update_table(
    table_name: str,
    request: UpdateRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Update rows in a table."""
    _reject_internal_table(table_name)
    try:
        result = state.database.sql.update(table_name, request.data, request.where)
        state.audit.log(
            event_type="query",
            action="sql_update",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"affected_rows": result.affected_rows}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.delete("/tables/{table_name}/delete")
def delete_from_table(
    table_name: str,
    request: DeleteRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_DELETE))],
) -> dict[str, Any]:
    """Delete rows from a table."""
    _reject_internal_table(table_name)
    try:
        result = state.database.sql.delete(table_name, request.where)
        state.audit.log(
            event_type="query",
            action="sql_delete",
            user_id=user.get("sub"),
            details={"table": table_name},
        )
        return {"affected_rows": result.affected_rows}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


def _reject_internal_table(table_name: str) -> None:
    """Refuse eDB's own tables (_edb_users, _edb_audit_log, _kv, ...).

    Every internal table name starts with "_" and list_tables() already hides
    them; reaching one through these generic routes would expose password
    hashes and the audit log. SQLite's own tables (sqlite_sequence, created by
    the audit log's AUTOINCREMENT) are internal too. Called before each route's
    try block, whose blanket except would otherwise turn this 403 into a 400.
    """
    if table_name.startswith("_") or table_name.lower().startswith("sqlite_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Table '{table_name}' is internal and cannot be accessed",
        )
