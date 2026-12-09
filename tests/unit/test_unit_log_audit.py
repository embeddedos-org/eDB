"""AppState.log_audit(): a route's audit write that fails with a database error
is logged, not raised; any other error is raised (eDB#367)."""

import logging
import sqlite3

import pytest

from edb.api.dependencies import AppState
from edb.config import EDBConfig


@pytest.fixture
def state(tmp_path):
    s = AppState(EDBConfig(db_path=str(tmp_path / "a.db")))
    yield s
    s.database.close()


def test_an_entry_is_written(state):
    entry_id = state.log_audit(event_type="query", action="kv_set", user_id="u1", details={"k": 1})
    assert entry_id > 0
    logs = state.audit.get_logs(event_type="query")
    assert [(e["action"], e["user_id"]) for e in logs] == [("kv_set", "u1")]


def test_a_database_error_is_logged_and_answered_with_0(state, monkeypatch, caplog):
    def full(**entry):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(state.audit, "log", full)
    with caplog.at_level(logging.ERROR, logger="edb.api"):
        assert state.log_audit(event_type="admin", action="role_updated", user_id="u9") == 0
    record = next(r for r in caplog.records if "Audit entry not written" in r.getMessage())
    assert record.levelno == logging.ERROR
    assert "'role_updated'" in record.getMessage()
    assert "u9" not in record.getMessage()  # no personal data in the application log
    assert record.exc_info is not None


def test_any_other_error_is_raised(state, monkeypatch):
    def bug(**entry):
        raise TypeError("Object of type set is not JSON serializable")

    monkeypatch.setattr(state.audit, "log", bug)
    with pytest.raises(TypeError):
        state.log_audit(event_type="query", action="kv_set")


def test_disabled_logging_writes_nothing(tmp_path):
    s = AppState(EDBConfig(db_path=str(tmp_path / "b.db"), audit_enabled=False))
    try:
        assert s.log_audit(event_type="query", action="kv_set") == 0
    finally:
        s.database.close()
