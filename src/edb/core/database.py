"""EoS eDB Database — unified facade over all storage subsystems."""
from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from types import TracebackType

from .document import DocumentStore
from .engine import StorageEngine
from .fts import FullTextSearch
from .graph import GraphStore
from .keyvalue import KeyValueStore
from .relational import RelationalStore


class Database:
    """
    Unified multi-model database.

    Subsystems:
        db.kv   → KeyValueStore
        db.fts  → FullTextSearch
        db.graph → GraphStore
        db.sql  → RelationalStore
        db.docs → DocumentStore
    """

    def __init__(self, path: str = ":memory:") -> None:
        self._path = path
        self._engine = StorageEngine(path)
        self.kv = KeyValueStore(self._engine)
        self.fts = FullTextSearch(self._engine)
        self.graph = GraphStore(self._engine)
        self.sql = RelationalStore(self._engine)
        self.docs = DocumentStore(self._engine)

    # ── Context manager ──────────────────────────────────────────────────────
    def __enter__(self) -> Database:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def engine(self) -> StorageEngine:
        """Expose the underlying StorageEngine for auth/api layer compatibility."""
        return self._engine

    def close(self) -> None:
        self._engine.close()

    # ── Transaction ──────────────────────────────────────────────────────────
    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        import uuid as _uuid
        conn = self._engine.conn
        outermost = not conn.in_transaction
        sp = 'sp_' + _uuid.uuid4().hex[:8]
        conn.execute(f'SAVEPOINT {sp}')
        try:
            yield
            if self._engine.conn is not conn:
                raise sqlite3.OperationalError(
                    "the transaction's connection was discarded after a failed "
                    "rollback, which rolled back its work"
                )
            conn.execute(f'RELEASE SAVEPOINT {sp}')
        except Exception:
            if self._engine.conn is not conn:
                # A failed StorageEngine.rollback() inside the block discarded
                # the connection; closing it rolled back the transaction and
                # this savepoint with it, so there is nothing left to roll back.
                raise
            try:
                conn.execute(f'ROLLBACK TO SAVEPOINT {sp}')
                conn.execute(f'RELEASE SAVEPOINT {sp}')
            except sqlite3.Error:
                # The savepoint is still open, so the connection is inside a
                # transaction where commit() does nothing (eDB#267): replace it.
                # Closing it rolls back whatever it had open. Inside an
                # enclosing transaction the connection is left to that one, as
                # closing it would roll back the enclosing work too.
                if outermost:
                    self._engine.discard_connection()
                raise
            raise

    # ── Repr ─────────────────────────────────────────────────────────────────
    def __repr__(self) -> str:
        return f"Database(path={self._path!r})"

