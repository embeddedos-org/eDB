"""get_logs(event_type='') filters; only None means every type."""

from edb.core.engine import StorageEngine
from edb.security.audit import AuditLogger


def test_an_empty_event_type_is_not_no_filter():
    log = AuditLogger(StorageEngine(":memory:"))
    log.log("auth", "login")
    assert log.get_logs(event_type="") == []
    assert len(log.get_logs(event_type="auth")) == 1
    assert len(log.get_logs()) == 1
