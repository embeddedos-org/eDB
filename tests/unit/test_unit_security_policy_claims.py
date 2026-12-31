"""The behaviour SECURITY.md describes."""

import sqlite3

from edb.auth.users import UserManager
from edb.config import EDBConfig
from edb.core.database import Database


def test_there_is_no_default_account():
    with Database(":memory:") as db:
        assert UserManager(db.engine).list_users() == []


def test_the_stores_do_not_encrypt(tmp_path):
    path = str(tmp_path / "x.db")
    with Database(path) as db:
        db.kv.set("k", "plain text")
    raw = sqlite3.connect(path)
    assert raw.execute("SELECT value FROM _kv").fetchone() == ('"plain text"',)
    raw.close()


def test_rate_limiting_is_on_by_default():
    assert EDBConfig.model_fields["rate_limit_enabled"].default is True
