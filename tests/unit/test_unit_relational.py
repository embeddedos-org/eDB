# SPDX-License-Identifier: MIT
"""Unit tests for the relational store (issue #88 coverage drive).

Covers edb/core/relational.py — measured at 78.57% by the unit
suite before this file, the largest unit-owned uncovered module:
QueryResult semantics (including last_row_id reporting the
insert id, not the affected count), the create_table DDL matrix
(every column type, PRIMARY KEY / NOT NULL / UNIQUE placement),
insert / insert_many, select (columns, where, order, limit,
offset), update, delete, and execute_raw.
"""

import sqlite3

import pytest

from edb.core.engine import StorageEngine
from edb.core.json_limits import MAX_JSON_DEPTH
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.core.relational import QueryResult, RelationalStore


@pytest.fixture
def store():
    return RelationalStore(StorageEngine(":memory:"))


@pytest.fixture
def users(store):
    store.create_table(
        TableSchema(
            name="users",
            columns=[
                ColumnDefinition("id", ColumnType.INTEGER, primary_key=True),
                ColumnDefinition("name", ColumnType.TEXT, nullable=False),
                ColumnDefinition("email", ColumnType.TEXT, unique=True),
                ColumnDefinition("age", ColumnType.INTEGER),
            ],
        )
    )
    return store


def seed_users(store, n=3):
    rows = [{"name": f"user{i}", "email": f"user{i}@example.com", "age": 20 + i} for i in range(n)]
    return store.insert_many("users", rows)


class TestQueryResult:
    def test_defaults(self):
        result = QueryResult()
        assert result.rows == []
        assert result.affected_rows == 0
        assert result.columns == []
        assert result.last_insert_id == 0
        assert result.row_count == 0
        assert len(result) == 0

    def test_row_count_and_len_follow_rows(self):
        result = QueryResult(rows=[{"a": 1}, {"a": 2}])
        assert result.row_count == 2
        assert len(result) == 2

    def test_last_row_id_is_insert_id_not_affected_count(self):
        # Regression pin: last_row_id previously returned
        # affected_rows, so ids 1, 2, 3 reported a last id of 1.
        result = QueryResult(affected_rows=1, last_insert_id=3)
        assert result.last_row_id == 3


class TestCreateTable:
    def test_all_column_types(self, store):
        store.create_table(
            TableSchema(
                name="all_types",
                columns=[
                    ColumnDefinition("i", ColumnType.INTEGER),
                    ColumnDefinition("r", ColumnType.REAL),
                    ColumnDefinition("t", ColumnType.TEXT),
                    ColumnDefinition("b", ColumnType.BLOB),
                    ColumnDefinition("flag", ColumnType.BOOLEAN),
                    ColumnDefinition("j", ColumnType.JSON),
                ],
            )
        )
        assert "all_types" in store.list_tables()
        result = store.insert(
            "all_types",
            {"i": 1, "r": 1.5, "t": "x", "b": b"\x01", "flag": True, "j": "{}"},
        )
        assert result.affected_rows == 1

    def test_create_is_idempotent(self, users):
        users.create_table(
            TableSchema(
                name="users",
                columns=[
                    ColumnDefinition(name, ColumnType.TEXT)
                    for name in ("id", "name", "email", "age")
                ],
            )
        )
        assert "users" in users.list_tables()

    def test_primary_key_suppresses_not_null_and_unique(self, store):
        # A primary-key column must not also gain NOT NULL / UNIQUE
        # suffixes from the flags; insertion without the key still
        # auto-assigns it.
        store.create_table(
            TableSchema(
                name="pk_flags",
                columns=[
                    ColumnDefinition(
                        "id",
                        ColumnType.INTEGER,
                        primary_key=True,
                        nullable=False,
                        unique=True,
                    ),
                    ColumnDefinition("v", ColumnType.TEXT),
                ],
            )
        )
        result = store.insert("pk_flags", {"v": "a"})
        assert result.last_insert_id == 1

    def test_not_null_enforced(self, users):
        with pytest.raises(sqlite3.IntegrityError):
            users.insert("users", {"email": "noname@example.com"})

    def test_unique_enforced(self, users):
        users.insert("users", {"name": "one", "email": "dup@example.com"})
        with pytest.raises(sqlite3.IntegrityError):
            users.insert("users", {"name": "two", "email": "dup@example.com"})

    def test_column_default_fills_omitted_columns(self, store):
        store.create_table(
            TableSchema(
                name="products",
                columns=[
                    ColumnDefinition("id", ColumnType.INTEGER, primary_key=True),
                    ColumnDefinition("name", ColumnType.TEXT, nullable=False),
                    ColumnDefinition("in_stock", ColumnType.BOOLEAN, default=True),
                    ColumnDefinition("qty", ColumnType.INTEGER, default=-1),
                    ColumnDefinition("price", ColumnType.REAL, default=9.5),
                    ColumnDefinition("note", ColumnType.TEXT, default="it's new"),
                    ColumnDefinition("raw", ColumnType.BLOB, default=b"\x00\xff"),
                    ColumnDefinition("tag", ColumnType.TEXT),
                ],
            )
        )
        store.insert("products", {"name": "widget"})
        row = store.select("products").rows[0]
        assert row["in_stock"] == 1
        assert row["qty"] == -1
        assert row["price"] == 9.5
        assert row["note"] == "it's new"
        assert row["raw"] == b"\x00\xff"
        assert row["tag"] is None

    def test_column_default_does_not_override_given_value(self, store):
        store.create_table(
            TableSchema(
                name="flags",
                columns=[ColumnDefinition("on_", ColumnType.BOOLEAN, default=True)],
            )
        )
        store.insert("flags", {"on_": False})
        assert store.select("flags").rows[0]["on_"] == 0

    @pytest.mark.parametrize("bad", [[1], {"a": 1}, float("nan"), float("inf")])
    def test_unsupported_column_default_rejected(self, store, bad):
        schema = TableSchema(
            name="bad_default",
            columns=[ColumnDefinition("v", ColumnType.TEXT, default=bad)],
        )
        with pytest.raises(ValueError, match="Unsupported column default"):
            store.create_table(schema)
        assert "bad_default" not in store.list_tables()


