"""
tests/unit/test_unit_query.py — eDB query parser and planner unit tests
SPDX-License-Identifier: MIT  Copyright (c) 2026 EmbeddedOS Foundation

Exercises src/edb/query/parser.py and src/edb/query/planner.py (the query
layer, eDB#88): every type alias and action the parser accepts or refuses,
and every planner route against a real in-memory Database, including the
validation errors each action returns instead of raising.
"""
import json
import unittest
from typing import Any

from edb.core.database import Database
from edb.core.json_limits import MAX_JSON_DEPTH
from edb.query.models import (
    DocumentQuery,
    KVQuery,
    QueryType,
    SQLQuery,
    UnifiedQuery,
)
from edb.query.parser import QueryParseError, QueryParser
from edb.query.planner import QueryPlanner


class TestParserTypes(unittest.TestCase):
    def setUp(self):
        self.p = QueryParser()

    def test_type_aliases_resolve(self):
        cases = {
            "sql": QueryType.SQL,
            "relational": QueryType.SQL,
            "SQL": QueryType.SQL,
            "document": QueryType.DOCUMENT,
            "doc": QueryType.DOCUMENT,
            "nosql": QueryType.DOCUMENT,
            "kv": QueryType.KV,
            "key_value": QueryType.KV,
            "keyvalue": QueryType.KV,
        }
        for raw, expected in cases.items():
            body = {"type": raw, "action": "count"}
            if expected == QueryType.SQL:
                body = {"type": raw, "action": "select", "table": "t"}
            elif expected == QueryType.DOCUMENT:
                body["collection"] = "c"
            self.assertEqual(self.p.parse(body).type, expected, raw)

    def test_unknown_type_is_refused(self):
        with self.assertRaises(QueryParseError) as ctx:
            self.p.parse({"type": "graph", "action": "find"})
        self.assertIn("Invalid query type 'graph'", str(ctx.exception))

    def test_missing_type_is_refused(self):
        with self.assertRaises(QueryParseError):
            self.p.parse({"action": "select"})

    def test_malformed_fields_raise_query_parse_error(self):
        bodies: list[dict[str, Any]] = [
            {"type": 1, "action": "get"},
            {"type": "kv", "action": None},
            {"type": "sql", "action": "select", "table": "t", "limit": "ten"},
            {"type": "doc", "action": "find", "collection": "c", "filter": "x"},
        ]
        for body in bodies:
            with self.subTest(body=body), self.assertRaises(QueryParseError):
                self.p.parse(body)


class TestParserSQL(unittest.TestCase):
    def setUp(self):
        self.p = QueryParser()

    def test_select_carries_every_field(self):
        q = self.p.parse({
            "type": "sql", "action": "SELECT", "table": "users",
            "columns": ["id"], "where": {"id": 1}, "order_by": "id",
            "limit": 5, "offset": 2,
        })
        self.assertEqual(q.sql.action, "select")
        self.assertEqual(q.sql.table, "users")
        self.assertEqual(q.sql.columns, ["id"])
        self.assertEqual(q.sql.where, {"id": 1})
        self.assertEqual((q.sql.order_by, q.sql.limit, q.sql.offset), ("id", 5, 2))

    def test_raw_needs_no_table(self):
        q = self.p.parse({"type": "sql", "action": "raw", "raw_sql": "SELECT 1", "params": [1]})
        self.assertEqual(q.sql.raw_sql, "SELECT 1")
        self.assertEqual(q.sql.params, [1])
        self.assertEqual(q.sql.table, "")

    def test_non_raw_without_table_is_refused(self):
        with self.assertRaises(QueryParseError) as ctx:
            self.p.parse({"type": "sql", "action": "select"})
        self.assertIn("'table'", str(ctx.exception))

    def test_unknown_sql_action_is_refused(self):
        with self.assertRaises(QueryParseError):
            self.p.parse({"type": "sql", "action": "truncate", "table": "t"})


