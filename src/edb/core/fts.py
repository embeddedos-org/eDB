"""EoS eDB FullTextSearch — SQLite FTS5-backed full-text search engine."""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from .engine import StorageEngine

_META = """
CREATE TABLE IF NOT EXISTS _fts_meta (
    index_name TEXT PRIMARY KEY,
    fields     TEXT NOT NULL
)
"""

# Index and field names are put into SQL as identifiers (they cannot be bound as
# parameters), so only plain names are allowed. An index name only needs to be a
# valid suffix of its "_fts_<name>" table; a field name is a column on its own.
_INDEX_NAME = re.compile(r"[A-Za-z0-9_]+")
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# "doc_id" is the index's own column; "rank" and "rowid" are FTS5's.
_RESERVED_FIELDS = frozenset({"doc_id", "rank", "rowid"})

_T = TypeVar("_T")


def _quote(field: str) -> str:
    """A validated field name as a quoted SQL identifier.

    _FIELD_NAME admits SQL keywords such as "from", "order" or "group", which
    are fine as FTS5 column names but are a syntax error where an unquoted
    column is expected. _FIELD_NAME also rules out the double quote itself.
    """
    return f'"{field}"'


@dataclass
class SearchResult:
    doc_id: str
    score: float
    fields: dict[str, Any]


class FTSQueryError(ValueError):
    """FTS5 refused a search query as malformed (eDB#413).

    A ValueError, so code that catches ValueError still catches it; catch this
    class to handle only a bad query. A query built with quote_query() is
    never refused.
    """


def quote_query(text: str) -> str:
    """Make `text` an FTS5 query that searches for it literally, as one phrase.

    FTS5 reads quotes, -, +, *, :, ^, parentheses and AND/OR/NOT as syntax, so
    ordinary text such as "it's", "hello-world" or "C++" is a malformed query.
    Inside double quotes all of it is plain text, and a double quote is written
    twice. A NUL character ends a query for FTS5, so it becomes a space, which
    separates words as it would. For example,
    db.fts.search("notes", quote_query(user_text)).
    """
    return '"' + text.replace('"', '""').replace("\x00", " ") + '"'


