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
# The statement sqlite_master keeps for an index's own table.
_FTS5_TABLE = re.compile(
    r"\s*CREATE\s+VIRTUAL\s+TABLE\b.*\bUSING\s+fts5\b", re.IGNORECASE | re.DOTALL
)

_T = TypeVar("_T")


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
        for f in fields:
            if not isinstance(f, str) or not _FIELD_NAME.fullmatch(f):
                raise ValueError(f"Invalid field name: {f!r}")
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
        self._check_is_index_table(name, tbl)
        cols = ", ".join(fields)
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

    def _is_index_table(self, tbl: str) -> bool:
        """Whether ``tbl`` is free, or is an FTS5 index's own table.

        FTS5 keeps each index in shadow tables beside it (_fts_<name>_data,
        _idx, _content, _docsize, _config), and eDB keeps _fts_meta. An index
        named "a_data" would map onto a shadow table of index "a", and one
        named "meta" onto _fts_meta: creating it found the table already
        there, and dropping it dropped part of the other index (eDB#444). The
        table is looked up rather than the name's ending, so a name such as
        "sensor_data" stays usable when no index "sensor" owns that table.
        """
        row = self._e.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ? COLLATE NOCASE",
            (tbl,),
        ).fetchone()
        return row is None or _FTS5_TABLE.match(row["sql"] or "") is not None

    def _check_is_index_table(self, name: str, tbl: str) -> None:
        """Raise for a name whose table is not an FTS5 index's own (eDB#444)."""
        if not self._is_index_table(tbl):
            raise ValueError(
                f"Index name '{name}' cannot be used: its table '{tbl}' is not a "
                "full-text index's own table; it belongs to another index or to eDB"
            )

    def _exists(self, name: str) -> bool:
        """Whether an index is recorded under exactly this name."""
        row = self._e.execute("SELECT 1 FROM _fts_meta WHERE index_name = ?", (name,)).fetchone()
        return row is not None

    def list_indexes(self) -> list[str]:
        rows = self._e.execute("SELECT index_name FROM _fts_meta").fetchall()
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
                f"SELECT doc_id, {', '.join(fields)}, rank FROM {tbl} "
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
            # Nor a table that is part of another index, or eDB's own (eDB#444).
            # A release before that fix could record such a name; its record is
            # removed, so the name leaves list_indexes(), and the table stays.
            if self._is_index_table(tbl):
                self._e.execute(f"DROP TABLE IF EXISTS {tbl}")
            elif not self._exists(name):
                self._check_is_index_table(name, tbl)
            self._e.execute("DELETE FROM _fts_meta WHERE index_name = ?", (name,))

        self._write(drop)
