"""Database.transaction(): nesting, every subsystem in one block, and the file.

The existing tests cover one level of transaction() (commit, rollback, the
error passing through) and failed rollbacks. These cover what the docstring
promises for ordinary blocks that nest: an inner block that raises is undone
on its own and the enclosing block can still commit, an inner block's work is
only kept if the outermost block commits, and the work of every subsystem
(kv, docs, graph, fts, sql) is one unit. On a file, the tests reopen the
database, so "committed" means on disk.
"""

import pytest

from edb.core import ColumnDefinition, ColumnType, Database, TableSchema


class _BoomError(Exception):
    pass


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "tx.db")


@pytest.fixture
def db(path):
    database = Database(path)
    yield database
    database.close()


def test_a_caught_inner_failure_undoes_only_the_inner_block(db):
    with db.transaction():
        db.kv.set("outer-before", 1)
        with pytest.raises(_BoomError), db.transaction():
            db.kv.set("inner", 2)
            raise _BoomError
        db.kv.set("outer-after", 3)
    assert db.kv.get("outer-before") == 1
    assert db.kv.get("inner") is None
    assert db.kv.get("outer-after") == 3


def test_an_outer_failure_undoes_an_inner_block_that_ended_normally(db):
    with pytest.raises(_BoomError), db.transaction():
        with db.transaction():
            db.kv.set("inner", 1)
        # The inner block released its savepoint, but nothing is committed yet.
        assert db.kv.get("inner") == 1
        raise _BoomError
    assert db.kv.get("inner") is None


def test_nested_blocks_that_end_normally_are_committed_to_disk(db, path):
    with db.transaction():
        db.kv.set("a", 1)
        with db.transaction():
            db.kv.set("b", 2)
            with db.transaction():
                db.kv.set("c", 3)
    db.close()
    with Database(path) as reopened:
        assert reopened.kv.get_many(["a", "b", "c"]) == {"a": 1, "b": 2, "c": 3}


def test_the_connection_is_out_of_its_transaction_after_each_outermost_block(db):
    with db.transaction():
        with db.transaction():
            assert db.engine.conn.in_transaction
        assert db.engine.conn.in_transaction
    assert not db.engine.conn.in_transaction
    with pytest.raises(_BoomError), db.transaction():
        raise _BoomError
    assert not db.engine.conn.in_transaction


def test_a_failure_two_levels_down_undoes_only_that_level(db):
    with db.transaction():
        db.kv.set("level1", 1)
        with db.transaction():
            db.kv.set("level2", 2)
            with pytest.raises(_BoomError), db.transaction():
                db.kv.set("level3", 3)
                raise _BoomError
    assert db.kv.get_many(["level1", "level2", "level3"]) == {"level1": 1, "level2": 2}


def test_a_failed_block_undoes_the_work_of_every_subsystem(db, path):
    db.sql.create_table(
        TableSchema(name="items", columns=[ColumnDefinition(name="n", col_type=ColumnType.INTEGER)])
    )
    db.fts.create_index("notes", ["body"])
    with pytest.raises(_BoomError), db.transaction():
        db.kv.set("k", "v")
        db.docs.insert("col", {"x": 1}, doc_id="d1")
        db.graph.add_node("person", {"name": "ann"}, node_id="n1")
        db.fts.index_document("notes", "f1", {"body": "hello world"})
        db.sql.insert("items", {"n": 1})
        raise _BoomError
    db.close()

    with Database(path) as reopened:
        assert reopened.kv.get("k") is None
        assert reopened.docs.find_by_id("col", "d1") is None
        assert reopened.graph.get_node("n1") is None
        assert reopened.fts.search("notes", "hello") == []
        assert reopened.sql.count("items") == 0


def test_a_committed_block_keeps_the_work_of_every_subsystem(db, path):
    db.sql.create_table(
        TableSchema(name="items", columns=[ColumnDefinition(name="n", col_type=ColumnType.INTEGER)])
    )
    db.fts.create_index("notes", ["body"])
    with db.transaction():
        db.kv.set("k", "v")
        db.docs.insert("col", {"x": 1}, doc_id="d1")
        db.graph.add_node("person", {"name": "ann"}, node_id="n1")
        db.fts.index_document("notes", "f1", {"body": "hello world"})
        db.sql.insert("items", {"n": 1})
    db.close()

    with Database(path) as reopened:
        assert reopened.kv.get("k") == "v"
        assert reopened.docs.find_by_id("col", "d1").data == {"x": 1}
        assert reopened.graph.get_node("n1")["properties"] == {"name": "ann"}
        assert [r.doc_id for r in reopened.fts.search("notes", "hello")] == ["f1"]
        assert reopened.sql.count("items") == 1


def test_a_graph_delete_inside_a_failed_block_keeps_the_node_and_its_edges(db):
    db.graph.add_node("person", node_id="a")
    db.graph.add_node("person", node_id="b")
    db.graph.add_edge("a", "b", "knows")
    with pytest.raises(_BoomError), db.transaction():
        assert db.graph.delete_node("a") is True
        raise _BoomError
    assert db.graph.get_node("a") is not None
    assert db.graph.edge_count() == 1


def test_the_error_from_the_block_is_the_same_object(db):
    error = _BoomError("specific")
    with pytest.raises(_BoomError) as caught, db.transaction():
        raise error
    assert caught.value is error


def test_a_transaction_inside_an_explicit_begin_does_not_commit_it(db):
    db.engine.execute("BEGIN")
    with db.transaction():
        db.kv.set("k", 1)
    # The block was a savepoint of the caller's transaction, so it is still open.
    assert db.engine.conn.in_transaction
    db.engine.rollback()
    assert db.kv.get("k") is None


def test_the_core_package_exports_the_same_classes_as_its_modules():
    import edb.core
    from edb.core.database import Database as DatabaseFromModule
    from edb.core.engine import StorageEngine
    from edb.core.models import ColumnDefinition as ColumnDefinitionFromModule

    assert edb.core.Database is DatabaseFromModule
    assert edb.core.StorageEngine is StorageEngine
    assert edb.core.ColumnDefinition is ColumnDefinitionFromModule
    assert sorted(edb.core.__all__) == [
        "ColumnDefinition",
        "ColumnType",
        "Database",
        "StorageEngine",
        "TableSchema",
    ]