class TestDropAndListTables:
    def test_list_tables_empty(self, store):
        assert store.list_tables() == []

    def test_list_tables_hides_sqlite_internal_tables(self, store):
        # AUTOINCREMENT makes SQLite create its own sqlite_sequence table.
        store.execute_raw("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        store.insert("t", {"id": 1})
        assert store.list_tables() == ["t"]

    def test_drop_table(self, users):
        assert "users" in users.list_tables()
        users.drop_table("users")
        assert "users" not in users.list_tables()

    def test_drop_missing_table_is_a_no_op(self, store):
        store.drop_table("never_existed")


class TestInsert:
    def test_insert_reports_id_and_count(self, users):
        first = users.insert("users", {"name": "a", "email": "a@example.com"})
        second = users.insert("users", {"name": "b", "email": "b@example.com"})
        assert first.affected_rows == 1
        assert first.rows == []
        assert first.last_insert_id == 1
        assert second.last_insert_id == 2
        assert second.last_row_id == 2

    def test_insert_many(self, users):
        result = seed_users(users, 3)
        assert result.affected_rows == 3
        # The id of the batch's last row, as insert() reports its row's id.
        assert result.last_insert_id == 3
        assert result.last_row_id == 3
        assert users.select("users").row_count == 3

    def test_insert_many_binds_by_column_name(self, users):
        # Later rows may list their keys in a different order than the
        # first row; each value must still land in its own column.
        users.insert_many(
            "users",
            [
                {"name": "ann", "email": "ann@example.com", "age": 30},
                {"age": 41, "email": "bob@example.com", "name": "bob"},
            ],
        )
        rows = users.select("users", order_by="id").rows
        assert [(r["name"], r["email"], r["age"]) for r in rows] == [
            ("ann", "ann@example.com", 30),
            ("bob", "bob@example.com", 41),
        ]

    def test_insert_many_rejects_rows_with_other_columns(self, users):
        # Same column count, different names: without a check the value of
        # "age" would be bound to "email".
        with pytest.raises(ValueError, match="row 1"):
            users.insert_many(
                "users",
                [
                    {"name": "ann", "email": "ann@example.com"},
                    {"name": "bob", "age": 41},
                ],
            )
        assert users.select("users").row_count == 0

    def test_insert_many_empty_rows(self, users):
        result = users.insert_many("users", [])
        assert result.affected_rows == 0
        assert result.last_insert_id == 0
        assert result.rows == []


class TestJsonValues:
    """A dict or list value is stored as JSON text (eDB#318)."""

    @pytest.fixture
    def items(self, store):
        store.create_table(
            TableSchema(
                name="items",
                columns=[
                    ColumnDefinition("id", ColumnType.INTEGER, primary_key=True),
                    ColumnDefinition("meta", ColumnType.JSON),
                ],
            )
        )
        return store

    def meta(self, store, row_id):
        rows = store.select("items", where={"id": row_id}).rows
        return rows[0]["meta"]

    def test_insert_stores_a_dict_or_list_as_json_text(self, items):
        items.insert("items", {"id": 1, "meta": {"a": 1, "b": [1, 2]}})
        items.insert("items", {"id": 2, "meta": [1, "two", None]})
        assert self.meta(items, 1) == '{"a": 1, "b": [1, 2]}'
        assert self.meta(items, 2) == '[1, "two", null]'

    def test_a_string_is_still_stored_as_it_is(self, items):
        items.insert("items", {"id": 1, "meta": '{"a": 1}'})
        assert self.meta(items, 1) == '{"a": 1}'

    def test_insert_many_and_update_store_json_text_too(self, items):
        items.insert_many("items", [{"id": 1, "meta": {"a": 1}}, {"id": 2, "meta": [2]}])
        assert [self.meta(items, 1), self.meta(items, 2)] == ['{"a": 1}', "[2]"]
        items.update("items", {"meta": {"a": 2}}, {"id": 1})
        assert self.meta(items, 1) == '{"a": 2}'

    def test_a_non_finite_number_inside_is_refused(self, items):
        with pytest.raises(ValueError, match="NaN and Infinity are not valid JSON numbers"):
            items.insert("items", {"id": 1, "meta": {"x": float("nan")}})
        assert items.select("items").rows == []

    @pytest.mark.parametrize("meta", [{"tags": {"a", "b"}}, [b"raw"]])
    def test_a_nested_value_json_cannot_hold_is_a_value_error(self, items, meta):
        # json.dumps raises TypeError for a set or bytes; the store raises the
        # same ValueError as for every other value it refuses.
        with pytest.raises(ValueError, match="value is not JSON"):
            items.insert("items", {"id": 1, "meta": meta})
        assert items.select("items").rows == []

    def test_a_bad_row_in_insert_many_writes_nothing(self, items):
        # Every row is converted before executemany() runs, so a bad value in
        # a later row stops the batch before the first one is written.
        with pytest.raises(ValueError):
            items.insert_many(
                "items", [{"id": 1, "meta": {"ok": 1}}, {"id": 2, "meta": [float("inf")]}]
            )
        assert items.select("items").rows == []

    def test_a_value_nested_too_deep_is_refused(self, items):
        # The same limit the API and the query layer apply (MAX_JSON_DEPTH).
        deep: list = []
        for _ in range(MAX_JSON_DEPTH + 1):
            deep = [deep]
        with pytest.raises(ValueError, match="nested more than"):
            items.insert("items", {"id": 1, "meta": deep})
        assert items.select("items").rows == []

    def test_a_tuple_is_stored_as_a_json_array(self, items):
        items.insert("items", {"id": 1, "meta": (1, "two", (3,))})
        assert self.meta(items, 1) == '[1, "two", [3]]'

    @pytest.mark.parametrize("meta", [{1: "a"}, {"a": [{None: 1}]}, ({2.5: 1},)])
    def test_a_dict_key_that_is_not_a_string_is_refused(self, items, meta):
        # json.dumps would turn 1 into "1", so {1: .., "1": ..} would collide.
        with pytest.raises(ValueError, match="keys must be strings"):
            items.insert("items", {"id": 1, "meta": meta})
        assert items.select("items").rows == []


class TestSelect:
    def test_select_all(self, users):
        seed_users(users, 3)
        result = users.select("users")
        assert result.row_count == 3
        assert result.affected_rows == 3
        assert result.columns == ["id", "name", "email", "age"]
        assert result.rows[0]["name"] == "user0"

    def test_select_explicit_columns(self, users):
        seed_users(users, 2)
        result = users.select("users", columns=["name"])
        assert result.columns == ["name"]
        assert result.rows == [{"name": "user0"}, {"name": "user1"}]

    def test_select_where_single_key(self, users):
        seed_users(users, 3)
        result = users.select("users", where={"name": "user1"})
        assert result.row_count == 1
        assert result.rows[0]["email"] == "user1@example.com"

    def test_select_where_multiple_keys_are_anded(self, users):
        seed_users(users, 3)
        hit = users.select("users", where={"name": "user1", "age": 21})
        miss = users.select("users", where={"name": "user1", "age": 99})
        assert hit.row_count == 1
        assert miss.row_count == 0
        assert miss.columns == hit.columns

    def test_select_order_by(self, users):
        seed_users(users, 3)
        result = users.select("users", order_by="age DESC")
        assert [r["age"] for r in result.rows] == [22, 21, 20]

    def test_select_limit(self, users):
        seed_users(users, 3)
        assert users.select("users", limit=2).row_count == 2

    def test_select_offset_without_limit(self, users):
        # Regression test for #102: a bare OFFSET (no LIMIT) used
        # to build invalid SQL and raise OperationalError.
        seed_users(users, 3)
        result = users.select("users", order_by="id", offset=2)
        assert result.row_count == 1
        assert result.rows[0]["name"] == "user2"

    def test_select_limit_and_offset(self, users):
        seed_users(users, 3)
        result = users.select("users", order_by="id", limit=1, offset=1)
        assert result.row_count == 1
        assert result.rows[0]["name"] == "user1"

    @pytest.mark.parametrize("arg", ["limit", "offset"])
    def test_limit_and_offset_are_never_interpolated(self, users, arg):
        # A non-integer must never reach the SQL text; it is now refused before
        # the query is built (eDB#217).
        seed_users(users, 3)
        with pytest.raises(TypeError, match=f"{arg} must be an int"):
            users.select("users", **{arg: "(SELECT 1)"})

    def test_limit_and_offset_are_bound_as_parameters(self, users, monkeypatch):
        # What the old test showed before the type check existed: an accepted
        # limit and offset reach SQLite as "?" parameters, never as SQL text.
        seed_users(users, 3)
        sent = []
        real = users._e.execute

        def spy(sql, params=()):
            sent.append((sql, params))
            return real(sql, params)

        monkeypatch.setattr(users._e, "execute", spy)
        result = users.select("users", order_by="id", limit=2, offset=1)
        assert [r["name"] for r in result.rows] == ["user1", "user2"]
        sql, params = sent[-1]
        assert sql.endswith(" LIMIT ? OFFSET ?")
        assert params[-2:] == (2, 1)

    # eDB#217: the store checks limit and offset itself, not only the routes.
    @pytest.mark.parametrize(
        "kwargs",
        [{"limit": -1}, {"limit": 0}, {"limit": 2**63}, {"offset": -1}, {"offset": 2**63}],
    )
    def test_select_rejects_a_limit_or_offset_out_of_range(self, users, kwargs):
        seed_users(users, 3)
        with pytest.raises(ValueError, match="must be between"):
            users.select("users", **kwargs)

    @pytest.mark.parametrize(
        "kwargs", [{"limit": "-1"}, {"limit": -1.0}, {"offset": "-2"}, {"limit": True}]
    )
    def test_select_rejects_a_limit_or_offset_that_is_not_an_int(self, users, kwargs):
        # SQLite would convert "-1" and -1.0 to -1, "no limit", and return every row.
        seed_users(users, 3)
        with pytest.raises(TypeError, match="must be an int"):
            users.select("users", **kwargs)

    def test_select_accepts_the_smallest_and_largest_values(self, users):
        seed_users(users, 3)
        assert users.select("users", limit=1, offset=0).row_count == 1
        assert users.select("users", limit=2**63 - 1).row_count == 3
        assert users.select("users", offset=2**63 - 1).row_count == 0


class TestUpdateDelete:
    def test_update_matching_row(self, users):
        seed_users(users, 2)
        result = users.update("users", {"age": 50}, {"name": "user0"})
        assert result.affected_rows == 1
        assert users.select("users", where={"name": "user0"}).rows[0]["age"] == 50

    def test_update_no_match(self, users):
        seed_users(users, 1)
        result = users.update("users", {"age": 50}, {"name": "ghost"})
        assert result.affected_rows == 0

    def test_delete_matching_row(self, users):
        seed_users(users, 2)
        result = users.delete("users", {"name": "user0"})
        assert result.affected_rows == 1
        assert users.select("users").row_count == 1

    def test_delete_no_match(self, users):
        seed_users(users, 1)
        result = users.delete("users", {"name": "ghost"})
        assert result.affected_rows == 0


class TestWhereNone:
    """A None value in a where dict means SQL NULL. "col = NULL" is never
    true in SQL, so it has to be written as "col IS NULL"."""

    @pytest.fixture
    def with_null_age(self, users):
        seed_users(users, 2)
        users.insert("users", {"name": "nobody", "email": "nobody@example.com"})
        return users

    def test_select_where_none_matches_null(self, with_null_age):
        result = with_null_age.select("users", where={"age": None})
        assert [r["name"] for r in result.rows] == ["nobody"]

    def test_select_where_none_anded_with_value(self, with_null_age):
        hit = with_null_age.select("users", where={"age": None, "name": "nobody"})
        miss = with_null_age.select("users", where={"age": None, "name": "user0"})
        assert hit.row_count == 1
        assert miss.row_count == 0

    def test_update_where_none(self, with_null_age):
        result = with_null_age.update("users", {"age": 0}, {"age": None})
        assert result.affected_rows == 1
        assert with_null_age.select("users", where={"name": "nobody"}).rows[0]["age"] == 0

    def test_delete_where_none(self, with_null_age):
        result = with_null_age.delete("users", {"age": None})
        assert result.affected_rows == 1
        assert [r["name"] for r in with_null_age.select("users", order_by="id").rows] == [
            "user0",
            "user1",
        ]


class TestExecuteRaw:
    def test_select_with_params(self, users):
        seed_users(users, 3)
        result = users.execute_raw("SELECT name FROM users WHERE age > ?", (20,))
        assert result.row_count == 2
        assert result.columns == ["name"]
        assert {r["name"] for r in result.rows} == {"user1", "user2"}

    def test_insert_via_raw_sql(self, users):
        result = users.execute_raw(
            "INSERT INTO users (name, email) VALUES (?, ?)", ("raw", "raw@example.com")
        )
        assert result.rows == []
        assert result.columns == []
        assert users.select("users").row_count == 1

    def test_select_no_params_default(self, users):
        seed_users(users, 1)
        result = users.execute_raw("SELECT COUNT(*) AS n FROM users")
        assert result.rows == [{"n": 1}]
        assert result.columns == ["n"]


BAD_NAME = "id OR 1=1"


class TestIdentifierAllowlist:
    """Table/column names and order_by are pasted into the SQL text, so the
    store must reject anything outside the identifier allowlist
    (SECURITY-STANDARDS.md, Injection) before it reaches SQLite."""

    @pytest.mark.parametrize(
        "call",
        [
            lambda s: s.create_table(
                TableSchema(name=BAD_NAME, columns=[ColumnDefinition("id", ColumnType.INTEGER)])
            ),
            lambda s: s.create_table(
                TableSchema(name="t", columns=[ColumnDefinition(BAD_NAME, ColumnType.INTEGER)])
            ),
            lambda s: s.drop_table(BAD_NAME),
            lambda s: s.insert(BAD_NAME, {"name": "x"}),
            lambda s: s.insert("users", {BAD_NAME: "x"}),
            lambda s: s.insert_many("users", [{BAD_NAME: "x"}]),
            lambda s: s.select(BAD_NAME),
            lambda s: s.select("users", columns=[BAD_NAME]),
            lambda s: s.select("users", where={BAD_NAME: 1}),
            lambda s: s.select("users", order_by="age DESC, (SELECT 1)"),
            lambda s: s.update("users", {BAD_NAME: 1}, {"id": 1}),
            lambda s: s.update("users", {"age": 1}, {BAD_NAME: 1}),
        ],
        ids=[
            "create_table_name",
            "create_table_column",
            "drop_table",
            "insert_table",
            "insert_column",
            "insert_many_column",
            "select_table",
            "select_column",
            "select_where_key",
            "select_order_by",
            "update_set_key",
            "update_where_key",
        ],
    )
    def test_bad_identifier_rejected(self, users, call):
        with pytest.raises(ValueError, match="Invalid SQL"):
            call(users)

    def test_where_key_cannot_widen_delete(self, users):
        seed_users(users, 3)
        with pytest.raises(ValueError, match="Invalid SQL"):
            users.delete("users", {BAD_NAME: 0})
        assert users.select("users").row_count == 3


class TestInsertManyIsOneTransaction:
    """insert_many() writes every row or none (eDB#324)."""

    @pytest.fixture
    def ids(self, store):
        store.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        store.insert("t", {"id": 3})
        return store

    def stored(self, store):
        return [r["id"] for r in store.select("t", order_by="id").rows]

    def test_a_failing_row_rolls_back_the_rows_before_it(self, ids):
        with pytest.raises(sqlite3.IntegrityError):
            ids.insert_many("t", [{"id": 1}, {"id": 2}, {"id": 3}])
        assert self.stored(ids) == [3]
        assert not ids._e.conn.in_transaction

    def test_a_batch_that_succeeds_is_all_written(self, ids):
        result = ids.insert_many("t", [{"id": 1}, {"id": 2}])
        assert self.stored(ids) == [1, 2, 3]
        assert (result.affected_rows, result.last_insert_id) == (2, 2)

    def test_an_interrupted_batch_writes_nothing_and_leaves_no_transaction(self, ids, monkeypatch):
        real_executemany = StorageEngine.executemany

        def executemany(self, sql, params_seq):
            real_executemany(self, sql, params_seq[:1])
            raise KeyboardInterrupt

        with monkeypatch.context() as m:
            m.setattr(StorageEngine, "executemany", executemany)
            with pytest.raises(KeyboardInterrupt):
                ids.insert_many("t", [{"id": 1}, {"id": 2}])
        assert self.stored(ids) == [3]
        assert not ids._e.conn.in_transaction

    def test_a_failed_batch_is_undone_inside_the_callers_transaction(self):
        # The caller catches the error and commits: the batch's earlier rows
        # must not be committed with the rest of the transaction.
        from edb.core.database import Database

        db = Database(":memory:")
        db.sql.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        db.sql.insert("t", {"id": 3})
        with db.transaction():
            db.sql.insert("t", {"id": 10})
            with pytest.raises(sqlite3.IntegrityError):
                db.sql.insert_many("t", [{"id": 1}, {"id": 2}, {"id": 3}])
            db.sql.insert("t", {"id": 11})
        assert [r["id"] for r in db.sql.select("t", order_by="id").rows] == [3, 10, 11]
        db.close()

    def test_an_interrupted_batch_is_undone_inside_the_callers_transaction(self, monkeypatch):
        from edb.core.database import Database

        db = Database(":memory:")
        db.sql.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        db.sql.insert("t", {"id": 3})
        real_executemany = StorageEngine.executemany

        def executemany(self, sql, params_seq):
            real_executemany(self, sql, params_seq[:1])
            raise KeyboardInterrupt

        with db.transaction():
            db.sql.insert("t", {"id": 10})
            with monkeypatch.context() as m:
                m.setattr(StorageEngine, "executemany", executemany)
                with pytest.raises(KeyboardInterrupt):
                    db.sql.insert_many("t", [{"id": 1}, {"id": 2}])
            db.sql.insert("t", {"id": 11})
        assert [r["id"] for r in db.sql.select("t", order_by="id").rows] == [3, 10, 11]
        assert not db.engine.conn.in_transaction
        db.close()

    @pytest.mark.parametrize(
        "failure",
        [sqlite3.OperationalError("simulated: cannot roll back"), RuntimeError("simulated: bug")],
    )
    def test_a_batch_whose_own_undo_fails_is_not_committed(self, tmp_path, monkeypatch, failure):
        # The batch fails on a real UNIQUE violation after writing id 1, and the
        # ROLLBACK TO SAVEPOINT that would undo it fails too. The savepoint used
        # to be released anyway, which kept id 1, and the caller, which catches
        # the error and commits, stored part of a failed batch (eDB#393).
        from edb.core.database import Database

        db = Database(str(tmp_path / "t.db"))
        db.sql.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        db.sql.insert("t", {"id": 3})
        real_execute = StorageEngine.execute
        statements = []

        def execute(self, sql, params=()):
            statements.append(sql.split(" insert_many_")[0])
            if sql.startswith("ROLLBACK TO SAVEPOINT insert_many_"):
                raise failure
            return real_execute(self, sql, params)

        # The block then ends normally, and transaction() says its transaction
        # was rolled back inside it.
        with (
            pytest.raises(sqlite3.OperationalError, match="rolled back inside the block"),
            db.transaction(),
        ):
            db.sql.insert("t", {"id": 10})
            monkeypatch.setattr(StorageEngine, "execute", execute)
            # The caller gets the error that failed the batch, not the cleanup's.
            with pytest.raises(sqlite3.IntegrityError):
                db.sql.insert_many("t", [{"id": 1}, {"id": 3}])
            monkeypatch.undo()

        assert "ROLLBACK TO SAVEPOINT" in statements, "the savepoint undo was never attempted"
        # Nothing of the batch was stored. The caller's whole transaction was
        # rolled back, its own id 10 included, rather than commit a failed batch.
        assert [r["id"] for r in db.sql.select("t", order_by="id").rows] == [3]
        # The savepoint is not released after its undo failed: that kept the rows.
        assert statements[-1] == "ROLLBACK TO SAVEPOINT"
        assert not db.engine.conn.in_transaction
        db.close()

    def test_a_batch_whose_release_fails_is_not_committed(self, tmp_path, monkeypatch):
        # Every row is written, then RELEASE SAVEPOINT fails, so insert_many()
        # raises. The release used to be outside the try, so nothing undid the
        # batch, and the caller, told it failed, committed it (eDB#393).
        from edb.core.database import Database

        db = Database(str(tmp_path / "t.db"))
        db.sql.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        real_execute = StorageEngine.execute
        seen = {"release": 0}

        def execute(self, sql, params=()):
            if sql.startswith("RELEASE SAVEPOINT insert_many_"):
                seen["release"] += 1
                if seen["release"] == 1:
                    raise sqlite3.OperationalError("disk I/O error")
            return real_execute(self, sql, params)

        with db.transaction():
            db.sql.insert("t", {"id": 1})
            monkeypatch.setattr(StorageEngine, "execute", execute)
            with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
                db.sql.insert_many("t", [{"id": 2}, {"id": 3}])
            monkeypatch.undo()
            db.sql.insert("t", {"id": 4})

        assert seen["release"] >= 1, "the failing RELEASE was never reached"
        # The batch was undone; the caller's own writes on either side were kept.
        assert [r["id"] for r in db.sql.select("t", order_by="id").rows] == [1, 4]
        assert not db.engine.conn.in_transaction
        db.close()

    def test_an_empty_batch_does_not_wait_for_the_write_lock(self, tmp_path):
        path = str(tmp_path / "t.db")
        store = RelationalStore(StorageEngine(path))
        store.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        other = sqlite3.connect(path, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")  # another writer holds the lock
        try:
            assert store.insert_many("t", []).affected_rows == 0
        finally:
            other.execute("ROLLBACK")
            other.close()

    @pytest.mark.parametrize(
        "table, rows, message",
        [
            ("t", [{"id": 1}, {"nope": 2}], "row 1 has columns"),
            ("t; DROP TABLE t", [{"id": 1}], "Invalid SQL identifier"),
        ],
    )
    def test_a_bad_batch_is_refused_without_waiting_for_the_write_lock(
        self, tmp_path, table, rows, message
    ):
        path = str(tmp_path / "t.db")
        store = RelationalStore(StorageEngine(path))
        store.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        other = sqlite3.connect(path, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")  # another writer holds the lock
        try:
            # Its own error, not "database is locked" after the busy timeout.
            with pytest.raises(ValueError, match=message):
                store.insert_many(table, rows)
        finally:
            other.execute("ROLLBACK")
            other.close()

    def test_inside_a_transaction_it_joins_the_callers(self):
        from edb.core.database import Database

        db = Database(":memory:")
        db.sql.create_table(
            TableSchema("t", [ColumnDefinition("id", ColumnType.INTEGER, primary_key=True)])
        )
        with pytest.raises(RuntimeError), db.transaction():
            db.sql.insert_many("t", [{"id": 1}, {"id": 2}])
            raise RuntimeError("abort")
        assert db.sql.select("t").rows == []
        with db.transaction():
            db.sql.insert_many("t", [{"id": 1}, {"id": 2}])
        assert [r["id"] for r in db.sql.select("t", order_by="id").rows] == [1, 2]
        db.close()
