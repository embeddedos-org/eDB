"""EoS eDB DocumentStore — JSON document collections with schema-free storage."""
from __future__ import annotations

import json
import sqlite3
import time as _time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from .engine import StorageEngine

_SCHEMA = """
CREATE TABLE IF NOT EXISTS _doc_collections (
    name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS _documents (
    doc_id     TEXT NOT NULL,
    collection TEXT NOT NULL,
    data       TEXT NOT NULL,
    created_at REAL,
    PRIMARY KEY (doc_id, collection)
);
CREATE INDEX IF NOT EXISTS idx_doc_coll ON _documents(collection);
"""

# find() reads a collection in batches of this many rows, in rowid order, each
# batch read in full before its documents are decoded and filtered (eDB#353).
_FIND_BATCH = 256
# The newest rowid when find() starts: a scan reads no rowid past it, so rows
# appended during the scan are not read (a rowid freed by deleting the newest
# row can be reused below it, so this bounds the scan, it is not a snapshot).
_FIND_LAST_SQL = "SELECT MAX(rowid) AS last FROM _documents WHERE collection = ?"
_FIND_FIRST_SQL = (
    "SELECT rowid AS pos, doc_id, data, created_at FROM _documents"
    " WHERE collection = ? AND rowid <= ? ORDER BY rowid LIMIT ?"
)
_FIND_NEXT_SQL = (
    "SELECT rowid AS pos, doc_id, data, created_at FROM _documents"
    " WHERE collection = ? AND rowid > ? AND rowid <= ? ORDER BY rowid LIMIT ?"
)


def _json_equal(stored: Any, wanted: Any) -> bool:
    """Whether a stored value equals a filter value, as JSON values (eDB#340).

    Python's == takes True for 1 and False for 0, also inside lists and dicts,
    but JSON's true and 1 are different values. A bool equals only a bool;
    numbers still compare as numbers (1 equals 1.0, as JSON has one number
    type), and lists and objects are compared item by item by the same rule.

    Values that differ under == differ here too, so that check comes first and
    keeps a mismatch as fast as it was. Once == holds, lists have the same
    length, objects the same keys and every pair of items is ==, so all that
    is left is to find a bool paired with a number. The walk uses a list, not
    recursion, so a deeply nested value cannot exhaust the stack. Only values
    are checked, not object keys: a stored value is decoded JSON, so its keys
    are always strings, and a filter with a bool key fails the == check.
    """
    if stored != wanted:
        return False
    pending = [(stored, wanted)]
    while pending:
        s, w = pending.pop()
        if isinstance(s, bool) != isinstance(w, bool):
            return False
        if isinstance(s, list) and isinstance(w, list):
            pending.extend(zip(s, w, strict=True))
        elif isinstance(s, dict) and isinstance(w, dict):
            pending.extend((s[k], w[k]) for k in s)
    return True


@dataclass
class Document:
    id: str
    collection: str
    data: dict[str, Any] = field(default_factory=dict)

    # None only for rows written before created_at was stored.
    created_at: float | None = field(default_factory=_time.time)

    def model_dump(self, mode: str = 'python') -> dict:
        return {'id': self.id, 'collection': self.collection, 'data': self.data, 'created_at': self.created_at}


