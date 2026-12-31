"""EoS eDB RelationalStore — SQL table management on top of StorageEngine."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from .engine import StorageEngine
from .json_limits import check_json_value
from .models import ColumnType, TableSchema
from .paging import check_page_arg

_TYPE_MAP = {
    ColumnType.INTEGER: "INTEGER",
    ColumnType.REAL: "REAL",
    ColumnType.TEXT: "TEXT",
    ColumnType.BLOB: "BLOB",
    ColumnType.BOOLEAN: "INTEGER",
    ColumnType.JSON: "TEXT",
}

# Table and column names cannot be bound with "?" like values can, so they are
# pasted into the SQL text. Only plain identifiers may get that far
# (SECURITY-STANDARDS.md: identifiers need an allowlist).
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Statements execute_raw() must not wrap in its own transaction (eDB#416): transaction
# control, which the API refuses after it runs, and VACUUM, ATTACH, DETACH and PRAGMA,
# which SQLite refuses or changes inside a transaction.
_UNWRAPPED = re.compile(
    r"\s*(BEGIN|SAVEPOINT|RELEASE|COMMIT|END|ROLLBACK|VACUUM|ATTACH|DETACH|PRAGMA)\b",
    re.IGNORECASE,
)
# A statement that inserts, after any leading spaces and comments.
_INSERTS = re.compile(
    r"(?:\s|--[^\n]*+|/\*(?:[^*]|\*(?!/))*+\*/)*+(?:INSERT|REPLACE)\b", re.IGNORECASE
)

def _ident(name: str) -> str:
    """Return ``name`` unchanged if it is a plain SQL identifier, else raise."""
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"Invalid SQL identifier: {name!r}")
    return name


def _order_by(clause: str) -> str:
    """Allow ``column`` or ``column ASC|DESC``; reject anything else."""
    parts = clause.split()
    if len(parts) == 1:
        return _ident(parts[0])
    if len(parts) == 2 and parts[1].upper() in ("ASC", "DESC"):
        return f"{_ident(parts[0])} {parts[1].upper()}"
    raise ValueError(f"Invalid SQL ORDER BY clause: {clause!r}")


def _default_literal(value: Any) -> str:
    """Render a column default as an SQL literal for ``DEFAULT``.

    DDL cannot bind "?" parameters, so the value is written into the
    statement. Only plain scalars are accepted; text is quoted with any
    single quote doubled, bytes become a blob literal.
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    if isinstance(value, bytes):
        return f"X'{value.hex()}'"
    raise ValueError(f"Unsupported column default: {value!r}")


def _column_value(value: Any) -> Any:
    """A value as it is bound for a column: a dict, list or tuple becomes JSON text.

    SQLite cannot bind a dict or a list, so storing one in a JSON column failed
    with the driver's "Error binding parameter" (eDB#318). It is stored as JSON
    text, which is what a JSON column holds (it is created as TEXT) and what a
    caller had to pass before; reads return that text. A tuple is stored as a
    JSON array, as json.dumps writes one. The value gets the same checks as the
    API and the query layer (check_json_value(): no NaN or infinities, at most
    MAX_JSON_DEPTH levels deep, no dict key that is not a string), and a nested
    value JSON has no type for raises ValueError too, not json.dumps' TypeError.
    """
    if isinstance(value, (dict, list, tuple)):
        check_json_value(value)
        try:
            return json.dumps(value)
        except TypeError as e:
            # A nested value JSON has no type for (a set, bytes, a datetime).
            raise ValueError(f"value is not JSON: {e}") from e
    return value


def _where(where: dict[str, Any]) -> tuple[str, list[Any]]:
    """Build the condition and parameters for a ``where`` dict.

    Keys are ANDed. A None value means SQL NULL; "col = NULL" is never true,
    so it is written as "col IS NULL" with no parameter.
    """
    clauses: list[str] = []
    params: list[Any] = []
    for k, v in where.items():
        if v is None:
            clauses.append(f"{_ident(k)} IS NULL")
        else:
            clauses.append(f"{_ident(k)} = ?")
            params.append(v)
    return " AND ".join(clauses), params


@dataclass
class QueryResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    affected_rows: int = 0
    columns: list[str] = field(default_factory=list)
    #: Primary key assigned by the last INSERT, as reported by the driver.
    last_insert_id: int = 0

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def last_row_id(self) -> int:
        """Primary key of the row the last INSERT created.

        This previously returned ``affected_rows``, which is a count, not an
        id -- so a table whose rows were assigned ids 1, 2, 3 reported a
        last_row_id of 1 every time, and ``POST /sql/insert`` returned that
        to callers.
        """
        return self.last_insert_id

    def __len__(self) -> int:
        return len(self.rows)


