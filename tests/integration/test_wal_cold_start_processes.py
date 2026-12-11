"""Processes that open a new database at the same moment all get it (eDB#405).

Real processes race to create the same file, so this lives with the
integration tests; tests/unit/test_unit_wal_cold_start.py covers each case of
the retry deterministically.
"""

import multiprocessing

from edb.core.engine import StorageEngine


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
