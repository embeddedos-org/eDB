"""Processes that open a new database at the same moment all get it (eDB#405).

The first switch of a new file to WAL mode needs the file to itself, and SQLite
does not wait for the busy timeout there: every connection but the first got
"database is locked" at once. _enable_wal() now waits for the switch the way any
other lock is waited for. The fake connection and clock below make each case
deterministic; the last test races real processes.
"""

import multiprocessing
import sqlite3

import pytest

from edb.core.engine import StorageEngine, _enable_wal


def _error(message: str, code: int) -> sqlite3.OperationalError:
    error = sqlite3.OperationalError(message)
    error.sqlite_errorcode = code  # type: ignore[attr-defined]
    return error


def _locked() -> sqlite3.OperationalError:
    return _error("database is locked", sqlite3.SQLITE_BUSY)


class _Connection:
    """Answers PRAGMA journal_mode=WAL from a script, counting the attempts."""

    def __init__(self, switches: list[Exception | None]) -> None:
        self._switches = switches
        self.attempts = 0

    def execute(self, sql: str) -> None:
        assert sql == "PRAGMA journal_mode=WAL"
        self.attempts += 1
        outcome = self._switches.pop(0)
        if outcome is not None:
            raise outcome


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


def test_a_new_file_is_opened_in_wal_mode(tmp_path):
    engine = StorageEngine(str(tmp_path / "new.db"))
    assert engine.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    engine.close()


def _open(path, start, results):
    # A time limit, so a process that never arrives cannot leave the others waiting.
    start.wait(timeout=30)
    try:
        StorageEngine(path).close()
        results.put("ok")
    except Exception as e:  # reported by the test, not lost in the child
        results.put(f"{type(e).__name__}: {e}")


def test_processes_that_open_a_new_file_at_once_all_get_it(tmp_path):
    # Real processes, started together on a file none has created: on master
    # most of them failed at once with "database is locked".
    context = multiprocessing.get_context("spawn")
    workers = 4
    for trial in range(5):
        path = str(tmp_path / f"new-{trial}.db")
        start, results = context.Barrier(workers), context.Queue()
        processes = [
            context.Process(target=_open, args=(path, start, results), daemon=True)
            for _ in range(workers)
        ]
        for process in processes:
            process.start()
        try:
            outcomes = [results.get(timeout=60) for _ in processes]
        finally:
            # Stopped even when one failed to report, so none is left running.
            for process in processes:
                process.join(timeout=10)
                if process.is_alive():
                    process.terminate()
        assert outcomes == ["ok"] * workers
