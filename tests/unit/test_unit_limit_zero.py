"""Each store's rule for limit=0, as its docstring states it (eDB#363).

The key-value and document stores return an empty list for a limit of 0; the
relational, graph and audit stores refuse it with ValueError, as the routes do.
The docstrings say so, and these tests keep them true.
"""

import pytest

from edb.core.database import Database
from edb.security.audit import AuditLogger


@pytest.fixture
def db():
    database = Database(":memory:")
    database.kv.set("a", 1)
    database.docs.insert("docs_items", {"n": 1})
    database.sql.execute_raw("CREATE TABLE rows (id INTEGER PRIMARY KEY, n INT)")
    yield database
    database.close()


def test_list_keys_returns_nothing_for_a_limit_of_zero(db):
    assert db.kv.list_keys(limit=0) == []


def test_document_find_returns_nothing_for_a_limit_of_zero(db):
    assert db.docs.find("docs_items", limit=0) == []


def test_relational_select_refuses_a_limit_of_zero(db):
    with pytest.raises(ValueError, match="limit must be between 1"):
        db.sql.select("rows", limit=0)


def test_graph_find_nodes_refuses_a_limit_of_zero(db):
    with pytest.raises(ValueError, match="limit must be between 1"):
        db.graph.find_nodes(limit=0)


def test_audit_get_logs_refuses_a_limit_of_zero(db):
    logger = AuditLogger(db.engine, key="test-key")
    with pytest.raises(ValueError, match="limit must be between 1"):
        logger.get_logs(limit=0)


def test_document_find_accepts_a_limit_past_sqlites_range(db):
    # Documented on find(): no upper bound, unlike list_keys() (eDB#363 review).
    assert len(db.docs.find("docs_items", limit=10**19)) == 1
    with pytest.raises(ValueError, match="limit must be between"):
        db.kv.list_keys(limit=10**19)


@pytest.mark.parametrize("name", ["limit", "offset"])
def test_every_store_refuses_a_bool_a_float_and_a_negative_number(db, name):
    # Each docstring names these errors.
    logger = AuditLogger(db.engine, key="test-key")
    calls = [
        lambda **page: db.kv.list_keys(**page),
        lambda **page: db.docs.find("docs_items", **page),
        lambda **page: db.sql.select("rows", **page),
        lambda **page: db.graph.find_nodes(**page),
        lambda **page: logger.get_logs(**page),
    ]
    for call in calls:
        for value in (True, 1.0):
            with pytest.raises(TypeError, match=f"{name} must be an int"):
                call(**{name: value})
        with pytest.raises(ValueError, match=f"{name} must"):
            call(**{name: -1})


@pytest.mark.parametrize("name", ["limit", "offset"])
def test_every_store_but_documents_refuses_a_value_past_sqlites_range(db, name):
    logger = AuditLogger(db.engine, key="test-key")
    for call in (
        lambda **page: db.kv.list_keys(**page),
        lambda **page: db.sql.select("rows", **page),
        lambda **page: db.graph.find_nodes(**page),
        lambda **page: logger.get_logs(**page),
    ):
        with pytest.raises(ValueError, match=f"{name} must be between"):
            call(**{name: 2**63})