def _check_insert_many_rows(rows: list[dict[str, Any]]) -> list[str]:
    """Return the batch's columns, or raise ValueError if the rows disagree.

    Every row must have the first row's columns, each a plain identifier.
    """
    keys = list(rows[0])
    for i, r in enumerate(rows):
        if set(r) != set(keys):
            raise ValueError(
                f"insert_many: row {i} has columns {sorted(r)}, expected {sorted(keys)}"
            )
    for k in keys:
        _ident(k)
    return keys


class RelationalStore:
    def __init__(self, engine: StorageEngine) -> None:
        self._e = engine

    def create_table(self, schema: TableSchema) -> None:
        cols = []
        for c in schema.columns:
            col = f"{_ident(c.name)} {_TYPE_MAP[c.col_type]}"
            if c.primary_key:
                col += " PRIMARY KEY"
            if not c.nullable and not c.primary_key:
                col += " NOT NULL"
            if c.unique and not c.primary_key:
                col += " UNIQUE"
            if c.default is not None:
                col += f" DEFAULT {_default_literal(c.default)}"
            cols.append(col)
        # IF NOT EXISTS keeps an existing table as it is, so without this a table
        # with other columns was reported as created. Column names ignore case.
        existing = [
            row["name"]
            for row in self._e.fetchall(
                "SELECT name FROM pragma_table_info(?)", (_ident(schema.name),)
            )
        ]
        if existing and {n.lower() for n in existing} != {c.name.lower() for c in schema.columns}:
            raise ValueError(
                f"Table '{schema.name}' already exists with columns {existing}; "
                "drop it first to change its columns"
            )
        ddl = f"CREATE TABLE IF NOT EXISTS {_ident(schema.name)} ({', '.join(cols)})"
        self._e.execute(ddl)
        self._e.commit()

    def drop_table(self, name: str) -> None:
        name = _ident(name)
        self._e.execute(f"DROP TABLE IF EXISTS {name}")
        self._e.commit()

    def list_tables(self) -> list[str]:
        rows = self._e.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\'"
            " AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
        )
        return [r["name"] for r in rows]

    def insert(self, table: str, data: dict[str, Any]) -> QueryResult:
        table = _ident(table)
        cols = ", ".join(_ident(k) for k in data)
        placeholders = ", ".join(["?"] * len(data))
        cur = self._e.execute(
            f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
            tuple(_column_value(v) for v in data.values()),
        )
        self._e.commit()
        return QueryResult(
            rows=[],
            affected_rows=cur.rowcount or 1,
            last_insert_id=cur.lastrowid or 0,
        )

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> QueryResult:
        """Insert every row, or none of them.

        The rows are written in one transaction: if one fails (a constraint, a
        bad value), the rows before it are rolled back with it (eDB#324). The
        engine runs in autocommit mode, so executemany() alone committed each
        row as it went and left the earlier ones written. Inside
        Database.transaction() the rows go in a savepoint of the caller's
        transaction, so a failed batch is undone there too, even if the caller
        catches the error and commits. If the savepoint cannot be undone, the
        caller's whole transaction is rolled back, its earlier writes included,
        rather than let a failed batch be committed (eDB#393).

        Args:
            table: The table to insert into.
            rows: The rows, each a dict of column to value, all with the same columns.

        Returns:
            A QueryResult whose affected_rows is the number of rows inserted and
            whose last_insert_id is the id of the last one.

        Raises:
            ValueError: A table or column name is not a plain identifier, or the
                rows do not all have the same columns. Checked before the
                transaction opens, so it is raised at once even while another
                connection holds the write lock.

        Example::

            store.insert_many("t", [{"id": 1}, {"id": 2}])   # both written
            store.insert_many("t", [{"id": 3}, {"id": 1}])   # IntegrityError
            [r["id"] for r in store.select("t").rows]        # [1, 2]: no 3
        """
        # A call that will not write must not wait for the write lock: an empty
        # batch, a bad table name and rows that disagree are answered before
        # any transaction opens, with their own error rather than "database
        # is locked" when another writer holds the lock.
        if not rows:
            return QueryResult()
        table = _ident(table)
        keys = _check_insert_many_rows(rows)
        if self._e.conn.in_transaction:
            # The savepoint name is a fixed prefix and a fresh UUID, never
            # input, so the raw-query rule is suppressed on these statements,
            # as on the statements users.py builds from constants.
            savepoint = f"insert_many_{uuid.uuid4().hex}"
            self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                f"SAVEPOINT {savepoint}"
            )
            try:
                result = self._insert_many(table, rows, keys)
                # Inside the try, so a failed release is undone too: the
                # caller is told the batch failed, so it must not be committed
                # with the caller's transaction (eDB#393).
                self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                    f"RELEASE SAVEPOINT {savepoint}"
                )
            except BaseException:
                try:
                    self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                        f"ROLLBACK TO SAVEPOINT {savepoint}"
                    )
                except BaseException:
                    # The batch could not be undone on its own, so its rows are
                    # still pending in the caller's transaction. Releasing the
                    # savepoint would keep them, and a caller that catches the
                    # error and commits would store a failed batch (eDB#393).
                    # Roll the whole transaction back instead, as
                    # DocumentStore.insert_many() does (eDB#360).
                    with suppress(Exception):
                        self._e.rollback()
                else:
                    # Best effort: the rows are already undone, so a failed
                    # release cannot leave the batch committable.
                    with suppress(Exception):
                        self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                            f"RELEASE SAVEPOINT {savepoint}"
                        )
                # Bare, so the caller gets the error that failed the batch
                # rather than the cleanup's.
                raise
            return result
        try:
            # Inside the try, so an interrupt that lands just after BEGIN
            # still rolls back.
            self._e.execute("BEGIN IMMEDIATE")
            result = self._insert_many(table, rows, keys)
            self._e.execute("COMMIT")
        except BaseException:
            # BaseException, so an interrupt does not leave the connection in
            # the transaction, where every later write would be lost (eDB#267).
            # rollback() is harmless if BEGIN itself failed.
            self._e.rollback()
            raise
        return result

    def _insert_many(self, table: str, rows: list[dict[str, Any]], keys: list[str]) -> QueryResult:
        # insert_many() has checked table, rows and keys, and returned for an
        # empty batch. Inside a transaction, the commit() below does nothing:
        # the caller commits.
        cols = ", ".join(keys)
        placeholders = ", ".join(["?"] * len(keys))
        # Bind each row's values in the column order of the first row, not
        # in the row's own dict order, so {"b": .., "a": ..} lands in a and b.
        self._e.executemany(
            f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
            [tuple(_column_value(r[k]) for k in keys) for r in rows],
        )
        # executemany() leaves cursor.lastrowid unset, so ask SQLite for the id of
        # the last row this connection inserted (the batch's final row).
        last_id = self._e.fetchone("SELECT last_insert_rowid()")
        self._e.commit()
        return QueryResult(
            rows=[],
            affected_rows=len(rows),
            last_insert_id=last_id[0] if last_id else 0,
        )

    def select(
        self,
        table: str,
        columns: list[str] | None = None,
        where: dict[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        order_by: str | None = None,
    ) -> QueryResult:
        # Checked here, not only by the routes (eDB#217): SQLite reads a negative
        # LIMIT as "no limit", ignores a negative OFFSET, and cannot bind a value
        # past its 64-bit range. None (the default) means no limit / no offset; a
        # limit must be at least 1, as on the routes (PageLimit).
        if limit is not None:
            check_page_arg("limit", limit, 1)
        if offset is not None:
            check_page_arg("offset", offset)
        table = _ident(table)
        col_str = ", ".join(_ident(c) for c in columns) if columns else "*"
        sql = f"SELECT {col_str} FROM {table}"
        params: list[Any] = []
        if where:
            where_clause, where_params = _where(where)
            sql += " WHERE " + where_clause
            params.extend(where_params)
        if order_by:
            sql += f" ORDER BY {_order_by(order_by)}"
        if limit is not None or offset is not None:
            # SQLite requires a LIMIT before OFFSET; -1 means no limit.
            sql += " LIMIT ?"
            params.append(-1 if limit is None else limit)
        if offset is not None:
            sql += " OFFSET ?"
            params.append(offset)
        rows = self._e.fetchall(sql, tuple(params))
        result_rows = [dict(r) for r in rows]
        cols_out = list(result_rows[0].keys()) if result_rows else []
        return QueryResult(rows=result_rows, affected_rows=len(result_rows), columns=cols_out)

    def count(self, table: str, where: dict[str, Any] | None = None) -> int:
        """Return how many rows of ``table`` match ``where`` (every row without it).

        Counted by SQLite (``SELECT COUNT(*)``), so no row is read into Python.

        Args:
            table: The table, a plain SQL identifier.
            where: Column-to-value equality conditions, as for select().

        Returns:
            The number of matching rows.

        Example::

            store.count("users")                       # 2
            store.count("users", where={"age": 30})    # 1
        """
        sql = f"SELECT COUNT(*) AS n FROM {_ident(table)}"
        params: list[Any] = []
        if where:
            where_clause, where_params = _where(where)
            sql += " WHERE " + where_clause
            params.extend(where_params)
        row = self._e.fetchone(sql, tuple(params))
        return int(row["n"]) if row is not None else 0

    def update(self, table: str, data: dict[str, Any], where: dict[str, Any]) -> QueryResult:
        # Both dicts belong to the caller and are read more than once below: the
        # SET column list comes from data's keys and its parameters from data's
        # values, in two separate statements, so a concurrent mutation between
        # them desynchronises columns from values. Snapshotting also makes the
        # empty check below a guarantee rather than a reading of a value that can
        # still change before _where() iterates it.
        data = dict(data)
        where = dict(where)
        if not where:
            raise ValueError("where must not be empty; pass explicit conditions")
        table = _ident(table)
        set_clause = ", ".join([f"{_ident(k)} = ?" for k in data])
        where_clause, where_params = _where(where)
        params = tuple(_column_value(v) for v in data.values()) + tuple(where_params)
        cur = self._e.execute(f"UPDATE {table} SET {set_clause} WHERE {where_clause}", params)
        self._e.commit()
        return QueryResult(rows=[], affected_rows=cur.rowcount)

    def delete(self, table: str, where: dict[str, Any]) -> QueryResult:
        # Snapshot the caller's dict so the check below holds for the same dict
        # _where() goes on to iterate (see update()).
        where = dict(where)
        if not where:
            raise ValueError("where must not be empty; pass explicit conditions")
        table = _ident(table)
        where_clause, where_params = _where(where)
        cur = self._e.execute(f"DELETE FROM {table} WHERE {where_clause}", tuple(where_params))
        self._e.commit()
        return QueryResult(rows=[], affected_rows=cur.rowcount)

    def execute_raw(self, sql: str, params: tuple = ()) -> QueryResult:
        """Run one SQL statement as given and return its rows.

        last_insert_id is set if the statement inserted a row, and 0 otherwise.
        """
        # The driver reports a cursor's lastrowid only for INSERT and REPLACE, but
        # also for one that inserted nothing, so the row count is checked too.
        before = self._e.conn.total_changes
        result = self._run_raw(sql, params)
        if _INSERTS.match(sql) and self._e.conn.total_changes > before:
            row = self._e.fetchone("SELECT last_insert_rowid()")
            result.last_insert_id = int(row[0]) if row is not None else 0
        return result

    def _run_raw(self, sql: str, params: tuple) -> QueryResult:
        # A RETURNING write applies each row as the statement steps, so a read
        # that fails (eDB#416) must undo the statement, not commit it beside the
        # error. The rows are read before anything is committed, as in
        # insert_many(). Inside a caller's transaction, a savepoint does the same.
        if _UNWRAPPED.match(sql):
            # The API refuses some of these after they run (routes/sql.py), and
            # wrapping one would fail first with a different error, so it runs as before.
            cur = self._e.execute(sql, params)
            self._e.commit()
            return self._rows_of(cur)
        if self._e.conn.in_transaction:
            savepoint = f"execute_raw_{uuid.uuid4().hex}"
            self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                f"SAVEPOINT {savepoint}"
            )
            open_cursor: sqlite3.Cursor | None = None
            try:
                open_cursor = self._e.execute(sql, params)
                result = self._rows_of(open_cursor)
                self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                    f"RELEASE SAVEPOINT {savepoint}"
                )
            except BaseException:
                # A failed read leaves its statement open, and SQLite then refuses
                # to release the savepoint; closing the cursor ends the statement.
                if open_cursor is not None:
                    with suppress(Exception):
                        open_cursor.close()
                try:
                    # ROLLBACK TO keeps the savepoint on the stack, so it is released
                    # too; without that, every failed call leaves one behind.
                    self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                        f"ROLLBACK TO SAVEPOINT {savepoint}"
                    )
                    self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                        f"RELEASE SAVEPOINT {savepoint}"
                    )
                except BaseException:
                    # As in insert_many(): if the savepoint cannot be undone,
                    # roll back the caller's transaction rather than keep the rows.
                    with suppress(Exception):
                        self._e.rollback()
                raise
            return result
        try:
            # Inside the try, so an interrupt that lands just after BEGIN still
            # rolls back (eDB#267). A plain BEGIN, not BEGIN IMMEDIATE: a read
            # must not take the write lock (a reader would fail on a concurrent
            # writer). A write takes the lock at its first statement, so there is
            # no lock upgrade to fail. sqlite3 does not open a transaction for
            # UPDATE ... RETURNING itself, so it is opened here.
            self._e.execute("BEGIN")
            result = self._execute_raw(sql, params)
            self._e.execute("COMMIT")
        except BaseException:
            # Guarded, so a failed cleanup cannot replace the error the caller
            # should see (as on the savepoint path above).
            with suppress(Exception):
                self._e.rollback()
            raise
        return result

    def _execute_raw(self, sql: str, params: tuple) -> QueryResult:
        return self._rows_of(self._e.execute(sql, params))

    @staticmethod
    def _rows_of(cur: sqlite3.Cursor) -> QueryResult:
        rows = cur.fetchall()
        result_rows = [dict(r) for r in rows] if rows else []
        cols = [d[0] for d in cur.description] if cur.description else []
        return QueryResult(rows=result_rows, affected_rows=cur.rowcount, columns=cols)
