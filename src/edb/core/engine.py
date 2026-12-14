"""EoS eDB StorageEngine — SQLite-backed low-level storage layer."""
from __future__ import annotations

import contextlib
import functools
import logging
import sqlite3
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar, cast

logger = logging.getLogger("edb.core.engine")

# Seconds a connection waits for another one's lock before "database is locked";
# Python's default, stated here.
_BUSY_TIMEOUT = 5.0


def _is_busy(error: sqlite3.Error) -> bool:
    """Whether SQLite refused because another connection holds the lock."""
    code = getattr(error, "sqlite_errorcode", None)
    # The low byte is the primary code; the extended ones add detail above it.
    return code is not None and code & 0xFF == sqlite3.SQLITE_BUSY


def _enable_wal(
    conn: sqlite3.Connection,
    timeout: float = _BUSY_TIMEOUT,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Ask SQLite for WAL mode, waiting for a connection doing the same.

    The first switch of a new file needs the file to itself, and SQLite does
    not wait for the busy timeout there: a process that opened the same new
    file at the same moment got "database is locked" at once (eDB#405). The
    switch is retried until `timeout`, as any other lock is waited for, and
    then the error is raised. Once another connection has switched the file,
    the retry finds it in WAL mode and returns at once.

    SQLite does wait for its busy timeout on some other locks, so an attempt
    started just before the deadline could wait that long again: the
    connection's busy timeout is 0 during the loop, which makes each attempt
    fail at once and leaves all the waiting to the loop, and it is restored
    after. SQLite can also decline WAL mode without an error (a file system
    that does not support it); the file then keeps the mode it had, as it did
    before this retry existed.
    """
    deadline = clock() + timeout
    restore = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute("PRAGMA busy_timeout=0")
    try:
        while True:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as error:
                if not _is_busy(error) or clock() >= deadline:
                    raise
            sleep(0.01)
    finally:
        conn.execute(f"PRAGMA busy_timeout={int(restore)}")


class _Connection(sqlite3.Connection):
    """A plain sqlite3 connection that, unlike the base class, can be weakly referenced."""


class StoredTextError(sqlite3.DataError):
    """Text read from the database is not valid UTF-8: damage in the database.

    sqlite3 reported it as an OperationalError, the error a bad query gives,
    with the stored text in the message (eDB#406). This error says what it is
    and leaves the text out. It is still an sqlite3.Error, so code that carries
    on past a database error still does.
    """


def _decode_text(data: bytes) -> str:
    """Decode a stored text value, as sqlite3 does, or raise StoredTextError."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # Raised outside the except block, so the UnicodeDecodeError, which holds
    # the stored bytes, is not kept as this error's context.
    raise StoredTextError("Stored text is not valid UTF-8; the database may be damaged")


F = TypeVar("F", bound=Callable[..., Any])


def owns_transaction(method: F) -> F:
    """Run a store method inside StorageEngine.owning() (eDB#267).

    The method opens its own transaction (BEGIN, or a savepoint), so it marks
    that work as eDB's own. The engine is the store's ``_e`` or ``_engine``.
    """

    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        engine = self._e if hasattr(self, "_e") else self._engine
        with engine.owning():
            return method(self, *args, **kwargs)

    return cast(F, wrapper)


class StorageEngine:
    """Thread-safe SQLite storage engine used by all eDB subsystems."""

    def __init__(self, path: str = ":memory:") -> None:
        self._path = path
        self._local = threading.local()
        # Every open connection, so close() can close the ones other threads opened.
        # Weak references, so a connection is still freed when its thread exits.
        self._conns: weakref.WeakSet[_Connection] = weakref.WeakSet()
        self._conns_lock = threading.Lock()
        # close() bumps this; a thread whose connection is older opens a new one.
        self._generation = 0
        # sqlite3.connect(":memory:") gives every connection its own empty
        # database, so ":memory:" is opened as a named in-memory database
        # (SQLite's memdb VFS, SQLite 3.36+) that all of this engine's connections
        # share; each thread keeps its own connection and transactions. Unlike a
        # file, memdb has no WAL: while one connection has a write transaction
        # open, the others wait for it (up to the busy timeout), even to read.
        # It lives in this process's memory: a child made by os.fork() gets a
        # copy, not a shared database, so it must open its own Database.
        # The database exists while a connection is open; _keeper holds one until close().
        self._uri = f"file:/edb-{uuid.uuid4().hex}?vfs=memdb" if path == ":memory:" else None
        self._keeper: sqlite3.Connection | None = None
        # Connections discard_connection() had to keep, possibly still in their
        # transaction (see kept_after_failed_rollback()).
        self._kept_in_transaction: weakref.WeakSet[sqlite3.Connection] = weakref.WeakSet()
        # Whether that set may hold a connection. _get_conn() runs before every
        # statement, and a bool is cheaper to test there than the WeakSet is. It
        # is changed only under _conns_lock, together with the set.
        self._has_kept = False
        # Ensure the file exists
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Open a connection on the calling thread
        self._get_conn()

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(
                self._uri or self._path,
                uri=self._uri is not None,
                check_same_thread=False,
                isolation_level=None,
                factory=_Connection,
                timeout=_BUSY_TIMEOUT,
            )
        except sqlite3.OperationalError as e:
            if self._uri is not None and "no such vfs" in str(e):
                raise RuntimeError(
                    'A ":memory:" database needs SQLite 3.36 or newer with the memdb '
                    f"VFS; this Python uses SQLite {sqlite3.sqlite_version}"
                ) from e
            raise
        conn.text_factory = _decode_text
        conn.row_factory = sqlite3.Row
        _enable_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        with self._conns_lock:
            self._conns.add(conn)
            if self._uri is not None and self._keeper is None:
                self._keeper = conn
        return conn

    def _get_conn(self) -> sqlite3.Connection:
        # threading.local() attributes are untyped (Any); keep the
        # connection in a typed local so this never returns Any.
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None or getattr(self._local, "generation", None) != self._generation:
            # Read the generation first: if close() runs while this connection is
            # being opened, the next call sees the stale generation and reopens.
            generation = self._generation
            conn = self._connect()
            self._local.conn = conn
            self._local.generation = generation
        elif (
            self._has_kept
            and not conn.in_transaction
            and conn in self._kept_in_transaction
        ):
            # A kept connection's transaction has ended, with whatever a failed
            # rollback left in it: clear the mark before this call can start a
            # new transaction on it (eDB#394). Only that connection's own thread
            # marks it, so other threads skip the lock while a mark is set.
            with self._conns_lock:
                self._kept_in_transaction.discard(conn)
                self._has_kept = bool(self._kept_in_transaction)
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        return self._get_conn()

    @property
    def current_conn(self) -> sqlite3.Connection | None:
        """The calling thread's connection, or None if it has none; never opens one.

        Unlike `conn`, reading it has no side effect, so it can be compared with a
        connection held earlier to tell whether discard_connection() or close()
        has replaced it. A connection close() has closed counts as none.

        Returns the connection, or None.

        Example::

            engine = StorageEngine("app.db")
            conn = engine.conn
            assert engine.current_conn is conn
            engine.discard_connection()
            assert engine.current_conn is None  # engine.conn would open a new one
        """
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if getattr(self._local, "generation", None) != self._generation:
            return None
        return conn

    def kept_after_failed_rollback(self, conn: sqlite3.Connection) -> bool:
        """Whether conn may hold work that a failed rollback should have undone.

        discard_connection() replaces a connection a rollback could not end,
        and closing it undoes that work. The last connection to a ":memory:"
        database is kept instead, so it can still be in that transaction, with
        the work in it. That holds until the transaction ends: the next use of
        the connection after that clears the mark (eDB#394).

        Returns True for such a connection while it is still in a transaction.

        Example::

            engine = StorageEngine(":memory:")
            assert not engine.kept_after_failed_rollback(engine.conn)
        """
        return conn in self._kept_in_transaction and conn.in_transaction

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, params_seq: list[tuple]) -> sqlite3.Cursor:
        return self.conn.executemany(sql, params_seq)

    @contextlib.contextmanager
    def owning(self) -> Iterator[None]:
        """Mark the work inside as one of eDB's own transactions (eDB#267).

        A transaction eDB opens (BEGIN, or a savepoint outside one) is owned by
        the code that opened it, which commits or rolls it back. Inside this
        block, commit() may return early without a warning, because the owner
        will end the transaction. Any other open transaction is one commit()
        cannot finish, so it is logged. The mark is per thread.
        """
        self._local.owning = getattr(self._local, "owning", 0) + 1
        try:
            yield
        finally:
            self._local.owning -= 1

    def commit(self) -> None:
        # Only commit if not inside an explicit transaction (BEGIN)
        if self.conn.in_transaction:
            if getattr(self._local, "owning", 0) == 0:
                # Not opened by eDB: the write this call was meant to save stays
                # uncommitted, and a later write on this connection would be
                # skipped the same way (eDB#267).
                logger.warning(
                    "commit() skipped: this connection is in a transaction eDB did not "
                    "open, so the write is not saved until that transaction ends"
                )
            return
        self.conn.commit()

    def rollback(self) -> None:
        """Roll back the calling thread's transaction.

        If the rollback itself fails, the connection can be left inside the
        transaction, where commit() does nothing, so every later write on it
        would look saved and never be (eDB#267). The connection is then
        discarded (see discard_connection()) before the error is raised, and this
        thread's next call opens a new one.
        """
        try:
            self.conn.rollback()
        except sqlite3.Error:
            self.discard_connection()
            raise

    def discard_connection(self) -> None:
        """Replace the calling thread's connection with a new one.

        For a connection that may be stuck in a transaction a ROLLBACK could not
        end. It is closed first, which makes SQLite roll that transaction back and
        releases its locks, and this thread's next call opens a new connection.
        Other threads' connections are not touched. A ":memory:" database lives
        only while a connection is open, so its last open connection is kept, with
        a warning, and the caller gets the error it is handling, as without this
        method.

        Takes no arguments and returns None.

        Example::

            engine = StorageEngine("app.db")
            engine.execute("BEGIN")
            stuck = engine.conn
            engine.discard_connection()  # closes stuck, rolling its BEGIN back
            assert engine.conn is not stuck
            assert not engine.conn.in_transaction
        """
        old: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if old is None:
            return
        with self._conns_lock:
            others = [c for c in self._conns if c is not old]
            if self._uri is not None and not others:
                logger.warning(
                    'Kept the last connection to a ":memory:" database: closing it '
                    "would free the database. It may still be in its transaction, "
                    "so later writes on this thread may not be saved."
                )
                self._kept_in_transaction.add(old)
                self._has_kept = True
                return
            self._conns.discard(cast(_Connection, old))
            # A connection kept earlier may be closed now that another one
            # exists; a closed connection is no longer kept.
            self._kept_in_transaction.discard(old)
            self._has_kept = bool(self._kept_in_transaction)
            if self._keeper is old:
                self._keeper = others[0] if others else None
        self._local.conn = None
        with contextlib.suppress(sqlite3.Error):
            old.close()

    def close(self) -> None:
        """Close every connection the engine has open, in all threads.

        Call it once no other thread is using the engine: a thread in the middle
        of a call gets an error, and its open transaction is rolled back. The
        engine stays usable afterwards; the next call in any thread opens a new
        connection. For ":memory:" that is a new, empty database with no tables,
        so a Database built on it must be created again rather than reused.
        """
        with self._conns_lock:
            for conn in list(self._conns):
                conn.close()
            self._conns.clear()
            self._kept_in_transaction.clear()
            self._has_kept = False
            self._keeper = None
            self._generation += 1

    def backup(self, dest: str) -> None:
        """Back up the database file to *dest* via SQLite's online backup API.

        The CLI `edb backup` command calls this; it previously raised
        AttributeError because the method did not exist.
        """
        if self._path == ":memory:":
            raise ValueError("cannot back up an in-memory database to a file")
        dest_conn = sqlite3.connect(dest)
        try:
            self.conn.backup(dest_conn)
        finally:
            dest_conn.close()

    @staticmethod
    def backup_problem(path: str) -> str | None:
        """Why the file at *path* is not a usable eDB backup, or None if it is.

        The file must have no live -wal beside it, open as a SQLite database,
        pass PRAGMA quick_check and hold at least one of eDB's own tables
        (edb.core.tables.EDB_TABLES): an empty file opens as an empty database,
        and another program's SQLite file passes the check too (eDB#314). The
        file is opened read-only and creates no -wal or -shm beside it. `edb
        restore` calls this on its copy before replacing the database (eDB#317).

        A copy of a database file made while eDB had it open, without its -wal,
        is a valid older snapshot and passes: nothing in the file shows the
        writes it is missing. StorageEngine.backup() makes a complete one.

        Args:
            path: The file to check.

        Returns:
            None if the file can be restored, otherwise a one-line reason.

        Example::

            db = Database("app.db")  # edb.core.database; creates eDB's tables
            db.engine.backup("backup.db")
            db.close()
            assert StorageEngine.backup_problem("backup.db") is None
            assert StorageEngine.backup_problem("notes.txt") == "file is not a database"
        """
        from .tables import EDB_TABLES

        # Checked first: the open below is immutable, which ignores a -wal, so a
        # database with writes still in its -wal would be judged on its older
        # main file alone, and could even be refused for the wrong reason. A
        # -wal can also be non-empty with nothing pending (SQLite resets it
        # after a checkpoint without truncating it), and this check cannot
        # tell the two apart, so it refuses without claiming writes are missing.
        wal = Path(str(Path(path).resolve()) + "-wal")
        if wal.is_file() and wal.stat().st_size > 0:
            return (
                f"it has a live {wal.name} beside it, which this check cannot read; "
                "check a copy made by edb backup instead"
            )
        try:
            # immutable=1: a WAL-mode file opened only read-only still gets a -wal
            # and -shm beside it, which `edb restore` left behind next to every
            # temporary copy it checked. Immutable opens take no locks and create
            # neither; the file is not written while it is checked.
            uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
            conn = sqlite3.connect(uri, uri=True)
            try:
                # One error is enough to refuse, and keeps the message to one line.
                check = [row[0] for row in conn.execute("PRAGMA quick_check(1)")]
                placeholders = ", ".join("?" * len(EDB_TABLES))
                found = conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master"
                    f" WHERE type = 'table' AND name IN ({placeholders})",
                    EDB_TABLES,
                ).fetchone()[0]
            finally:
                conn.close()
        except sqlite3.DatabaseError as e:
            return str(e)
        if check != ["ok"]:
            # SQLite's report spans lines ("*** in database main ***" first).
            return " ".join(" ".join(check).split())
        if found == 0:
            return "it holds none of eDB's tables"
        return None

    def table_exists(self, name: str) -> bool:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return row is not None

    def fetchone(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        # Cursor.fetchone() is untyped in typeshed (Any); cast so callers
        # get the declared Row | None instead of Any.
        return cast("sqlite3.Row | None", self.conn.execute(sql, params).fetchone())

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def __repr__(self) -> str:
        return f"StorageEngine(path={self._path!r})"

    @property
    def engine(self) -> StorageEngine:
        """Self-reference for compatibility with code that calls .engine on StorageEngine."""
        return self
