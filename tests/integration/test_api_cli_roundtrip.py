"""The CLI and the HTTP API working on the same database file.

tests/unit/test_unit_cli.py runs each command against a database written with
the Database facade, and the API tests build their own database. Nothing ran
the commands against a file the API had written, or served a file the CLI had
made: an admin from `edb admin create` logging in over HTTP, a backup taken
while the API holds the file open, a restore that brings back users, audit
chain and every store, `edb shell` reading what the API wrote, and `edb check`
over a database whose only internal tables are eDB's own.
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import edb.cli as cli_mod
from edb.api.app import create_app
from edb.config import EDBConfig

ADMIN_PASSWORD = "Cli@Admin12345!"
BOB_PASSWORD = "Cli@Bob12345678!"


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # No EDB_* setting or .env from the developer's machine may reach the config.
    import os

    for name in list(os.environ):
        if name.startswith("EDB_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def run_cli(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["edb", *argv])
    cli_mod.main()


@contextmanager
def api(db_path: Path) -> Iterator[TestClient]:
    config = EDBConfig(
        db_path=str(db_path),
        jwt_secret="j" * 40,
        encryption_key="e" * 40,
        audit_key="a" * 40,
        rate_limit_enabled=False,
    )
    with TestClient(create_app(config)) as client:
        yield client


def _token(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_admin(monkeypatch: pytest.MonkeyPatch, db: Path) -> None:
    run_cli(monkeypatch, ["init", "--db", str(db)])
    run_cli(
        monkeypatch,
        ["admin", "create", "--username", "root", "--password", ADMIN_PASSWORD, "--db", str(db)],
    )


def _write_everything(client: TestClient, h: dict[str, str]) -> None:
    resp = client.post("/auth/register", json={"username": "bob", "password": BOB_PASSWORD})
    assert resp.status_code == 201, resp.text
    calls: list[tuple[str, str, Any]] = [
        ("put", "/kv/colour", {"value": "blue"}),
        ("post", "/docs/notes", {"data": {"text": "héllo"}, "doc_id": "d1"}),
        ("post", "/graph/nodes", {"label": "P", "node_id": "a"}),
        ("post", "/graph/nodes", {"label": "P", "node_id": "b"}),
        ("post", "/graph/edges", {"source_id": "a", "target_id": "b", "relationship": "R"}),
        (
            "post",
            "/sql/tables",
            {
                "name": "items",
                "columns": [
                    {"name": "id", "col_type": "INTEGER", "primary_key": True},
                    {"name": "name", "col_type": "TEXT"},
                ],
            },
        ),
        ("post", "/sql/tables/items/insert", {"data": {"id": 1, "name": "bolt"}}),
    ]
    for method, path, body in calls:
        resp = getattr(client, method)(path, json=body, headers=h)
        assert resp.status_code in (200, 201), (path, resp.text)


def _assert_everything_is_there(client: TestClient, h: dict[str, str]) -> None:
    assert client.get("/kv/colour", headers=h).json()["value"] == "blue"
    assert client.get("/docs/notes/d1", headers=h).json()["data"] == {"text": "héllo"}
    assert client.get("/graph/stats", headers=h).json() == {"node_count": 2, "edge_count": 1}
    rows = client.get("/sql/tables/items", headers=h).json()["rows"]
    assert rows == [{"id": 1, "name": "bolt"}]


def test_an_admin_made_by_the_cli_logs_in_over_http(monkeypatch, tmp_path, capsys):
    db = tmp_path / "edb.db"
    _make_admin(monkeypatch, db)
    assert "Admin user 'root' created successfully" in capsys.readouterr().out

    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        me = client.get("/auth/me", headers=h).json()
        assert (me["username"], me["role"], me["is_active"]) == ("root", "admin", True)
        assert [u["username"] for u in client.get("/admin/users", headers=h).json()] == ["root"]
        assert client.get("/admin/audit/verify", headers=h).json()["valid"] is True


def test_admin_create_on_a_database_with_an_api_admin_adds_none(monkeypatch, tmp_path, capsys):
    db = tmp_path / "edb.db"
    _make_admin(monkeypatch, db)
    capsys.readouterr()
    run_cli(
        monkeypatch,
        ["admin", "create", "--username", "second", "--password", ADMIN_PASSWORD, "--db", str(db)],
    )
    assert "An admin user already exists; 'second' was not created." in capsys.readouterr().out
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        assert [u["username"] for u in client.get("/admin/users", headers=h).json()] == ["root"]
        resp = client.post("/auth/login", json={"username": "second", "password": ADMIN_PASSWORD})
        assert resp.status_code == 401


def test_backup_taken_while_the_api_is_running_holds_its_writes(monkeypatch, tmp_path):
    db = tmp_path / "edb.db"
    dest = tmp_path / "backup.db"
    _make_admin(monkeypatch, db)
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        _write_everything(client, h)
        # The API still has the file open, with its writes possibly in the -wal.
        run_cli(monkeypatch, ["backup", "--db", str(db), "--dest", str(dest)])

    restored = tmp_path / "restored.db"
    run_cli(monkeypatch, ["restore", "--source", str(dest), "--db", str(restored)])
    with api(restored) as client:
        _assert_everything_is_there(client, _token(client, "root", ADMIN_PASSWORD))


def test_a_restore_brings_back_users_and_an_audit_chain_that_still_verifies(monkeypatch, tmp_path):
    db = tmp_path / "edb.db"
    dest = tmp_path / "backup.db"
    _make_admin(monkeypatch, db)
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        _write_everything(client, h)
        checkpoint = client.get("/admin/audit/verify", headers=h).json()["checkpoint"]
        assert checkpoint is not None
    run_cli(monkeypatch, ["backup", "--db", str(db), "--dest", str(dest)])

    restored = tmp_path / "restored.db"
    run_cli(monkeypatch, ["restore", "--source", str(dest), "--db", str(restored)])
    with api(restored) as client:
        bob = _token(client, "bob", BOB_PASSWORD)
        assert client.get("/auth/me", headers=bob).json()["role"] == "read_only"
        h = _token(client, "root", ADMIN_PASSWORD)
        resp = client.get("/admin/audit/verify", params=checkpoint, headers=h)
        assert resp.json()["valid"] is True, resp.json()


def test_a_restore_replaces_what_the_api_wrote_after_the_backup(monkeypatch, tmp_path):
    db = tmp_path / "edb.db"
    dest = tmp_path / "backup.db"
    _make_admin(monkeypatch, db)
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        client.put("/kv/k", json={"value": "before"}, headers=h)
    run_cli(monkeypatch, ["backup", "--db", str(db), "--dest", str(dest)])
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        client.put("/kv/k", json={"value": "after"}, headers=h)
        client.put("/kv/later", json={"value": 1}, headers=h)

    run_cli(monkeypatch, ["restore", "--source", str(dest), "--db", str(db)])
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        assert client.get("/kv/k", headers=h).json()["value"] == "before"
        assert client.get("/kv/later", headers=h).status_code == 404
        assert client.get("/kv/keys", headers=h).json() == {"keys": ["k"]}


def test_the_shell_reads_what_the_api_wrote(monkeypatch, tmp_path, capsys):
    db = tmp_path / "edb.db"
    _make_admin(monkeypatch, db)
    with api(db) as client:
        _write_everything(client, _token(client, "root", ADMIN_PASSWORD))
    capsys.readouterr()

    inputs = iter([".tables", ".collections", ".graph", "SELECT name FROM items", "exit"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))
    run_cli(monkeypatch, ["shell", "--db", str(db)])
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert "items" in lines
    # eDB's own tables are not listed as the user's.
    assert not any(line.startswith("_edb") for line in lines)
    assert "notes" in lines
    assert "Nodes: 2, Edges: 1" in lines
    assert "bolt" in lines
    assert "(1 rows)" in lines


def test_check_passes_a_database_the_api_has_used(monkeypatch, tmp_path, capsys):
    db = tmp_path / "edb.db"
    _make_admin(monkeypatch, db)
    with api(db) as client:
        _write_everything(client, _token(client, "root", ADMIN_PASSWORD))
    capsys.readouterr()
    run_cli(monkeypatch, ["check", "--db", str(db)])
    assert "No view or trigger in" in capsys.readouterr().out


def test_check_finds_a_view_the_api_refuses_but_the_shell_made(monkeypatch, tmp_path, capsys):
    db = tmp_path / "edb.db"
    _make_admin(monkeypatch, db)
    sql = "CREATE VIEW leak AS SELECT * FROM _edb_users"
    with api(db) as client:
        h = _token(client, "root", ADMIN_PASSWORD)
        assert client.post("/sql/execute", json={"sql": sql}, headers=h).status_code == 403

    inputs = iter([sql, "exit"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))
    run_cli(monkeypatch, ["shell", "--db", str(db)])
    capsys.readouterr()

    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, ["check", "--db", str(db)])
    assert exc.value.code == 1
    assert "view 'leak' reaches '_edb_users'" in capsys.readouterr().out
