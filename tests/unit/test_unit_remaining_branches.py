"""Unit tests for the last lines and branches CI's unit job does not reach (eDB#88).

Each test pins one path that only an unusual input or a race reaches, named
after the module it covers. They live in one file so they do not collide with
open pull requests that are changing the per-module test files.
"""

import runpy
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

from edb.core.document import DocumentStore
from edb.core.engine import StorageEngine
from edb.core.graph import GraphStore
from edb.core.keyvalue import KeyValueStore
from edb.core.models import QueryResult
from edb.ebot.translator import NLQueryTranslator
from edb.security.encryption import EncryptionManager
from edb.security.input_validation import InputValidator

# ── core/models.py ────────────────────────────────────────────────────────


def test_query_result_length_is_its_row_count():
    assert len(QueryResult()) == 0
    assert len(QueryResult(rows=[{"a": 1}, {"a": 2}])) == 2


# ── core/engine.py ────────────────────────────────────────────────────────


def test_discard_connection_on_a_thread_without_one_does_nothing(tmp_path):
    engine = StorageEngine(str(tmp_path / "e.db"))
    errors = []

    def fresh_thread():
        try:
            engine.discard_connection()  # this thread never opened a connection
            engine.execute("CREATE TABLE t (a)")  # and can still open one afterwards
        except Exception as e:  # reported below, in the test's own thread
            errors.append(e)

    worker = threading.Thread(target=fresh_thread)
    worker.start()
    worker.join()
    assert errors == []
    assert engine.table_exists("t")
    engine.close()


# ── core/document.py ──────────────────────────────────────────────────────


def _documents_table_without_created_at(path):
    """A _documents table as databases created before created_at had it."""
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE _documents (doc_id TEXT PRIMARY KEY, collection TEXT NOT NULL, "
        "data TEXT NOT NULL, updated_at REAL)"
    )
    conn.commit()
    conn.close()


def test_documents_upgrade_fails_loudly_if_the_column_cannot_be_added(tmp_path, monkeypatch):
    path = str(tmp_path / "d.db")
    _documents_table_without_created_at(path)
    engine = StorageEngine(path)
    real_execute = StorageEngine.execute

    def execute(self, sql, params=()):
        if sql.startswith("ALTER TABLE _documents ADD COLUMN created_at"):
            raise sqlite3.OperationalError("simulated: disk I/O error")
        return real_execute(self, sql, params)

    # The column is still missing afterwards, so this is not the race the
    # store tolerates (another process adding it first): the error must surface.
    monkeypatch.setattr(StorageEngine, "execute", execute)
    with pytest.raises(sqlite3.OperationalError, match="simulated"):
        DocumentStore(engine)
    engine.close()


# ── core/keyvalue.py ──────────────────────────────────────────────────────


def test_get_of_an_expired_key_that_someone_else_deleted_is_none(tmp_path, monkeypatch):
    engine = StorageEngine(str(tmp_path / "k.db"))
    kv = KeyValueStore(engine)
    kv.set("gone", "v", ttl=0.001)
    time.sleep(0.01)
    real_execute = StorageEngine.execute

    def execute(self, sql, params=()):
        if sql.startswith("DELETE FROM _kv WHERE key = ? AND expires_at"):
            # Another request removes the expired row first, so this DELETE
            # finds nothing and get() reads the key again.
            real_execute(self, "DELETE FROM _kv WHERE key = ?", (params[0],))
        return real_execute(self, sql, params)

    monkeypatch.setattr(StorageEngine, "execute", execute)
    assert kv.get("gone") is None
    engine.close()


# ── core/graph.py ─────────────────────────────────────────────────────────


@pytest.fixture
def graph():
    g = GraphStore(StorageEngine(":memory:"))
    for node_id in ("a", "b", "c"):
        g.add_node("N", node_id=node_id)
    g.add_edge("a", "b", "NEXT")
    g.add_edge("b", "c", "NEXT")
    g.add_edge("c", "a", "NEXT")  # a cycle
    return g