class TestParserDocumentAndKV(unittest.TestCase):
    def setUp(self):
        self.p = QueryParser()

    def test_document_fields_and_merge_default(self):
        q = self.p.parse({
            "type": "doc", "action": "update", "collection": "c",
            "doc_id": "d1", "data": {"a": 1}, "filter": {"a": 1},
        })
        self.assertEqual(q.document.doc_id, "d1")
        self.assertTrue(q.document.merge)
        q2 = self.p.parse({"type": "doc", "action": "update", "collection": "c", "merge": False})
        self.assertFalse(q2.document.merge)

    def test_list_collections_needs_no_collection(self):
        q = self.p.parse({"type": "document", "action": "list_collections"})
        self.assertEqual(q.document.action, "list_collections")

    def test_document_without_collection_is_refused(self):
        with self.assertRaises(QueryParseError) as ctx:
            self.p.parse({"type": "document", "action": "find"})
        self.assertIn("'collection'", str(ctx.exception))

    def test_unknown_document_action_is_refused(self):
        with self.assertRaises(QueryParseError):
            self.p.parse({"type": "document", "action": "upsert", "collection": "c"})

    def test_kv_fields(self):
        q = self.p.parse({"type": "kv", "action": "set", "key": "k", "value": [1], "ttl": 9})
        self.assertEqual((q.kv.key, q.kv.value, q.kv.ttl), ("k", [1], 9))
        q2 = self.p.parse({"type": "kv", "action": "list", "prefix": "a:"})
        self.assertEqual(q2.kv.prefix, "a:")

    def test_kv_ttl_accepts_fractional_seconds(self):
        q = self.p.parse({"type": "kv", "action": "set", "key": "k", "value": 1, "ttl": 1.5})
        self.assertEqual(q.kv.ttl, 1.5)

    def test_kv_ttl_rejects_non_finite_and_non_positive(self):
        for ttl in (float("nan"), float("inf"), float("-inf"), -1.5, -1, 0):
            body = {"type": "kv", "action": "set", "key": "k", "value": 1, "ttl": ttl}
            with self.subTest(ttl=ttl):
                with self.assertRaises(QueryParseError) as ctx:
                    self.p.parse(body)
                self.assertIn("ttl", str(ctx.exception))

    def test_kv_ttl_refuses_a_bool_or_a_string(self):
        # eDB#305: these were converted, so true stored a 1-second TTL and "5" a
        # 5-second one, where PUT /kv/{key} refuses them.
        for ttl in (True, False, "5", "1.5"):
            body = {"type": "kv", "action": "set", "key": "k", "value": 1, "ttl": ttl}
            with self.subTest(ttl=ttl), self.assertRaises(QueryParseError) as ctx:
                self.p.parse(body)
            self.assertIn("ttl", str(ctx.exception))

    def test_unknown_kv_action_is_refused(self):
        with self.assertRaises(QueryParseError):
            self.p.parse({"type": "kv", "action": "incr", "key": "k"})

    def test_kv_list_pages_by_default_and_takes_limit_and_offset(self):
        q = self.p.parse({"type": "kv", "action": "list"})
        self.assertEqual((q.kv.limit, q.kv.offset), (100, 0))
        q_null = self.p.parse({"type": "kv", "action": "list", "limit": None, "offset": None})
        self.assertEqual((q_null.kv.limit, q_null.kv.offset), (100, 0))
        q2 = self.p.parse({"type": "kv", "action": "list", "limit": 1000, "offset": 2**63 - 1})
        self.assertEqual((q2.kv.limit, q2.kv.offset), (1000, 2**63 - 1))

    def test_kv_limit_and_offset_out_of_range_or_not_int_are_refused(self):
        # The same range as GET /kv/keys (eDB#280), and an int only: a bool, a
        # float or a string is refused rather than converted, as
        # KeyValueStore.list_keys() would refuse it.
        for field, value in (
            ("limit", 0),
            ("limit", -1),
            ("limit", 1001),
            ("offset", -1),
            ("offset", 2**63),
            ("limit", True),
            ("limit", 1.0),
            ("limit", "50"),
            ("offset", False),
            ("offset", 2.0),
        ):
            with self.subTest(**{field: value}):
                with self.assertRaises(QueryParseError) as ctx:
                    self.p.parse({"type": "kv", "action": "list", field: value})
                self.assertIn(field, str(ctx.exception))


