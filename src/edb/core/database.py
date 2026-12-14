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
        """Run the block in a transaction, or in a savepoint of an enclosing one.

        If the block raises, its work is rolled back and the error re-raised. If
        it ends normally, its work is kept, and committed when this transaction
        is the outermost one.

        If the rollback itself fails, the savepoint stays open. The outermost
        transaction then discards the thread's connection (closing it rolls
        everything back) before re-raising; a nested one leaves the connection to
        the enclosing transaction (eDB#267).

        If the connection is discarded inside the block (by a failed
        StorageEngine.rollback(), or by close()), the work done on it before that
        went with it: an error already on its way out is re-raised unchanged,
        and a block that ends normally raises sqlite3.OperationalError. A write
        made after the discard used a new connection, so it is not part of this
        transaction and was saved.

        The same holds if the transaction is rolled back inside the block on the
        same connection (as insert_many() does when undoing its own batch fails,
        eDB#393): an error already on its way out is re-raised unchanged rather
        than replaced by "no such savepoint", and a block that ends normally
        raises sqlite3.OperationalError. A write made after the rollback was
        not in any transaction, so it was saved.

        On a ":memory:" database the last connection is kept rather than
        discarded (see StorageEngine.discard_connection()), so it stays in the
        transaction with the work the failed rollback left. A block that ends
        normally then raises sqlite3.OperationalError and its work is rolled
        back rather than committed, as if it had raised (eDB#394). If that
        rollback fails too, the connection stays in its transaction, and
        nothing on it is committed.

        Takes no arguments and yields None.

        Example::

            db = Database("app.db")
            with db.transaction():
                db.engine.execute("CREATE TABLE t (v INTEGER)")
                db.engine.execute("INSERT INTO t VALUES (1)")
        """
        # Marked as eDB's own, so a commit() inside the block is not logged (eDB#267).
        with self._engine.owning(), self._savepoint_block():
            yield

    @contextmanager
    def _savepoint_block(self) -> Generator[None, None, None]:
        """The savepoint behind transaction(); see its docstring."""
        import uuid as _uuid
        conn = self._engine.conn
        outermost = not conn.in_transaction
        sp = 'sp_' + _uuid.uuid4().hex[:8]
        opened = False
        try:
            # Inside the try, as GraphStore.delete_node() does with BEGIN, so
            # an interrupt that lands just after the savepoint opens still
            # rolls it back (eDB#359).
            conn.execute(f"SAVEPOINT {sp}")
            opened = True
            yield
            if self._engine.current_conn is not conn:
                raise sqlite3.OperationalError(
                    "the transaction's connection was discarded inside the block: "
                    "the work done on it before that was rolled back with it, and "
                    "any write made after that is outside this transaction and was saved"
                )
            if not conn.in_transaction:
                # Rolled back inside the block, savepoint and all (eDB#393).
                # RELEASE would fail with "no such savepoint", which says nothing
                # about what happened to the block's work.
                raise sqlite3.OperationalError(
                    "the transaction was rolled back inside the block: "
                    "the work done before that was rolled back, and "
                    "any write made after that is outside this transaction and was saved"
                )
            if self._engine.kept_after_failed_rollback(conn):
                # The connection a failed rollback should have discarded was
                # kept, the last one to a ":memory:" database: RELEASE would
                # commit what that rollback left (eDB#394). Raised here, so the
                # handler below rolls the block back as for any error.
                raise sqlite3.OperationalError(
                    "the connection is still in a transaction that a failed rollback "
                    'could not end (it was kept: the last one to a ":memory:" '
                    "database): the block's work is rolled back rather than committed"
                )
            conn.execute(f'RELEASE SAVEPOINT {sp}')
        except BaseException as e:
            # BaseException, so an interrupt (KeyboardInterrupt, SystemExit)
            # rolls the block back too: otherwise the savepoint stays open and
            # every later write on this connection is never committed
            # (eDB#359, as eDB#267).
            if not opened and isinstance(e, sqlite3.Error):
                # SAVEPOINT itself failed, so there is nothing to undo.
                raise
            # current_conn, not conn: reading conn would open a new connection,
            # and an error from that would replace the one on its way out.
            if self._engine.current_conn is not conn:
                # A failed StorageEngine.rollback() inside the block discarded
                # the connection; closing it rolled back the transaction and
                # this savepoint with it, so there is nothing left to roll back.
                raise
            if not conn.in_transaction:
                # The transaction was rolled back inside the block (eDB#393), and
                # this savepoint with it: there is nothing to undo, and ROLLBACK
                # TO would replace the error on its way out with "no such
                # savepoint".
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