def test_traverse_around_a_cycle_visits_each_node_once(graph):
    ids = [n["id"] for n in graph.traverse("a", depth=10)]
    assert sorted(ids) == ["a", "b", "c"]


def test_traverse_from_an_id_that_is_not_a_node_returns_nothing(graph):
    assert graph.traverse("ghost", depth=1) == []


def test_traverse_skips_an_edge_to_a_node_that_no_longer_exists(graph):
    # An edge stored without its target node (possible in older databases).
    graph._e.execute(
        "INSERT INTO _graph_edges (edge_id, src, dst, relationship, properties, weight) "
        "VALUES ('e-dangling', 'a', 'missing', 'NEXT', '{}', 1.0)"
    )
    ids = [n["id"] for n in graph.traverse("a", depth=1)]
    assert sorted(ids) == ["a", "b"]


def test_shortest_path_around_a_cycle(graph):
    assert graph.shortest_path("b", "a") == ["b", "c", "a"]
    # The search comes back to a node it has seen and stops there.
    graph.add_node("N", node_id="d")
    assert graph.shortest_path("a", "d") is None


# ── security/encryption.py ────────────────────────────────────────────────


def test_decrypt_dict_fields_leaves_missing_and_non_text_fields_alone():
    em = EncryptionManager()
    data = {"n": 5, "plain": "x"}
    assert em.decrypt_dict_fields(data, ["n", "absent"]) == data


# ── security/input_validation.py ──────────────────────────────────────────


def test_a_nosql_operator_in_a_query_value_is_reported():
    warnings = InputValidator().validate_query_input({"filter": {"name": "$ne"}})
    assert warnings == ["Potential NoSQL injection at query.filter.name: $ne"]


# ── ebot/translator.py: the insert rule's fall-through paths ──────────────


@pytest.mark.parametrize(
    "text",
    [
        "insert a=1",  # no "into" at all: every split is tried and none fits
        "insert a=1 intox t",  # "into" (and "in") not followed by whitespace
        "insert a=1 into !!",  # "into" followed by no table name
        "insert !!! into t",  # a table, but no key=value data to insert
    ],
)
def test_an_insert_the_rule_cannot_read_is_not_translated_as_one(text):
    result = NLQueryTranslator().translate(text)
    assert result.translated_query is None
    assert result.confidence == 0.0


def test_a_readable_insert_still_is():
    result = NLQueryTranslator().translate("insert a=1 into t")
    assert result.translated_query == {
        "type": "sql",
        "action": "insert",
        "table": "t",
        "data": {"a": "1"},
    }


def test_an_insert_key_with_nothing_after_its_equals_sign_is_skipped():
    # "name=" is followed by a comma, so there is no value to read: the pair
    # is skipped and the next one is still read.
    result = NLQueryTranslator().translate("insert name=, age=3 into t")
    assert result.translated_query["data"] == {"age": "3"}


# ── run_all_tests.py ──────────────────────────────────────────────────────


def _run_all_tests_script():
    return str(Path(__file__).resolve().parents[2] / "run_all_tests.py")


def test_run_all_tests_runs_pytest_and_exits_with_its_code(monkeypatch):
    calls = []

    def run(args, capture_output):
        calls.append(args)
        return subprocess.CompletedProcess(args, returncode=3)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(_run_all_tests_script(), run_name="__main__")
    assert exc.value.code == 3
    assert calls[0][0] == "pytest" and "tests/unit" in calls[0]


def test_loading_run_all_tests_without_running_it_starts_nothing(monkeypatch):
    def run(*args, **kwargs):
        raise AssertionError("pytest was started")

    monkeypatch.setattr(subprocess, "run", run)
    namespace = runpy.run_path(_run_all_tests_script(), run_name="run_all_tests")
    assert callable(namespace["main"])
