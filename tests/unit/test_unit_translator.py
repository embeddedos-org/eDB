# SPDX-License-Identifier: MIT
"""Unit tests for the ebot NL translators (issue #99 coverage drive).

Covers edb/ebot/translator.py (rule-based NLQueryTranslator) and
edb/ebot/llm_translator.py (LLMTranslator, with the OpenAI client stubbed —
no network, no API key).
"""

import json
import sys

import pytest

from edb.ebot.llm_translator import LLMTranslator
from edb.ebot.translator import NLQueryTranslator


class TestNLQueryTranslator:
    def setup_method(self):
        self.t = NLQueryTranslator()

    def test_empty_query_errors(self):
        r = self.t.translate("   ")
        assert r.error == "Empty query"

    def test_unknown_provider_errors(self):
        r = NLQueryTranslator(provider="gpt-9").translate("show users")
        assert "not available" in r.error

    def test_list_tables(self):
        r = self.t.translate("list tables")
        assert r.error is None
        assert r.translated_query["type"] == "sql"
        assert "sqlite_master" in r.translated_query["raw_sql"]

    def test_show_tables_alias(self):
        r = self.t.translate("show tables")
        assert r.translated_query["type"] == "sql"

    def test_list_collections(self):
        r = self.t.translate("list collections")
        assert r.translated_query == {
            "type": "document",
            "action": "list_collections",
            "collection": "",
        }

    def test_list_keys(self):
        r = self.t.translate("list keys")
        assert r.translated_query == {"type": "kv", "action": "list"}

    def test_show_all_users_select(self):
        r = self.t.translate("show all users")
        assert r.error is None
        assert r.translated_query["type"] == "sql"
        assert r.translated_query["action"] == "select"
        assert r.translated_query["table"] == "users"

    def test_count_collection(self):
        r = self.t.translate("count orders")
        assert r.translated_query["type"] == "document"
        assert r.translated_query["action"] == "count"
        assert r.translated_query["collection"] == "orders"

    def test_insert_into_table(self):
        r = self.t.translate("insert name=ada into users")
        assert r.error is None
        assert r.translated_query["type"] == "sql"
        assert r.translated_query["action"] == "insert"
        assert r.translated_query["table"] == "users"
        assert r.translated_query["data"] == {"name": "ada"}

    def test_delete_where(self):
        r = self.t.translate("delete from users where name='ada'")
        assert r.translated_query["type"] == "sql"
        assert r.translated_query["action"] == "delete"
        assert r.translated_query["where"] == {"name": "ada"}

    def test_find_documents_where(self):
        r = self.t.translate("find users where name=ada")
        assert r.translated_query["type"] == "document"
        assert r.translated_query["action"] == "find"
        assert r.translated_query["filter"] == {"name": "ada"}

    def test_get_key(self):
        r = self.t.translate("get key session-token")
        assert r.translated_query == {"type": "kv", "action": "get", "key": "session-token"}

    def test_find_keeps_case_of_collection_field_and_value(self):
        r = self.t.translate("find Users where Name=Ada")
        assert r.translated_query == {
            "type": "document",
            "action": "find",
            "collection": "Users",
            "filter": {"Name": "Ada"},
        }

    def test_get_key_keeps_case(self):
        r = self.t.translate("GET KEY Session-Token")
        assert r.translated_query == {"type": "kv", "action": "get", "key": "Session-Token"}

    def test_insert_keeps_case_of_values(self):
        r = self.t.translate("insert name=Ada into users")
        assert r.translated_query["data"] == {"name": "Ada"}

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("insert name='Ada Lovelace' into users", {"name": "Ada Lovelace"}),
            ('insert name="Ada Lovelace" into users', {"name": "Ada Lovelace"}),
            ("add name='Ada Lovelace', age=36 into users", {"name": "Ada Lovelace", "age": "36"}),
            ('add note="a, b",tag=x into notes', {"note": "a, b", "tag": "x"}),
            ("insert city = 'New  York' into places", {"city": "New  York"}),
            ("insert name='' into users", {"name": ""}),
            # Unquoted and half-quoted values parse as before.
            ("insert name=ada into users", {"name": "ada"}),
            ("insert name='ada into users", {"name": "ada"}),
            ("insert name=ada' into users", {"name": "ada"}),
            # A quote that does not close a value must not swallow the pairs
            # after it: this read {"name": "Ada, city='"} and lost `city`.
            ("add name='Ada, city='Paris' into users", {"name": "Ada", "city": "Paris"}),
            ('add a="x, b="y" into t', {"a": "x", "b": "y"}),
        ],
    )
    def test_insert_keeps_whole_quoted_value(self, query, expected):
        # A quoted value used to stop at its first space or comma, so
        # name='Ada Lovelace' inserted just "Ada" with no error.
        r = self.t.translate(query)
        assert r.error is None
        assert r.translated_query["action"] == "insert"
        assert r.translated_query["data"] == expected

    @pytest.mark.parametrize(
        ("query", "key", "quote", "other"),
        [
            # Each stored {"name": "Ada"} and dropped the rest without an error.
            ("insert name='Ada''s book' into books", "name", "'", '"'),
            ("insert name='Ada\\'s book' into books", "name", "'", '"'),
            ("insert name=Ada's into books", "name", "'", '"'),
            ('insert title="The ""Best"" one" into books', "title", '"', "'"),
            ("insert name='Ada Lovelace's book' into books", "name", "'", '"'),
            ('add title="The ""Best"" one", year=1990 into books', "title", '"', "'"),
            # The pairs before the cut-short one do not make it through either.
            ("add year=1843, name='Ada''s book' into books", "name", "'", '"'),
        ],
    )
    def test_insert_refuses_a_value_a_quote_would_cut_short(self, query, key, quote, other):
        r = self.t.translate(query)
        assert r.translated_query is None
        assert r.error.startswith(f"The value of '{key}' has a {quote} inside it")
        assert "nothing was inserted" in r.error
        assert f"Wrap the value in {other} instead" in r.error

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            # The other quote holds this one, as before (eDB#341).
            ('insert name="Ada\'s book" into books', {"name": "Ada's book"}),
            ("insert note='say \"hi\"' into notes", {"note": 'say "hi"'}),
            # A quote that is not closed still reads as before (#332); only one
            # that reappears before the next "=" is refused, since that is what
            # shows the value was meant to run on. An unclosed quote with no
            # second one still ends the value at a space, and the words after
            # it are skipped, as on master (srpatcha, review of #370).
            ("add name='Ada, city='Paris' into users", {"name": "Ada", "city": "Paris"}),
            ("insert name='Ada age=3 into t", {"name": "Ada", "age": "3"}),
            ("insert name='Ada Lovelace into t", {"name": "Ada"}),
            # The quote after the next "=" is the next pair's, not this one's.
            ("insert a='x b='y' into t", {"a": "x", "b": "y"}),
        ],
    )
    def test_the_other_quote_still_holds_a_quote(self, query, expected):
        r = self.t.translate(query)
        assert r.error is None
        assert r.translated_query["data"] == expected

    def test_delete_where_keeps_case_of_value(self):
        r = self.t.translate("Delete from users where name='Ada'")
        assert r.translated_query["where"] == {"name": "Ada"}

    # eDB#449: the select and count rules read the name and dropped the rest,
    # so a condition was answered with every row, or with the count of all rows.
    @pytest.mark.parametrize(
        "query",
        [
            "show users where id=1",
            "list all users where name=ada",
            "get users where id = 2",
            "display the users WHERE id=1",
            "count users where age=30",
            "how many users where age=30",
            "count logs where user=Alice",
            # A find the find rule cannot read fell through to the select rule.
            "find users where age > 30",
            "find users where name=",
        ],
    )
    def test_a_condition_the_rule_cannot_apply_is_declined(self, query):
        r = self.t.translate(query, context={"tables": ["users"]})
        assert r.translated_query is None
        assert r.error.startswith("Could not understand the query")

    def test_a_table_named_where_can_still_be_shown_and_counted(self):
        assert self.t.translate("show where").translated_query["table"] == "where"
        assert self.t.translate("count where").translated_query["collection"] == "where"

    def test_words_after_the_name_other_than_where_are_still_ignored(self):
        r = self.t.translate("show all users please")
        assert r.translated_query == {"type": "sql", "action": "select", "table": "users"}
        r = self.t.translate("count orders somewhere")
        assert r.translated_query["collection"] == "orders"

    def test_find_with_a_condition_it_can_read_is_unchanged(self):
        r = self.t.translate("find users where name=ada")
        assert r.translated_query["action"] == "find"
        assert r.translated_query["filter"] == {"name": "ada"}

    def test_count_keeps_case_of_collection(self):
        r = self.t.translate("How many Orders")
        assert r.translated_query["collection"] == "Orders"

    def test_find_with_mixed_case_value_matches_stored_document(self):
        from edb.core.database import Database
        from edb.query.parser import QueryParser
        from edb.query.planner import QueryPlanner

        with Database(":memory:") as db:
            # Two documents differing only in case: a find that ignored its
            # filter, or lowercased the value, would return the wrong one or
            # both, so row_count alone cannot pass by accident.
            db.docs.insert("users", {"name": "Ada"})
            db.docs.insert("users", {"name": "ada"})
            r = self.t.translate("find users where name=Ada")
            result = QueryPlanner(db).execute(QueryParser().parse(r.translated_query))
            assert result.success
            assert result.row_count == 1
            assert [d["data"]["name"] for d in result.data] == ["Ada"]

    def test_find_with_numeric_value_matches_stored_int(self):
        from edb.core.database import Database
        from edb.query.parser import QueryParser
        from edb.query.planner import QueryPlanner

        with Database(":memory:") as db:
            db.docs.insert("sensors", {"name": "temp", "threshold": 42})
            db.docs.insert("sensors", {"name": "humidity", "threshold": 80})
            r = self.t.translate("find sensors where threshold=42")
            assert r.translated_query["filter"] == {"threshold": 42}
            result = QueryPlanner(db).execute(QueryParser().parse(r.translated_query))
            assert result.success
            assert result.row_count == 1
            assert result.data[0]["data"]["name"] == "temp"

    def test_find_with_float_value_matches_stored_float(self):
        from edb.core.database import Database
        from edb.query.parser import QueryParser
        from edb.query.planner import QueryPlanner

        with Database(":memory:") as db:
            # A second, non-matching document: with only one stored, row_count == 1
            # also holds when the filter is ignored entirely.
            db.docs.insert("metrics", {"name": "pi", "value": 3.14})
            db.docs.insert("metrics", {"name": "e", "value": 2.72})
            r = self.t.translate("find metrics where value=3.14")
            assert r.translated_query["filter"] == {"value": 3.14}
            result = QueryPlanner(db).execute(QueryParser().parse(r.translated_query))
            assert result.success
            assert result.row_count == 1
            assert result.data[0]["data"]["name"] == "pi"

    def test_find_string_value_stays_string(self):
        r = self.t.translate("find users where name=alice")
        assert r.translated_query["filter"] == {"name": "alice"}
        assert isinstance(r.translated_query["filter"]["name"], str)

    def test_find_quoted_numeric_value_stays_string(self):
        """Quoting is the only way to ask for the stored string "25" rather than 25."""
        for query in ('find users where id="25"', "find users where id='25'"):
            r = self.t.translate(query)
            assert r.translated_query["filter"] == {"id": "25"}, query
            assert isinstance(r.translated_query["filter"]["id"], str), query

    def test_find_quoted_numeric_matches_stored_string(self):
        from edb.core.database import Database
        from edb.query.parser import QueryParser
        from edb.query.planner import QueryPlanner

        with Database(":memory:") as db:
            db.docs.insert("codes", {"name": "text", "id": "25"})
            db.docs.insert("codes", {"name": "number", "id": 25})
            r = self.t.translate('find codes where id="25"')
            result = QueryPlanner(db).execute(QueryParser().parse(r.translated_query))
            assert result.success
            assert result.row_count == 1
            assert result.data[0]["data"]["name"] == "text"

    def test_find_only_json_number_syntax_is_coerced(self):
        """Coercion follows JSON's grammar, not Python's literal syntax.

        int()/float() accept forms that cannot appear in a stored document, so
        coercing them would produce a filter value that can never match.
        """
        for text, expected in [
            ("25", 25),
            ("-3", -3),
            ("0", 0),
            ("3.14", 3.14),
            ("1e5", 100000.0),
            ("1_000", "1_000"),
            ("01", "01"),
            ("+25", "+25"),
            ("0x10", "0x10"),
            ("nan", "nan"),
            ("inf", "inf"),
            ("1e400", "1e400"),
        ]:
            r = self.t.translate(f"find t where k={text}")
            assert r.translated_query["filter"] == {"k": expected}, text

    def test_find_large_integer_filter_keeps_full_precision(self):
        big = "12345678901234567890"
        r = self.t.translate(f"find t where k={big}")
        assert r.translated_query["filter"] == {"k": int(big)}

    def test_find_oversized_integer_stays_string_instead_of_raising(self):
        """A digit run past CPython's int() limit must not escape translate().

        int() refuses a string longer than sys.get_int_max_str_digits() (4300 by
        default). translate() is called straight from POST /ebot/query with no
        handler, so letting that ValueError out turns a query into a 500.
        """
        import sys

        oversized = "9" * (sys.get_int_max_str_digits() + 700)
        r = self.t.translate(f"find t where k={oversized}")
        assert r.translated_query["filter"] == {"k": oversized}
        assert isinstance(r.translated_query["filter"]["k"], str)

    # ------------------------------------------------------------------
    # A newline between a rule's keyword and its value is separator
    # whitespace, not part of the value. The patterns that used to absorb it
    # (`\s+` after "key", `\s*` after "=") were replaced by a slice, so
    # rejecting it would silently reroute these queries -- "get key\n<k>"
    # to a SELECT on a table called "key", and "find ... =\n<v>" to an
    # *unfiltered* SELECT that returns every row.
    # ------------------------------------------------------------------

    def test_get_key_accepts_a_newline_before_the_key(self):
        r = self.t.translate("get key \nSession-Token")
        assert r.translated_query == {
            "type": "kv",
            "action": "get",
            "key": "Session-Token",
        }

    def test_find_accepts_a_newline_before_the_value(self):
        r = self.t.translate("find users where name=\nAda")
        assert r.translated_query["action"] == "find"
        assert r.translated_query["filter"] == {"name": "Ada"}

    def test_delete_accepts_a_newline_before_the_value(self):
        r = self.t.translate("delete from users where name=\nAda")
        assert r.translated_query["action"] == "delete"
        assert r.translated_query["where"] == {"name": "Ada"}

    def test_value_containing_a_newline_is_still_rejected(self):
        # `.` never matched a newline, so a value could not span lines.
        assert self.t.translate("get key a\nb").translated_query != {
            "type": "kv",
            "action": "get",
            "key": "a\nb",
        }

    def test_gibberish_errors_with_hint(self):
        r = self.t.translate("florp the wobble")
        assert r.error is not None
        assert "show all users" in r.error

    # ------------------------------------------------------------------
    # ReDoS regression (CodeQL py/polynomial-redos, 4 high alerts).
    #
    # The four patterns below used to pair a lazy `(.+?)` with an adjacent
    # `\s*`/`\s+`, so a long run of spaces made matching quadratic. The
    # patterns are now unambiguous; these tests pin both that each entry
    # point still translates correctly (including runs of internal
    # whitespace and preserved case) and that the blow-up is gone.
    # ------------------------------------------------------------------

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            # find: keywords in any case, names/fields/values keep theirs,
            # and runs of internal whitespace survive inside the value.
            (
                "find Users where Name=Ada   Lovelace",
                {
                    "type": "document",
                    "action": "find",
                    "collection": "Users",
                    "filter": {"Name": "Ada   Lovelace"},
                },
            ),
            (
                "FIND IN Orders WHERE Status='In   Transit'",
                {
                    "type": "document",
                    "action": "find",
                    "collection": "Orders",
                    "filter": {"Status": "In   Transit"},
                },
            ),
            # get key: extra spaces after the keyword are separators, but
            # spaces inside the key are part of the key.
            (
                "get key   Session   Token",
                {"type": "kv", "action": "get", "key": "Session   Token"},
            ),
            (
                'GET KEY "My   Key"',
                {"type": "kv", "action": "get", "key": "My   Key"},
            ),
            # delete: same value handling as find.
            (
                "Delete from Users where Name='Ada   Lovelace'",
                {
                    "type": "sql",
                    "action": "delete",
                    "table": "Users",
                    "where": {"Name": "Ada   Lovelace"},
                },
            ),
        ],
    )
    def test_redos_fix_keeps_translation(self, query, expected):
        r = self.t.translate(query)
        assert r.error is None
        assert r.translated_query == expected

    def test_redos_fix_keeps_insert_with_internal_whitespace(self):
        # The insert data is captured by its own pattern; runs of spaces
        # between the key=value pairs must still parse.
        r = self.t.translate("ADD Name=Ada,   Age=36   INTO   Users")
        assert r.error is None
        assert r.translated_query["type"] == "sql"
        assert r.translated_query["action"] == "insert"
        assert r.translated_query["table"] == "Users"
        assert r.translated_query["data"] == {"Name": "Ada", "Age": "36"}

    @pytest.mark.parametrize(
        "prefix",
        [
            # The prefixes CodeQL named, for each of the four arms.
            "find 0 where 0=",
            "get key ",
            "add ",
            "delete 0 where 0=",
            # ...and the same four with one character of data before the run.
            # These matter on their own: a rule whose leading `\s+` is reached
            # by a *scan* rather than an anchored match re-reads the rest of
            # the run from every offset inside it, which is quadratic even
            # though the bare-prefix form above stays fast (the rule's own
            # greedy `\s+` swallows a run that directly follows the keyword).
            "find 0 where 0=a",
            "get key a",
            "add a",
            "delete 0 where 0=a",
        ],
    )
    def test_redos_adversarial_input_is_linear(self, prefix):
        # The exact prefixes CodeQL reported, plus a long run of spaces. The
        # trailing "x\ny" earns its keep twice: it survives translate()'s
        # .strip(), so the space run really reaches the regexes, and the
        # embedded newline blocks the value capture ("." never matches a
        # newline) so the overall match fails -- a failing match is what made
        # the old patterns retry every split of the space run.
        #
        # Timed by growth rather than against a wall clock budget: the old
        # patterns were quadratic, so 8x the input cost ~64x the time. Linear
        # code costs ~8x by itself (measured 6-8x), so the allowance is 16x:
        # room for runner noise, still 4x below a quadratic regression.
        import time

        # Each timed batch runs until it has taken batch_seconds, long enough to
        # clear the timer's resolution: healthy code takes microseconds a call,
        # so a single call was too fast to time and the growth check had to be
        # skipped on fast runners (eDB#300). A regression takes far longer than
        # that on its first call, so it stops after one call and costs no more
        # than before. max_calls only guards against a runaway loop; healthy
        # code reaches batch_seconds first (a few hundred calls).
        batch_seconds = 1e-3
        max_calls = 500

        def elapsed(n):
            text = prefix + " " * n + "x\ny"
            best = float("inf")
            for _ in range(3):
                calls, t0 = 0, time.perf_counter()
                while True:
                    self.t.translate(text)
                    calls += 1
                    spent = time.perf_counter() - t0
                    if spent >= batch_seconds or calls >= max_calls:
                        break
                best = min(best, spent / calls)
            return best

        def measure():
            return elapsed(2_000), elapsed(16_000)

        small, large = measure()
        # Absolute ceiling: the old code needed many seconds here.
        assert large < 1.0, f"{prefix!r} took {large:.3f}s on 16k spaces"
        # Growth check: linear-ish, nowhere near the ~64x of a quadratic scan.
        # A pause in a busy runner during the small batches can inflate one
        # measurement past 16x on healthy code. A real regression scales the
        # same way every time, so measure again, up to twice, and fail only if
        # every measurement is over.
        for _ in range(2):
            if large <= small * 16:
                break
            small, large = measure()
        assert large <= small * 16, f"{prefix!r} scaled {large / small:.1f}x for 8x input"

    @pytest.mark.parametrize(
        ("query", "table", "expected"),
        [
            # `in`, `to` and `into` are separators only outside a quoted
            # value. Each of these inserted a truncated value into a table
            # named after a word of the value itself.
            ("insert name='Ada in Wonderland' into users", "users", {"name": "Ada in Wonderland"}),
            ("insert note='reply to sender' into notes", "notes", {"note": "reply to sender"}),
            ('add t="go into orbit" into logs', "logs", {"t": "go into orbit"}),
        ],
    )
    def test_insert_separator_inside_quoted_value_is_not_a_separator(self, query, table, expected):
        r = self.t.translate(query)
        assert r.error is None
        assert r.translated_query["action"] == "insert"
        # The table is the assertion that matters: 'Ada in Wonderland' used to
        # insert {"name": "Ada"} into a table called 'Wonderland'.
        assert r.translated_query["table"] == table
        assert r.translated_query["data"] == expected

    def test_insert_data_scan_is_linear(self):
        # `(\w+)\s*=` under finditer re-tried a run of word characters from
        # every offset when no `=` followed, so insert data was quadratic:
        # CodeQL py/polynomial-redos, measured 1.7s for 16,000 characters.
        # Same growth-based shape as test_redos_adversarial_input_is_linear.
        import time

        batch_seconds = 1e-3
        max_calls = 500

        def elapsed(n):
            text = "insert " + "0" * n + " into t"
            best = float("inf")
            for _ in range(3):
                calls, t0 = 0, time.perf_counter()
                while True:
                    self.t.translate(text)
                    calls += 1
                    spent = time.perf_counter() - t0
                    if spent >= batch_seconds or calls >= max_calls:
                        break
                best = min(best, spent / calls)
            return best

        def measure():
            return elapsed(2_000), elapsed(16_000)

        small, large = measure()
        assert large < 1.0, f"16k-character insert data took {large:.3f}s"
        for _ in range(2):
            if large <= small * 16:
                break
            small, large = measure()
        assert large <= small * 16, f"insert data scaled {large / small:.1f}x for 8x input"

    def test_kwargs_stored(self):
        t = NLQueryTranslator(provider="rule_based", foo="bar")
        assert t._kwargs == {"foo": "bar"}


