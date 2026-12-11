"""Processes that open a new database at the same moment all get it (eDB#405).

The first switch of a new file to WAL mode needs the file to itself, and SQLite
does not wait for the busy timeout there: every connection but the first got
"database is locked" at once. _enable_wal() now waits for the switch the way any
other lock is waited for. The fake connection and clock below make each case
deterministic. tests/integration/test_wal_cold_start_processes.py races real
processes.
"""

import sqlite3
import time
from contextlib import suppress

import pytest

from edb.core.engine import StorageEngine, _enable_wal


def _error(message: str, code: int) -> sqlite3.OperationalError:
    error = sqlite3.OperationalError(message)
    error.sqlite_errorcode = code  # type: ignore[attr-defined]
    return error


def _locked() -> sqlite3.OperationalError:
    return _error("database is locked", sqlite3.SQLITE_BUSY)


class _Result:
    def __init__(self, value: int) -> None:
        self._value = value

    def fetchone(self) -> tuple[int]:
        return (self._value,)


class _Connection:
    """Answers PRAGMA journal_mode=WAL from a script, counting the attempts.

    It also keeps a busy timeout, recording what it was at each attempt.
    """

    def __init__(self, switches: list[Exception | None]) -> None:
        self._switches = switches
        self.attempts = 0
        self.busy_timeout = 5000
        self.busy_timeouts_seen: list[int] = []

    def execute(self, sql: str) -> _Result | None:
        if sql == "PRAGMA busy_timeout":
            return _Result(self.busy_timeout)
        if sql.startswith("PRAGMA busy_timeout="):
            self.busy_timeout = int(sql.split("=")[1])
            return None
        assert sql == "PRAGMA journal_mode=WAL"
        self.attempts += 1
        self.busy_timeouts_seen.append(self.busy_timeout)
        outcome = self._switches.pop(0)
        if outcome is not None:
            raise outcome
        return None


class _Clock:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _enable(conn: _Connection, clock: _Clock, timeout: float = 5.0) -> None:
    _enable_wal(conn, timeout=timeout, clock=clock, sleep=clock.sleep)  # type: ignore[arg-type]


def test_the_switch_is_retried_until_the_lock_is_free():
    conn = _Connection(switches=[_locked(), _locked(), None])
    clock = _Clock()
    _enable(conn, clock)
    assert conn.attempts == 3
    assert len(clock.sleeps) == 2


@pytest.mark.parametrize("code", [sqlite3.SQLITE_BUSY_RECOVERY, sqlite3.SQLITE_BUSY_SNAPSHOT])
def test_an_extended_busy_code_is_waited_for_too(code):
    # SQLite reports some busy cases with an extended code: SQLITE_BUSY plus detail.
    conn = _Connection(switches=[_error("database is locked", code), None])
    clock = _Clock()
    _enable(conn, clock)
    assert conn.attempts == 2


def test_a_lock_held_past_the_timeout_is_raised():
    attempts = 1000
    conn = _Connection(switches=[_locked()] * attempts)
    clock = _Clock()
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        _enable(conn, clock, timeout=0.05)
    # It waited until the timeout, as long as a connection waits for any lock, and no longer.
    assert 0.05 <= clock.now < 0.05 + 0.02
    assert conn.attempts < attempts


def test_any_other_error_is_raised_at_once():
    conn = _Connection(switches=[_error("disk I/O error", sqlite3.SQLITE_IOERR)])
    clock = _Clock()
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        _enable(conn, clock)
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "switches",
    [[_locked(), None], [_error("disk I/O error", sqlite3.SQLITE_IOERR)], [_locked()] * 1000],
    ids=["switched", "other error", "timed out"],
)
def test_each_attempt_fails_at_once_and_the_busy_timeout_is_restored(switches):
    # An attempt SQLite waits on would wait the connection's whole busy
    # timeout, so a late one could double the bound: the loop does the waiting.
    conn = _Connection(switches=switches)
    clock = _Clock()
    with suppress(sqlite3.OperationalError):
        _enable(conn, clock, timeout=0.05)
    assert conn.busy_timeouts_seen and set(conn.busy_timeouts_seen) == {0}
    assert conn.busy_timeout == 5000


def test_a_lock_sqlite_waits_on_is_waited_for_once(tmp_path):
    # A writer holding an exclusive lock on a file not yet in WAL mode is a
    # lock SQLite applies the busy timeout to: each attempt used to wait the
    # connection's 5 seconds before failing, whatever the loop's own timeout.
    path = str(tmp_path / "held.db")
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("CREATE TABLE t (a)")
    conn = sqlite3.connect(path, timeout=5.0)
    started = time.monotonic()
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            _enable_wal(conn, timeout=0.2)
        assert time.monotonic() - started < 2.5
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        conn.close()
        holder.close()


def test_a_new_file_is_opened_in_wal_mode(tmp_path):
    engine = StorageEngine(str(tmp_path / "new.db"))
    assert engine.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    engine.close()
