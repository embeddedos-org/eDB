"""A leading ~ in EDB_DB_PATH is the home directory."""

import os

import pytest

from edb.config import EDBConfig


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("~/edb.db", os.path.expanduser("~/edb.db")),
        ("data/~edb.db", "data/~edb.db"),
        (":memory:", ":memory:"),
    ],
)
def test_the_home_directory_is_expanded(monkeypatch, tmp_path, value, expected):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EDB_DB_PATH", value)
    assert EDBConfig(jwt_secret="s", encryption_key="k").db_path == expected