class FullTextSearch:
    def __init__(self, engine: StorageEngine) -> None:
        self._e = engine
        self._e.execute(_META)
        self._e.commit()

    def _table(self, name: str) -> str:
        if not isinstance(name, str) or not _INDEX_NAME.fullmatch(name):
            raise ValueError(f"Invalid index name: {name!r}")
        return f"_fts_{name}"

    def create_index(self, name: str, fields: list[str]) -> None:
        # A str is a sequence too: "title" would be read as the fields t, i, t, l, e.
        if not isinstance(fields, (list, tuple)):
            raise TypeError(f"fields must be a list of names, not {type(fields).__name__}")
        if not fields:
            raise ValueError("fields must not be empty; an index needs at least one")
        seen: set[str] = set()
        for f in fields:
            if not isinstance(f, str) or not _FIELD_NAME.fullmatch(f):
                raise ValueError(f"Invalid field name: {f!r}")
            # Column names ignore case.
            if f.lower() in _RESERVED_FIELDS:
                raise ValueError(f"Field name {f!r} is reserved")
            if f.lower() in seen:
                raise ValueError(f"Field {f!r} is given twice")
            seen.add(f.lower())
        tbl = self._table(name)
        # The checks below, the CREATE and the metadata row are one write
        # transaction: two calls at the same time with "Articles" and "articles"
        # could otherwise both pass the case check, and a failure between the
        # CREATE and the metadata row would leave a table no index owns
        # (eDB#307).
        self._write(lambda: self._create_index(name, fields, tbl))

    def _write(self, work: Callable[[], _T]) -> _T:
        """Run work in one write transaction, or in the caller's if there is one.

        On its own transaction, BEGIN IMMEDIATE takes the write lock first, so
        checks made inside work still hold when it writes. Rolled back on any
        exception, KeyboardInterrupt included, so the connection is never left
        inside the transaction (eDB#267).

        Inside Database.transaction(), work runs in the caller's transaction,
        which is deferred: it holds only what that transaction has taken, and a
        concurrent conflicting write ends in sqlite3.OperationalError ("database
        is locked") rather than in the check's ValueError. The caller's
        transaction rolls the work back.
        """
        if self._e.conn.in_transaction:
            return work()
        self._e.execute("BEGIN IMMEDIATE")
        try:
            result = work()
            self._e.execute("COMMIT")
        except BaseException:
            self._e.rollback()
            raise
        return result

    def _create_index(self, name: str, fields: list[str], tbl: str) -> None:
        # SQLite table names ignore case but index names do not, so "Articles"
        # and "articles" would share one _fts_ table, and dropping either would
        # delete the other's documents (eDB#307). Refuse a name that differs
        # from an existing index only in case.
        clash = self._case_variant(name)
        if clash is not None:
            raise ValueError(
                f"Index '{name}' differs from existing index '{clash}' "
                "only in case; index names are not case-sensitive"
            )
        # CREATE ... IF NOT EXISTS keeps the old columns, so recording new fields
        # here would leave the index unusable; refuse instead of corrupting it.
        meta = self._e.execute(
            "SELECT fields FROM _fts_meta WHERE index_name = ?", (name,)
        ).fetchone()
        if meta is not None and json.loads(meta["fields"]) != fields:
            raise ValueError(
                f"Index '{name}' already exists with fields {json.loads(meta['fields'])}; "
                "drop it first to change its fields"
            )
        cols = ", ".join(_quote(f) for f in fields)
        self._e.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {tbl} "
            f"USING fts5(doc_id UNINDEXED, {cols})"
        )
        self._e.execute(
            "INSERT OR REPLACE INTO _fts_meta (index_name, fields) VALUES (?, ?)",
            (name, json.dumps(fields)),
        )

    def _case_variant(self, name: str) -> str | None:
        """Another recorded index whose name differs from this one only in case."""
        row = self._e.execute(
            "SELECT index_name FROM _fts_meta WHERE index_name = ? COLLATE NOCASE"
            " AND index_name != ?",
            (name, name),
        ).fetchone()
        return None if row is None else str(row["index_name"])

    def _check_owns_table(self, name: str) -> None:
        """Refuse a name whose table another recorded index name also maps to.

        SQLite table names ignore case, so "articles" reaches the table of an
        index named "Articles". create_index() refuses such a name now, but a
        database written before eDB#307 can record both for one table.
        """
        other = self._case_variant(name)
        if other is not None:
            raise ValueError(
                f"Index '{name}' maps to the same table as index '{other}': their "
                "names differ only in case. If both are recorded, which eDB allowed "
                "before #307, delete one of them from _fts_meta first"
            )

    def _exists(self, name: str) -> bool:
        """Whether an index is recorded under exactly this name."""
        row = self._e.execute("SELECT 1 FROM _fts_meta WHERE index_name = ?", (name,)).fetchone()
        return row is not None

    def list_indexes(self) -> list[str]:
        rows = self._e.execute("SELECT index_name FROM _fts_meta ORDER BY index_name").fetchall()
        return [r["index_name"] for r in rows]

    def index_document(self, index: str, doc_id: str, data: dict[str, Any]) -> None:
        tbl = self._table(index)

        # The DELETE of the old entry and the INSERT of the new one are one
        # transaction: a failed INSERT used to leave the document gone (eDB#307).
        def replace() -> None:
            meta = self._e.execute(
                "SELECT fields FROM _fts_meta WHERE index_name = ?", (index,)
            ).fetchone()
            if meta is None:
                raise ValueError(f"Index '{index}' does not exist")
            # Writing through "articles" must not replace a document of "Articles".
            self._check_owns_table(index)
            fields = json.loads(meta["fields"])
            self._e.execute(f"DELETE FROM {tbl} WHERE doc_id = ?", (doc_id,))
            # A field that is missing or None is indexed as empty text. str(None)
            # would store the word "None", which a search for "none" then matches.
            vals = [doc_id] + ["" if data.get(f) is None else str(data[f]) for f in fields]
            placeholders = ", ".join(["?"] * len(vals))
            self._e.execute(f"INSERT INTO {tbl} VALUES ({placeholders})", vals)

        self._write(replace)

    def search(self, index: str, query: str, limit: int = 20) -> list[SearchResult]:
        meta = self._e.execute(
            "SELECT fields FROM _fts_meta WHERE index_name = ?", (index,)
        ).fetchone()
        if meta is None:
            return []
        # Raise rather than return another index's documents.
        self._check_owns_table(index)
        fields = json.loads(meta["fields"])
        tbl = self._table(index)
        try:
            rows = self._e.execute(
                f"SELECT doc_id, {', '.join(_quote(f) for f in fields)}, rank FROM {tbl} "
                f"WHERE {tbl} MATCH ? ORDER BY rank LIMIT ?",
                (query, limit),
            ).fetchall()
        except sqlite3.OperationalError as e:
            # FTS5 refuses a malformed query (an unclosed quote, a bare AND, a
            # column the index lacks) with SQLITE_ERROR. A failing or locked
            # database has codes of its own, and is raised as it is: every
            # error used to be returned as no results, so a caller could not
            # tell a bad query or a failing disk from no match (eDB#413).
            if getattr(e, "sqlite_errorcode", None) != sqlite3.SQLITE_ERROR:
                raise
            # SQLITE_ERROR also covers an index whose table was dropped or
            # altered outside eDB. That is damage, not the query's fault, so
            # SQLite's error is raised as it is unless the table still has
            # every column the index records.
            columns = {
                row["name"].lower()
                for row in self._e.execute(f"PRAGMA table_info({tbl})").fetchall()
            }
            if not {"doc_id", *(f.lower() for f in fields)} <= columns:
                raise
            raise FTSQueryError(
                f"Full-text search of index {index!r} refused query {query!r}: {e}"
            ) from e
        results = []
        for row in rows:
            fd = {f: row[f] for f in fields}
            results.append(SearchResult(doc_id=row["doc_id"], score=-row["rank"], fields=fd))
        return results

    def delete_document(self, index: str, doc_id: str) -> bool:
        tbl = self._table(index)

        def delete() -> bool:
            # Checked inside the transaction, so the index cannot be dropped
            # between the check and the DELETE. Only an index recorded under
            # exactly this name: "articles" must not reach the table of an index
            # named "Articles" (eDB#307).
            if not self._exists(index):
                raise ValueError(f"Index '{index}' does not exist")
            self._check_owns_table(index)
            cur = self._e.execute(f"DELETE FROM {tbl} WHERE doc_id = ?", (doc_id,))
            return cur.rowcount > 0

        return self._write(delete)

    def drop_index(self, name: str) -> None:
        tbl = self._table(name)

        # Dropping "articles" must not drop the table of an index named
        # "Articles" (eDB#307). Otherwise the table is dropped whether or not the
        # name is recorded, so a table left without its _fts_meta row (by a
        # create_index() that failed before it was one transaction) can still be
        # removed. The DROP and the row's removal are one transaction.
        def drop() -> None:
            self._check_owns_table(name)
            self._e.execute(f"DROP TABLE IF EXISTS {tbl}")
            self._e.execute("DELETE FROM _fts_meta WHERE index_name = ?", (name,))

        self._write(drop)
