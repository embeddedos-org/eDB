"""verify_chain() does not hold the whole audit log in memory."""

import tracemalloc

from edb.core.engine import StorageEngine
from edb.security.audit import AUDIT_TABLE, AuditLogger


def peak(entries):
    log = AuditLogger(StorageEngine(":memory:"))
    for _ in range(entries):
        log.log("query", "kv_set", details={"key": "k" * 500})
    log.verify_chain()  # anything cached by the first call is not counted
    tracemalloc.start()
    try:
        assert log.verify_chain() == (True, f"Audit chain verified: {entries} entries intact")
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_memory_does_not_grow_with_the_log():
    assert peak(1000) < 2 * peak(100)


def test_a_tampered_entry_ends_the_read():
    engine = StorageEngine(":memory:")
    log = AuditLogger(engine)
    for _ in range(3):
        log.log("query", "kv_set")
    engine.execute(f'UPDATE "{AUDIT_TABLE}" SET action = ? WHERE id = 1', ("x",))
    assert log.verify_chain() == (False, "Tampered entry detected at ID 1")
    log.log("query", "kv_set")  # the statement is closed, so writes go on
