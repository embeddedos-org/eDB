"""Find views and triggers that reach eDB's internal tables (eDB#334).

POST /sql/execute refuses to create a view or trigger over eDB's tables
(eDB#328), but one created another way -- the `edb shell` CLI, an earlier
release, any tool that opens the file -- is still there. A view over
_edb_users hands out password hashes to anyone who may read it, and a trigger
on an ordinary table runs its body on every write to that table, through any
route. find_internal_reach() lists them, so `edb check` and the API's startup
can report them. It only reports: nothing is dropped or refused.

The SQL text is not searched, which would miss quoted or qualified names.
Instead SQLite prepares a statement through each object -- SELECT from a view;
INSERT, UPDATE and DELETE on a table that has triggers -- under an authorizer
that records every table read or written and the view or trigger responsible.
Each statement is prefixed with EXPLAIN, so it is prepared but never run.

A statement SQLite cannot prepare is not taken as "nothing to report": a view
can be created over a table that does not exist yet, and it becomes live once
the table is created (srpatcha, review of eDB#369). If the missing table is an
internal one, the object is reported as reaching it; any other failure is
reported as unchecked, with SQLite's error.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

# SQLite's error for a table a statement names that does not exist.
_NO_SUCH_TABLE = re.compile(r"no such table: (?:main\.)?(.+)")
# The error for an INSERT, UPDATE or DELETE on a view without an INSTEAD OF
# trigger for it: expected when probing a view's other triggers, not a finding.
_VIEW_NOT_MODIFIABLE = re.compile(r"cannot modify .* because it is a view")

# The authorizer actions whose first argument is a table being read or written.
_TABLE_ACTIONS = frozenset(
    {sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}
)


@dataclass(frozen=True)
class InternalReach:
    """A view or trigger, and the internal tables it reads or writes.

    ``unchecked`` is SQLite's error when a statement through the object could
    not be prepared for a reason other than a missing internal table, so what
    it reaches is unknown; ``tables`` is then empty.
    """

    kind: str  # "view" or "trigger"
    name: str
    tables: tuple[str, ...]
    unchecked: str | None = None


def is_internal_table(name: str) -> bool:
    """True for eDB's tables (a leading "_") and SQLite's ("sqlite_...").

    The same rule as the SQL routes use to refuse internal tables (eDB#328).

    Args:
        name: A table or view name, as SQLite stores it.

    Returns:
        True if the name starts with "_", or with "sqlite_" in any case.

    Example::

        >>> is_internal_table("_edb_users"), is_internal_table("SQLITE_sequence")
        (True, True)
        >>> is_internal_table("items")
        False
    """
    return name.startswith("_") or name.lower().startswith("sqlite_")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
        f"PRAGMA main.table_info({_quote(table)})"
    ).fetchall()
    return [row[1] for row in rows]


def find_internal_reach(conn: sqlite3.Connection) -> list[InternalReach]:
    """Return every view and trigger in ``main`` that reaches an internal table.

    A view is reported with the internal tables a SELECT from it reads,
    through other views too. A trigger is reported with the internal tables
    its body reads or writes, and with its own table if that is internal. A
    trigger whose body only reaches internal tables through a view is not
    reported itself; the view is. If a statement cannot be prepared because an
    internal table does not exist yet, the object is reported as reaching it;
    for any other failure it is reported with ``unchecked`` set. A failed
    statement on a table with several triggers cannot be pinned on one of
    them, so each is reported unchecked. So is every trigger on a view whose
    columns SQLite cannot list. An UPDATE or DELETE on a view that
    has no INSTEAD OF trigger for it fails as expected and is not reported.

    The connection's authorizer is replaced while this runs and removed after.

    Args:
        conn: A connection to the database to check; read-only is enough.

    Returns:
        One InternalReach per view or trigger found or unchecked, views
        first, each group in name order. Empty if there is none.

    Example::

        for found in find_internal_reach(sqlite3.connect("edb_data.db")):
            print(found.kind, found.name, ", ".join(found.tables))
    """
    objects = conn.execute(
        "SELECT type, name, tbl_name FROM main.sqlite_master"
        " WHERE type IN ('view', 'trigger') ORDER BY type DESC, name"
    ).fetchall()
    views = [name for kind, name, _ in objects if kind == "view"]
    triggers: dict[str, list[str]] = {}
    for kind, name, table in objects:
        if kind == "trigger":
            triggers.setdefault(table, []).append(name)

    # (table, view or trigger responsible) for each table action seen.
    seen: list[tuple[str, str | None]] = []

    def record(
        action: int, arg1: str | None, arg2: str | None, db: str | None, source: str | None
    ) -> int:
        if action in _TABLE_ACTIONS and arg1 is not None:
            seen.append((arg1, source))
        return sqlite3.SQLITE_OK

    def prepare(sql: str) -> str | None:
        """Prepare *sql*; return SQLite's error if it fails, else None.

        Names are quoted with _quote(); EXPLAIN only prepares the statement.
        What the authorizer saw before a failure is dropped: the failure is
        reported instead.
        """
        mark = len(seen)
        try:
            conn.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                "EXPLAIN " + sql
            ).fetchall()
        except sqlite3.Error as e:
            del seen[mark:]
            return str(e)
        return None

    found: dict[tuple[str, str], set[str]] = {}
    unchecked: dict[tuple[str, str], str] = {}

    def failed(key: tuple[str, str], error: str | None) -> None:
        if error is None or _VIEW_NOT_MODIFIABLE.fullmatch(error):
            return
        missing = _NO_SUCH_TABLE.fullmatch(error)
        if missing and is_internal_table(missing.group(1)):
            found.setdefault(key, set()).add(missing.group(1))
        else:
            unchecked.setdefault(key, error)

    conn.set_authorizer(record)
    try:
        for view in views:
            seen.clear()
            error = prepare(f"SELECT * FROM main.{_quote(view)}")
            reached = {table for table, _ in seen if is_internal_table(table)}
            if reached:
                found[("view", view)] = reached
            failed(("view", view), error)
        for table, names in triggers.items():
            seen.clear()
            try:
                columns = _columns(conn, table)
            except sqlite3.Error as e:
                # A view over a table that is gone has no columns to list. That
                # is one object SQLite cannot prepare, not the end of the check:
                # each of its triggers is reported unchecked (eDB#445). What a
                # trigger's body reaches is unknown here, so the error is not
                # read for an internal table's name as failed() would; the view
                # itself is reported with that. A trigger whose own table is
                # internal still reaches it.
                for name in names:
                    if is_internal_table(table):
                        found.setdefault(("trigger", name), set()).add(table)
                    else:
                        unchecked.setdefault(("trigger", name), str(e))
                continue
            target = f"main.{_quote(table)}"
            # Every table and view has a column, so the SET list is never empty.
            assignments = ", ".join(f"{_quote(c)} = {_quote(c)}" for c in columns)
            errors = [
                prepare(f"INSERT INTO {target} DEFAULT VALUES"),
                prepare(f"UPDATE {target} SET {assignments}"),
                prepare(f"DELETE FROM {target}"),
            ]
            for error in errors:
                if len(names) == 1:
                    failed(("trigger", names[0]), error)
                elif error is not None and not _VIEW_NOT_MODIFIABLE.fullmatch(error):
                    for name in names:
                        unchecked.setdefault(("trigger", name), error)
            for name in names:
                reached = {t for t, source in seen if source == name and is_internal_table(t)}
                if is_internal_table(table):
                    reached.add(table)
                if reached:
                    found.setdefault(("trigger", name), set()).update(reached)
    finally:
        conn.set_authorizer(None)

    order = {"view": 0, "trigger": 1}
    report = [
        InternalReach(kind=kind, name=name, tables=tuple(sorted(tables)))
        for (kind, name), tables in found.items()
    ]
    report += [
        InternalReach(kind=kind, name=name, tables=(), unchecked=error)
        for (kind, name), error in unchecked.items()
        if (kind, name) not in found
    ]
    return sorted(report, key=lambda item: (order[item.kind], item.name))
