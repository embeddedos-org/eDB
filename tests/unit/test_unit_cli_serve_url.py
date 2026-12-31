"""edb serve prints a docs URL that can be opened."""

import sys
from types import SimpleNamespace

import pytest

from edb import cli


def run_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli.main()


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("0.0.0.0", "http://localhost:8000/docs"),
        ("::", "http://localhost:8000/docs"),
        ("::1", "http://[::1]:8000/docs"),
        ("127.0.0.1", "http://127.0.0.1:8000/docs"),
        ("db.example", "http://db.example:8000/docs"),
    ],
)
def test_the_docs_url(monkeypatch, tmp_path, capsys, host, url):
    bound = {}
    monkeypatch.setitem(
        sys.modules, "uvicorn", SimpleNamespace(run=lambda app, **kwargs: bound.update(kwargs))
    )
    for name in ("EDB_DB_PATH", "EDB_API_HOST", "EDB_API_PORT"):
        monkeypatch.setenv(name, "")  # so what serve exports is undone
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    run_cli(monkeypatch, "serve", "--host", host)
    assert f"API docs: {url}\n" in capsys.readouterr().out
    assert bound["host"] == host
