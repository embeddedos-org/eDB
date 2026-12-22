"""drop_collection() deletes the documents and the name together, or neither."""

import sqlite3

import pytest

from edb.core.database import Database


def _on_second_delete(monkeypatch, db, action):
    real = db.engine.execute

    def execute(sql, params=()):
        if sql.startswith("DELETE FROM _doc_collections"):
            action()
        return real(sql, params)

    monkeypatch.setattr(db.engine, "execute", execute)


def test_no_other_connection_can_write_between_the_deletes(monkeypatch, tmp_db_path):
    with Database(tmp_db_path) as db:
        db.docs.insert("c", {"n": 1})
        other = sqlite3.connect(tmp_db_path, timeout=0)
        refused = []

        def write():
            with pytest.raises(sqlite3.OperationalError, match="locked") as error:
                other.execute("INSERT INTO _documents VALUES ('x', 'c', '{}', 0)")
            refused.append(error)

        _on_second_delete(monkeypatch, db, write)
        db.docs.drop_collection("c")
        other.close()
        assert len(refused) == 1
        assert db.docs.find("c") == [] and db.docs.list_collections() == []


def test_a_failure_undoes_both(monkeypatch, tmp_db_path):
    with Database(tmp_db_path) as db:
        db.docs.insert("c", {"n": 1})

        def fail():
            raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            _on_second_delete(patch, db, fail)
            with pytest.raises(KeyboardInterrupt):
                db.docs.drop_collection("c")
        assert db.docs.count("c") == 1 and db.docs.list_collections() == ["c"]
        assert not db.engine.conn.in_transaction


def test_inside_a_transaction_it_is_the_callers_to_undo(tmp_db_path):
    with Database(tmp_db_path) as db:
        db.docs.insert("c", {"n": 1})
        with pytest.raises(RuntimeError), db.transaction():
            db.docs.drop_collection("c")
            assert db.docs.count("c") == 0
            raise RuntimeError
        assert db.docs.count("c") == 1
