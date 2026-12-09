"""EDB_AUDIT_ENABLED and EDB_API_RELOAD take effect (part of eDB#383).

Both were accepted by EDBConfig and read by nothing: EDB_AUDIT_ENABLED=false
still wrote every audit entry, and EDB_API_RELOAD=true did not turn reload on.
"""

import logging
import sys

import pytest

import edb.cli as cli_mod
from edb.api.dependencies import AppState
from edb.config import EDBConfig
from edb.core.engine import StorageEngine
from edb.security.audit import AuditLogger

SECRET = "x" * 40


def _count(engine):
    return engine.execute('SELECT COUNT(*) FROM "_edb_audit_log"').fetchone()[0]


# ── EDB_AUDIT_ENABLED ─────────────────────────────────────────────────────


def test_a_disabled_audit_log_writes_nothing():
    engine = StorageEngine(":memory:")
    audit = AuditLogger(engine, enabled=False)
    assert audit.log(event_type="auth", action="login", user_id="u1") == 0
    assert _count(engine) == 0


def test_a_disabled_audit_log_still_reads_and_verifies_what_is_stored():
    engine = StorageEngine(":memory:")
    AuditLogger(engine).log(event_type="auth", action="login", user_id="u1")
    audit = AuditLogger(engine, enabled=False)
    audit.log(event_type="auth", action="logout", user_id="u1")
    assert [entry["action"] for entry in audit.get_logs()] == ["login"]
    assert audit.verify_chain()[0] is True


def test_a_disabled_audit_log_with_a_key_writes_no_key_entry():
    # With a key, opening the log normally writes an "audit_key_enabled" entry.
    engine = StorageEngine(":memory:")
    AuditLogger(engine, key="k" * 32, enabled=False)
    assert _count(engine) == 0


@pytest.mark.parametrize("stored", ["none", "unkeyed"])
def test_a_disabled_audit_log_with_a_key_still_verifies(stored):
    # A logger given a key writes a keyed entry, and verify_chain() reports a
    # keyed log without one as emptied; a disabled logger writes none, so that
    # requirement must not turn an intact log into "tampered".
    engine = StorageEngine(":memory:")
    if stored == "unkeyed":
        AuditLogger(engine).log(event_type="auth", action="login")
    audit = AuditLogger(engine, key="k" * 32, enabled=False)
    assert audit.verify_chain()[0] is True


def test_an_enabled_audit_log_with_a_key_still_requires_a_keyed_entry():
    engine = StorageEngine(":memory:")
    AuditLogger(engine).log(event_type="auth", action="login")
    audit = AuditLogger(engine, key="k" * 32)
    # Opening it with a key wrote the keyed entry; remove it, as an attacker would.
    engine.execute('DELETE FROM "_edb_audit_log" WHERE hash_version = 3')
    engine.commit()
    valid, message = audit.verify_chain()
    assert valid is False
    assert "No keyed entry" in message


@pytest.mark.parametrize("enabled", ["false", 0, None])
def test_enabled_must_be_a_bool(enabled):
    with pytest.raises(TypeError, match="enabled must be a bool"):
        AuditLogger(StorageEngine(":memory:"), enabled=enabled)


def test_the_app_honours_edb_audit_enabled(tmp_path, caplog):
    config = EDBConfig(db_path=str(tmp_path / "off.db"), jwt_secret=SECRET, audit_enabled=False)
    with caplog.at_level(logging.WARNING, logger="edb.api"):
        state = AppState(config)
    try:
        assert state.audit.log(event_type="admin", action="anything") == 0
        assert _count(state.database.engine) == 0
        assert "Audit logging is disabled (EDB_AUDIT_ENABLED=false)" in caplog.text
    finally:
        state.database.close()


def test_the_app_audits_by_default(tmp_path):
    state = AppState(EDBConfig(db_path=str(tmp_path / "on.db"), jwt_secret=SECRET))
    try:
        assert state.audit.log(event_type="admin", action="anything") > 0
    finally:
        state.database.close()


# ── EDB_API_RELOAD ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("argv", "env", "expected"),
    [
        (["serve"], None, False),
        (["serve"], "true", True),
        (["serve", "--reload"], None, True),
        (["serve", "--reload"], "false", True),
    ],
)
def test_serve_reloads_with_the_flag_or_edb_api_reload(monkeypatch, tmp_path, argv, env, expected):
    captured = {}

    class FakeUvicorn:
        @staticmethod
        def run(app, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "uvicorn", FakeUvicorn())
    monkeypatch.chdir(tmp_path)  # no .env from the working directory
    for key in ("EDB_DB_PATH", "EDB_API_HOST", "EDB_API_PORT", "EDB_API_RELOAD"):
        monkeypatch.delenv(key, raising=False)
    if env is not None:
        monkeypatch.setenv("EDB_API_RELOAD", env)
    monkeypatch.setattr(sys, "argv", ["edb", *argv, "--db", str(tmp_path / "s.db")])
    cli_mod.main()
    assert captured["reload"] is expected