class FakeCompletions:
    def __init__(self, content):
        self._content = content

    def create(self, **kwargs):
        self.kwargs = kwargs

        class Choice:
            class Message:
                def __init__(self, content):
                    self.content = content

            def __init__(self, content):
                self.message = self.Message(content)

        class Response:
            def __init__(self, content):
                self.choices = [Choice(content)]

        return Response(self._content)


class FakeChat:
    def __init__(self, content):
        self.completions = FakeCompletions(content)


class FakeOpenAIClient:
    last_instance = None

    def __init__(self, content='{"type": "kv", "action": "get", "key": "k"}', **kwargs):
        self.kwargs = kwargs
        self.chat = FakeChat(content)
        FakeOpenAIClient.last_instance = self


def install_fake_openai(monkeypatch, content='{"type": "kv", "action": "get", "key": "k"}'):
    import types

    fake = types.ModuleType("openai")
    fake.__dict__["OpenAI"] = lambda **kwargs: FakeOpenAIClient(content, **kwargs)
    monkeypatch.setitem(sys.modules, "openai", fake)


class TestLLMTranslator:
    def test_constructor_stores_settings(self):
        t = LLMTranslator(api_key="k", model="gpt-4o", base_url="https://x/v1")
        assert t._api_key == "k"
        assert t._model == "gpt-4o"
        assert t._base_url == "https://x/v1"

    def test_missing_openai_package_errors(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "openai", None)
        t = LLMTranslator(api_key="k")
        r = t.translate("show users")
        assert "OpenAI package not installed" in r.error

    def test_translate_parses_llm_json(self, monkeypatch):
        install_fake_openai(monkeypatch)
        t = LLMTranslator(api_key="k", model="gpt-4o", base_url="https://x/v1")
        r = t.translate("get the key k")
        assert r.error is None
        assert r.translated_query == {"type": "kv", "action": "get", "key": "k"}
        client = FakeOpenAIClient.last_instance
        assert client.kwargs["api_key"] == "k"
        assert client.kwargs["base_url"] == "https://x/v1"
        create_kwargs = client.chat.completions.kwargs
        assert create_kwargs["model"] == "gpt-4o"
        assert create_kwargs["messages"][0]["role"] == "system"
        assert "get the key k" in create_kwargs["messages"][1]["content"]

    def test_context_appended_to_user_message(self, monkeypatch):
        install_fake_openai(monkeypatch)
        LLMTranslator(api_key="k").translate("show users", context={"table": "users"})
        create_kwargs = FakeOpenAIClient.last_instance.chat.completions.kwargs
        assert json.dumps({"table": "users"}) in create_kwargs["messages"][1]["content"]

    def test_fenced_json_stripped(self, monkeypatch):
        install_fake_openai(monkeypatch, '```json\n{"type": "kv", "action": "list"}\n```')
        r = LLMTranslator(api_key="k").translate("list keys")
        assert r.error is None
        assert r.translated_query == {"type": "kv", "action": "list"}

    def test_invalid_json_errors(self, monkeypatch):
        install_fake_openai(monkeypatch, "not json at all {{{")
        r = LLMTranslator(api_key="k").translate("show users")
        assert "invalid JSON" in r.error

    def test_client_exception_errors(self, monkeypatch):
        import types

        fake = types.ModuleType("openai")

        def boom(**kwargs):
            raise RuntimeError("network down")

        fake.__dict__["OpenAI"] = boom
        monkeypatch.setitem(sys.modules, "openai", fake)
        r = LLMTranslator(api_key="k").translate("show users")
        assert "LLM error" in r.error


@pytest.mark.parametrize(
    "text,expected_type",
    [
        ("list tables", "sql"),
        ("list collections", "document"),
        ("list keys", "kv"),
        ("show all sensors", "sql"),
        ("how many events", "document"),
        ("get key api-token", "kv"),
        ("get users", "sql"),  # plain "get <table>" keeps its SELECT meaning
    ],
)
def test_translator_parametrized_shapes(text, expected_type):
    r = NLQueryTranslator().translate(text)
    assert r.error is None
    assert r.translated_query["type"] == expected_type