class DocumentStore:
    def __init__(self, engine: StorageEngine) -> None:
        self._e = engine
        for stmt in _SCHEMA.strip().split(";"):
            s = stmt.strip()
            if s:
                self._e.execute(s)
        # Databases created before created_at was stored lack the column.
        cols = {r["name"] for r in self._e.fetchall("PRAGMA table_info(_documents)")}
        if "created_at" not in cols:
            try:
                self._e.execute("ALTER TABLE _documents ADD COLUMN created_at REAL")
            except sqlite3.OperationalError:
                # Another process may add the column between the PRAGMA above and
                # this ALTER, which fails as a duplicate column. Opening the store
                # must not depend on winning that race, so re-read the layout and
                # only re-raise if the column really is still missing.
                cols = {r["name"] for r in self._e.fetchall("PRAGMA table_info(_documents)")}
                if "created_at" not in cols:
                    raise
        self._e.commit()

    @staticmethod
    def _to_doc(row: sqlite3.Row, collection: str) -> Document:
        return Document(id=row["doc_id"], collection=collection,
                        data=json.loads(row["data"]), created_at=row["created_at"])

    def create_collection(self, name: str) -> None:
        self._e.execute(
            "INSERT OR IGNORE INTO _doc_collections (name) VALUES (?)", (name,)
        )
        self._e.commit()

    def list_collections(self) -> list[str]:
        rows = self._e.fetchall("SELECT name FROM _doc_collections")
        return [r["name"] for r in rows]

    def insert(self, collection: str, data: dict[str, Any],
               doc_id: str | None = None) -> Document:
        did = doc_id or str(uuid.uuid4())
        now = _time.time()
        # Encoded before the first write: a document JSON cannot hold (a set,
        # bytes) used to raise after the collection had been created (eDB#448).
        text = json.dumps(data)
        # Both rows or neither. Each statement used to commit on its own, so a
        # document row that failed (a doc_id SQLite cannot bind) left the
        # collection behind. Inside a caller's transaction a BEGIN would fail,
        # so that transaction is used as it is, as update() does.
        if self._e.conn.in_transaction:
            self._insert(collection, did, text, now)
        else:
            self._e.execute("BEGIN IMMEDIATE")
            try:
                self._insert(collection, did, text, now)
                self._e.execute("COMMIT")
            except BaseException:
                # BaseException, so an interrupt does not leave the connection
                # in this transaction (eDB#267).
                self._e.rollback()
                raise
        return Document(id=did, collection=collection, data=data, created_at=now)

    def _insert(self, collection: str, doc_id: str, text: str, now: float) -> None:
        # The document row first: it binds every value the collection row
        # does, so a value SQLite refuses fails here, before anything is
        # written. Inside a caller's transaction there is no rollback of our
        # own to undo a collection row written ahead of a failed document.
        #
        # An upsert keeps the rowid: INSERT OR REPLACE deleted the row and
        # inserted a new one, moving a re-inserted document to the end of
        # find() and breaking paging (eDB#228). Same stored data as before.
        # Re-inserting is still a fresh write of the whole document, so
        # created_at moves to the new time (eDB#129) -- it has to, because that
        # is the value insert() returns.
        self._e.execute(
            "INSERT INTO _documents (doc_id, collection, data, created_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(doc_id, collection) DO UPDATE SET"
            " data = excluded.data, created_at = excluded.created_at",
            (doc_id, collection, text, now),
        )
        # Auto-create collection
        self._e.execute(
            "INSERT OR IGNORE INTO _doc_collections (name) VALUES (?)", (collection,)
        )

    def insert_many(self, collection: str, docs: list[dict[str, Any]]) -> list[Document]:
        """Insert every document, each under a new id, or none of them.

        Each document is encoded first, so one that JSON cannot hold (a set,
        bytes) raises before anything is written. The rows then go in one
        transaction, rolled back on any exception, an interrupt included
        (eDB#360): each insert() used to commit on its own, so a failure left
        the documents before it written. Inside Database.transaction() the
        batch runs in a savepoint of the caller's transaction, so a failed
        batch is undone even if the caller catches the error and commits.

        Args:
            collection: The collection to insert into; created if missing.
            docs: The documents' data, each a dict.

        Returns:
            The inserted documents, in the order given.

        Example::

            store.insert_many("c", [{"n": 1}, {"n": 2}])   # both written
            store.insert_many("c", [{"n": 3}, {"x": {1}}]) # TypeError, nothing written
        """
        if not docs:
            return []
        encoded = [(str(uuid.uuid4()), d, json.dumps(d)) for d in docs]
        if self._e.conn.in_transaction:
            # The savepoint name is a fixed prefix and a fresh UUID, never input.
            savepoint = f"doc_insert_many_{uuid.uuid4().hex}"
            self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                f"SAVEPOINT {savepoint}"
            )
            try:
                result = self._insert_many(collection, encoded)
                # Inside the try, so a failed release is undone too and the
                # batch cannot stay pending in the caller's transaction.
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
                    # savepoint here would keep them, and a caller that catches
                    # the error and commits would store a failed batch
                    # (eDB#360). Roll the whole transaction back instead: the
                    # batch is atomic even when its own undo fails.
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
            # Inside the try, so an interrupt just after BEGIN still rolls back.
            self._e.execute("BEGIN IMMEDIATE")
            result = self._insert_many(collection, encoded)
            self._e.execute("COMMIT")
        except BaseException:
            # BaseException, so an interrupt does not leave the connection in
            # the transaction (eDB#267); harmless if BEGIN itself failed.
            self._e.rollback()
            raise
        return result

    def _insert_many(
        self, collection: str, encoded: list[tuple[str, dict[str, Any], str]]
    ) -> list[Document]:
        self._e.execute(
            "INSERT OR IGNORE INTO _doc_collections (name) VALUES (?)", (collection,)
        )
        inserted = []
        for doc_id, data, text in encoded:
            now = _time.time()
            self._e.execute(
                "INSERT INTO _documents (doc_id, collection, data, created_at)"
                " VALUES (?, ?, ?, ?)",
                (doc_id, collection, text, now),
            )
            inserted.append(Document(id=doc_id, collection=collection, data=data, created_at=now))
        return inserted

    def find_by_id(self, collection: str, doc_id: str) -> Document | None:
        row = self._e.fetchone(
            "SELECT * FROM _documents WHERE collection = ? AND doc_id = ?",
            (collection, doc_id),
        )
        if row is None:
            return None
        return self._to_doc(row, collection)

    def find(self, collection: str, filter_dict: dict[str, Any] | None = None,
             filter_fn: Callable[[dict], bool] | None = None,
             limit: int | None = None, offset: int | None = None) -> list[Document]:
        # Whole numbers only: a fractional offset never reaches 0 below, so it
        # would skip every document, and a fractional limit is never reached.
        for name, value in (("limit", limit), ("offset", offset)):
            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                raise TypeError(f"{name} must be an int or None, not {type(value).__name__}")
        # Slicing with a negative number counts from the end of the list, which
        # would silently return the wrong documents.
        if (limit is not None and limit < 0) or (offset is not None and offset < 0):
            raise ValueError("limit and offset must not be negative")
        # ORDER BY rowid is insertion order (insert() keeps the rowid on
        # re-insert), so a re-insert no longer moves a document to the end and
        # consecutive pages stay consistent across one.
        #
        # That is the whole of the guarantee: these are offset pages over a live
        # table, not a snapshot. Anything that changes which documents precede
        # the boundary still shifts the pages after it -- a delete, or a write
        # that changes whether an earlier document matches, since filter_dict
        # and filter_fn are applied below before offset is taken. A caller that
        # needs pages to be stable against concurrent writes needs a cursor, not
        # an offset.
        #
        # Rows are read in batches and the scan stops once the page is full
        # (eDB#353): a find() for 10 documents used to read, decode and filter
        # the whole collection before it took the page. The result is the same;
        # the work is the batches up to the end of the page, not all of them.
        # Each batch is read in full before filter_fn runs, so no read is held
        # open while caller code runs: a writer on another connection is not
        # kept waiting by a slow filter_fn, and a filter_fn that writes to the
        # collection does not change rows under an open statement. No rowid
        # past the newest one when the scan began is read, so documents that
        # filter_fn appends cannot extend it. That bounds the scan; it is not
        # a snapshot: SQLite reuses the rowid of a deleted newest row, so a
        # document inserted after such a delete can still be read.
        docs: list[Document] = []
        if limit == 0:
            return docs
        head = self._e.fetchone(_FIND_LAST_SQL, (collection,))
        last = head["last"] if head is not None else None
        if last is None:
            return docs
        to_skip = offset or 0
        rows = self._e.fetchall(_FIND_FIRST_SQL, (collection, last, _FIND_BATCH))
        while rows:
            for row in rows:
                doc = self._to_doc(row, collection)
                if filter_dict and not all(
                    _json_equal(doc.data.get(k), v) for k, v in filter_dict.items()
                ):
                    continue
                if filter_fn and not filter_fn(doc.data):
                    continue
                if to_skip:
                    to_skip -= 1
                    continue
                docs.append(doc)
                if limit is not None and len(docs) == limit:
                    return docs
            if len(rows) < _FIND_BATCH:
                break
            rows = self._e.fetchall(
                _FIND_NEXT_SQL, (collection, rows[-1]["pos"], last, _FIND_BATCH)
            )
        return docs

    def update(self, collection: str, doc_id: str, data: dict[str, Any],
               merge: bool = True) -> Document | None:
        # The read and the write must be one transaction: otherwise two merges
        # of the same document can both read it before either writes, and the
        # second write drops the first one's change (eDB#306). BEGIN IMMEDIATE
        # takes the write lock before the read, so a second update waits for
        # the first and then reads its result. Inside a caller's transaction
        # (Database.transaction()) both already run in that transaction, and a
        # BEGIN there would fail, so the caller's transaction is used as it is.
        if self._e.conn.in_transaction:
            return self._update(collection, doc_id, data, merge)
        self._e.execute("BEGIN IMMEDIATE")
        try:
            doc = self._update(collection, doc_id, data, merge)
            self._e.execute("COMMIT")
        except BaseException:
            # BaseException, not Exception: a KeyboardInterrupt here would
            # otherwise leave the connection in this transaction, where
            # commit() does nothing and every later write is lost (eDB#267).
            self._e.rollback()
            raise
        return doc

    def _update(
        self, collection: str, doc_id: str, data: dict[str, Any], merge: bool
    ) -> Document | None:
        existing = self.find_by_id(collection, doc_id)
        if existing is None:
            return None
        new_data = {**existing.data, **data} if merge else data
        self._e.execute(
            "UPDATE _documents SET data = ? WHERE collection = ? AND doc_id = ?",
            (json.dumps(new_data), collection, doc_id),
        )
        return Document(id=doc_id, collection=collection, data=new_data,
                        created_at=existing.created_at)

    def delete(self, collection: str, doc_id: str) -> bool:
        cur = self._e.execute(
            "DELETE FROM _documents WHERE collection = ? AND doc_id = ?",
            (collection, doc_id),
        )
        self._e.commit()
        return cur.rowcount > 0

    def count(self, collection: str, filter_dict: dict[str, Any] | None = None) -> int:
        if filter_dict:
            return len(self.find(collection, filter_dict=filter_dict))
        row = self._e.fetchone(
            "SELECT COUNT(*) FROM _documents WHERE collection = ?", (collection,)
        )
        return int(row[0]) if row is not None else 0

    def drop_collection(self, name: str) -> None:
        self._e.execute("DELETE FROM _documents WHERE collection = ?", (name,))
        self._e.execute("DELETE FROM _doc_collections WHERE name = ?", (name,))
        self._e.commit()