class TestParserRejectsUnstorableValues(unittest.TestCase):
    # eDB#241: the values a query writes get the same checks as the API bodies.
    # Without them a NaN, or a value nested past MAX_JSON_DEPTH, was stored
    # and then failed every response that tried to return it.
    def setUp(self):
        self.p = QueryParser()

    def writes(self, value):
        """One write per store, each storing `value` inside an object {"x": value}."""
        return {
            "kv value": {"type": "kv", "action": "set", "key": "k", "value": {"x": value}},
            "document data": {
                "type": "document", "action": "insert", "collection": "c",
                "data": {"x": value},
            },
            "sql data": {"type": "sql", "action": "insert", "table": "t", "data": {"x": value}},
        }

    def test_non_finite_numbers_are_refused(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            for name, body in self.writes([{"a": bad}]).items():
                with self.subTest(bad=bad, write=name):
                    with self.assertRaises(QueryParseError) as ctx:
                        self.p.parse(body)
                    self.assertIn("not valid JSON numbers", str(ctx.exception))

    def test_a_dict_key_that_is_not_a_string_is_refused(self):
        # json.dumps would store it as a string key (eDB#318).
        for name, body in self.writes({1: "a"}).items():
            with self.subTest(write=name):
                with self.assertRaises(QueryParseError) as ctx:
                    self.p.parse(body)
                self.assertIn("keys must be strings", str(ctx.exception))

    def test_values_nested_past_the_limit_are_refused(self):
        # MAX_JSON_DEPTH lists inside the {"x": ...} object nest one level too deep.
        too_deep = json.loads("[" * MAX_JSON_DEPTH + "1" + "]" * MAX_JSON_DEPTH)
        for name, body in self.writes(too_deep).items():
            with self.subTest(write=name):
                with self.assertRaises(QueryParseError) as ctx:
                    self.p.parse(body)
                self.assertIn("nested more than", str(ctx.exception))

    def test_values_at_the_limit_are_accepted(self):
        deepest = json.loads("[" * (MAX_JSON_DEPTH - 1) + "1.5" + "]" * (MAX_JSON_DEPTH - 1))
        for name, body in self.writes(deepest).items():
            with self.subTest(write=name):
                self.p.parse(body)

    def test_tuples_are_refused_like_lists(self):
        # A Python caller can pass a tuple; json.dumps() would store it as an array.
        for name, body in self.writes((1.0, float("nan"))).items():
            with self.subTest(write=name), self.assertRaises(QueryParseError):
                self.p.parse(body)

    def test_kv_value_nested_past_the_limit_on_its_own_is_refused(self):
        # A KV value is checked from its own root, like PUT /kv/{key}'s body.
        ok = json.loads("[" * MAX_JSON_DEPTH + "1" + "]" * MAX_JSON_DEPTH)
        q = self.p.parse({"type": "kv", "action": "set", "key": "k", "value": ok})
        self.assertEqual(q.kv.value, ok)
        with self.assertRaises(QueryParseError):
            self.p.parse({"type": "kv", "action": "set", "key": "k", "value": [ok]})


class _PlannerCase(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.planner = QueryPlanner(self.db)
        self.parse = QueryParser().parse

    def tearDown(self):
        self.db.close()

    def run_q(self, body):
        return self.planner.execute(self.parse(body))


class TestPlannerSQL(_PlannerCase):
    def _make_table(self):
        r = self.run_q({
            "type": "sql", "action": "create_table", "table": "users",
            "data": {"columns": [
                {"name": "id", "col_type": "INTEGER", "primary_key": True},
                {"name": "name", "col_type": "TEXT"},
            ]},
        })
        self.assertTrue(r.success, r.error)
        self.assertEqual(r.data, {"table_created": "users"})

    def test_create_insert_select_update_delete_drop(self):
        self._make_table()
        ins = self.run_q({"type": "sql", "action": "insert", "table": "users",
                          "data": {"id": 7, "name": "Ada"}})
        self.assertTrue(ins.success, ins.error)
        self.assertEqual(ins.data, {"last_row_id": 7})
        self.assertEqual(ins.row_count, 1)

        sel = self.run_q({"type": "sql", "action": "select", "table": "users"})
        self.assertTrue(sel.success, sel.error)
        self.assertEqual(sel.data, [{"id": 7, "name": "Ada"}])
        self.assertEqual(sel.row_count, 1)
        self.assertEqual(sel.metadata["columns"], ["id", "name"])

        upd = self.run_q({"type": "sql", "action": "update", "table": "users",
                          "data": {"name": "Grace"}, "where": {"id": 7}})
        self.assertEqual((upd.success, upd.row_count), (True, 1))

        raw = self.run_q({"type": "sql", "action": "raw",
                          "raw_sql": "SELECT name FROM users WHERE id = ?", "params": [7]})
        self.assertTrue(raw.success, raw.error)
        self.assertEqual(raw.data, [{"name": "Grace"}])
        self.assertEqual(raw.metadata["columns"], ["name"])

        dele = self.run_q({"type": "sql", "action": "delete", "table": "users", "where": {"id": 7}})
        self.assertEqual((dele.success, dele.row_count), (True, 1))
        empty = self.run_q({"type": "sql", "action": "select", "table": "users"})
        self.assertEqual((empty.data, empty.row_count), ([], 0))

        drop = self.run_q({"type": "sql", "action": "drop_table", "table": "users"})
        self.assertEqual(drop.data, {"table_dropped": "users"})

    def test_raw_select_reports_columns_even_with_no_rows(self):
        self._make_table()
        r = self.run_q({"type": "sql", "action": "raw",
                        "raw_sql": "SELECT id, name FROM users WHERE id = -1"})
        self.assertTrue(r.success, r.error)
        self.assertEqual(r.data, [])
        self.assertEqual(r.metadata["columns"], ["id", "name"])

    def test_raw_without_rows_returns_none_data(self):
        self._make_table()
        r = self.run_q({"type": "sql", "action": "raw",
                        "raw_sql": "UPDATE users SET name = 'x' WHERE id = -1"})
        self.assertTrue(r.success, r.error)
        self.assertIsNone(r.data)

    def test_raw_without_rows_counts_zero_not_minus_one(self):
        self._make_table()
        for sql in ("SELECT id FROM users WHERE id = -1", "CREATE TABLE t (x)"):
            r = self.run_q({"type": "sql", "action": "raw", "raw_sql": sql})
            self.assertTrue(r.success, r.error)
            self.assertEqual(r.row_count, 0, sql)

    def test_validation_errors_are_results_not_exceptions(self):
        cases: list[tuple[dict[str, Any], str]] = [
            ({"action": "insert", "table": "t"}, "Insert requires 'data'"),
            ({"action": "update", "table": "t", "data": {"a": 1}}, "Update requires 'data' and 'where'"),
            ({"action": "delete", "table": "t"}, "Delete requires 'where'"),
            ({"action": "raw"}, "Raw query requires 'raw_sql'"),
            ({"action": "create_table", "table": "t", "data": {}}, "create_table requires"),
        ]
        for body, msg in cases:
            r = self.run_q({"type": "sql", **body})
            self.assertFalse(r.success, body)
            self.assertIn(msg, r.error)
            self.assertEqual(r.query_type, QueryType.SQL)

    def test_store_error_is_reported_not_raised(self):
        r = self.run_q({"type": "sql", "action": "select", "table": "no_such_table"})
        self.assertFalse(r.success)
        self.assertIn("no_such_table", r.error)

    def test_unknown_sql_action_reaching_planner(self):
        q = UnifiedQuery(type=QueryType.SQL, sql=SQLQuery(action="merge", table="t"))
        r = self.planner.execute(q)
        self.assertFalse(r.success)
        self.assertEqual(r.error, "Unknown SQL action: merge")


class TestPlannerDocument(_PlannerCase):
    def test_insert_find_update_count_delete(self):
        ins = self.run_q({"type": "doc", "action": "insert", "collection": "c",
                          "doc_id": "d1", "data": {"a": 1, "b": 2}})
        self.assertTrue(ins.success, ins.error)
        self.assertEqual(ins.row_count, 1)

        found = self.run_q({"type": "doc", "action": "find", "collection": "c", "filter": {"a": 1}})
        self.assertEqual(found.row_count, 1)
        by_id = self.run_q({"type": "doc", "action": "find_by_id", "collection": "c", "doc_id": "d1"})
        self.assertEqual(by_id.row_count, 1)

        merged = self.run_q({"type": "doc", "action": "update", "collection": "c",
                             "doc_id": "d1", "data": {"b": 3}})
        self.assertTrue(merged.success, merged.error)
        self.assertEqual(merged.data["data"], {"a": 1, "b": 3})

        cnt = self.run_q({"type": "doc", "action": "count", "collection": "c"})
        self.assertEqual((cnt.data, cnt.row_count), ({"count": 1}, 1))
        cols = self.run_q({"type": "doc", "action": "list_collections"})
        self.assertIn("c", cols.data)

        gone = self.run_q({"type": "doc", "action": "delete", "collection": "c", "doc_id": "d1"})
        self.assertEqual((gone.data, gone.row_count), ({"deleted": True}, 1))
        again = self.run_q({"type": "doc", "action": "delete", "collection": "c", "doc_id": "d1"})
        self.assertEqual((again.data, again.row_count), ({"deleted": False}, 0))

    def test_missing_documents(self):
        miss = self.run_q({"type": "doc", "action": "find_by_id", "collection": "c", "doc_id": "x"})
        self.assertEqual((miss.success, miss.data, miss.row_count), (True, None, 0))
        upd = self.run_q({"type": "doc", "action": "update", "collection": "c",
                          "doc_id": "x", "data": {"a": 1}})
        self.assertEqual((upd.success, upd.error), (False, "Document not found"))

    def test_validation_errors(self):
        cases: list[tuple[dict[str, Any], str]] = [
            ({"action": "find_by_id", "collection": "c"}, "find_by_id requires 'doc_id'"),
            ({"action": "insert", "collection": "c"}, "Insert requires 'data'"),
            ({"action": "update", "collection": "c", "doc_id": "d"}, "Update requires 'doc_id' and 'data'"),
            ({"action": "delete", "collection": "c"}, "Delete requires 'doc_id'"),
        ]
        for body, msg in cases:
            r = self.run_q({"type": "doc", **body})
            self.assertFalse(r.success, body)
            self.assertEqual(r.error, msg)

    def test_unknown_document_action_reaching_planner(self):
        q = UnifiedQuery(type=QueryType.DOCUMENT,
                         document=DocumentQuery(action="upsert", collection="c"))
        self.assertEqual(self.planner.execute(q).error, "Unknown document action: upsert")


class TestPlannerKV(_PlannerCase):
    def test_set_get_exists_list_count_delete(self):
        s = self.run_q({"type": "kv", "action": "set", "key": "a:1", "value": {"v": 1}})
        self.assertTrue(s.success, s.error)
        self.assertEqual(s.row_count, 1)
        self.run_q({"type": "kv", "action": "set", "key": "b:1", "value": 2})

        g = self.run_q({"type": "kv", "action": "get", "key": "a:1"})
        self.assertEqual((g.data, g.row_count), ({"v": 1}, 1))
        ex = self.run_q({"type": "kv", "action": "exists", "key": "a:1"})
        self.assertEqual(ex.data, {"exists": True})
        lst = self.run_q({"type": "kv", "action": "list", "prefix": "a:"})
        self.assertEqual(lst.data, ["a:1"])
        everything = self.run_q({"type": "kv", "action": "list"})
        self.assertEqual(sorted(everything.data), ["a:1", "b:1"])
        cnt = self.run_q({"type": "kv", "action": "count"})
        self.assertEqual(cnt.data, {"count": 2})

        d = self.run_q({"type": "kv", "action": "delete", "key": "a:1"})
        self.assertEqual((d.data, d.row_count), ({"deleted": True}, 1))
        miss = self.run_q({"type": "kv", "action": "get", "key": "a:1"})
        self.assertEqual((miss.data, miss.row_count), (None, 0))

    def test_key_required(self):
        for action, msg in (("get", "Get requires 'key'"), ("set", "Set requires 'key'"),
                            ("delete", "Delete requires 'key'"), ("exists", "Exists requires 'key'")):
            r = self.run_q({"type": "kv", "action": action})
            self.assertEqual((r.success, r.error), (False, msg))

    def test_list_returns_one_page_in_key_order(self):
        # "list" returned every key in one response (eDB#280); it now returns a
        # page, 100 keys by default, like GET /kv/keys.
        keys = [f"k{i:03d}" for i in range(250)]
        self.db.kv.set_many({k: 1 for k in reversed(keys)})
        first = self.run_q({"type": "kv", "action": "list"})
        self.assertEqual((first.data, first.row_count), (keys[:100], 100))
        self.assertEqual(first.metadata, {"limit": 100, "offset": 0, "truncated": True})
        last = self.run_q({"type": "kv", "action": "list", "offset": 200})
        self.assertEqual(last.data, keys[200:])
        self.assertEqual(last.metadata, {"limit": 100, "offset": 200, "truncated": False})
        # A page that ends exactly at the last key is not reported as truncated.
        exact = self.run_q({"type": "kv", "action": "list", "limit": 50, "offset": 200})
        self.assertEqual((exact.row_count, exact.metadata["truncated"]), (50, False))
        seen = []
        for offset in range(0, 300, 100):
            page = self.run_q({"type": "kv", "action": "list", "limit": 100, "offset": offset})
            seen.extend(page.data)
        self.assertEqual(seen, keys)
        within = self.run_q(
            {"type": "kv", "action": "list", "prefix": "k1", "limit": 3, "offset": 98}
        )
        self.assertEqual(within.data, ["k198", "k199"])

    def test_unknown_kv_action_reaching_planner(self):
        q = UnifiedQuery(type=QueryType.KV, kv=KVQuery(action="incr", key="k"))
        self.assertEqual(self.planner.execute(q).error, "Unknown KV action: incr")

    def test_get_counts_a_stored_null_as_one_row(self):
        self.run_q({"type": "kv", "action": "set", "key": "flag", "value": None})
        g = self.run_q({"type": "kv", "action": "get", "key": "flag"})
        self.assertEqual((g.data, g.row_count), (None, 1))


class TestPlannerDispatch(_PlannerCase):
    def test_type_without_its_payload_is_refused(self):
        for t in (QueryType.SQL, QueryType.DOCUMENT, QueryType.KV):
            r = self.planner.execute(UnifiedQuery(type=t))
            self.assertFalse(r.success)
            self.assertEqual(r.error, "Invalid query: missing type-specific query data")


class TestPlannerPagesSelectAndFind(_PlannerCase):
    """SQL select and document find return one page, as kv list does (eDB#298)."""

    def _rows(self, n):
        self.db.sql.execute_raw("CREATE TABLE items (id INTEGER PRIMARY KEY)")
        self.db.sql.insert_many("items", [{"id": i} for i in range(n)])

    def _docs(self, n):
        for i in range(n):
            self.db.docs.insert("notes", {"i": i, "kind": "a"}, doc_id=f"d{i:03}")

    def test_select_returns_the_first_100_rows_and_says_there_are_more(self):
        self._rows(150)
        r = self.run_q({"type": "sql", "action": "select", "table": "items", "order_by": "id"})
        self.assertTrue(r.success, r.error)
        self.assertEqual([row["id"] for row in r.data], list(range(100)))
        self.assertEqual(r.row_count, 100)
        self.assertEqual(
            r.metadata, {"columns": ["id"], "limit": 100, "offset": 0, "truncated": True}
        )

    def test_select_pages_with_limit_and_offset(self):
        self._rows(150)
        body = {"type": "sql", "action": "select", "table": "items", "order_by": "id"}
        r = self.run_q({**body, "limit": 60, "offset": 120})
        self.assertEqual([row["id"] for row in r.data], list(range(120, 150)))
        self.assertEqual(r.metadata["truncated"], False)

    def test_a_table_of_exactly_one_page_is_not_truncated(self):
        self._rows(100)
        r = self.run_q({"type": "sql", "action": "select", "table": "items"})
        self.assertEqual((r.row_count, r.metadata["truncated"]), (100, False))

    def test_find_returns_the_first_100_documents_and_says_there_are_more(self):
        self._docs(150)
        r = self.run_q(
            {"type": "document", "action": "find", "collection": "notes", "filter": {"kind": "a"}}
        )
        self.assertTrue(r.success, r.error)
        self.assertEqual(r.row_count, 100)
        self.assertEqual(r.metadata, {"limit": 100, "offset": 0, "truncated": True})
        rest = self.run_q(
            {"type": "document", "action": "find", "collection": "notes", "offset": 100}
        )
        self.assertEqual((rest.row_count, rest.metadata["truncated"]), (50, False))

    def test_limit_and_offset_out_of_range_or_not_int_are_refused(self):
        # The same range and rule as kv list (eDB#280).
        queries = (
            {"type": "sql", "action": "select", "table": "items"},
            {"type": "document", "action": "find", "collection": "notes"},
        )
        for query in queries:
            for field, value in (
                ("limit", 0),
                ("limit", 1001),
                ("offset", -1),
                ("offset", 2**63),
                ("limit", True),
                ("limit", 1.0),
                ("limit", "50"),
            ):
                with self.subTest(type=query["type"], **{field: value}):
                    with self.assertRaises(QueryParseError) as ctx:
                        self.parse({**query, field: value})
                    self.assertIn(field, str(ctx.exception))

    def test_null_limit_and_offset_take_the_defaults(self):
        q = self.parse({"type": "sql", "action": "select", "table": "t", "limit": None, "offset": None})
        self.assertEqual((q.sql.limit, q.sql.offset), (100, 0))
        q = self.parse({"type": "document", "action": "find", "collection": "c", "limit": None})
        self.assertEqual((q.document.limit, q.document.offset), (100, 0))


if __name__ == "__main__":
    unittest.main()
