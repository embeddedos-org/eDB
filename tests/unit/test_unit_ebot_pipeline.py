"""eBot's rule-based translation, run end to end against an in-memory Database.

Each test takes a plain-English query through the same steps as POST
/ebot/query -- NLQueryTranslator, PromptSanitizer.validate_translation(),
QueryParser and QueryPlanner -- and checks what the store holds or returns,
not only the shape of the translated query. The translator tests check the
dict it produces; these check that the dict is one the query layer accepts
and runs as intended.
"""

from typing import Any

import pytest

from edb.core.database import Database
from edb.ebot.sanitizer import PromptSanitizer
from edb.ebot.translator import NLQueryTranslator
from edb.query.models import QueryType, UnifiedQueryResult
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def db():
    database = Database(":memory:")
    # AUTOINCREMENT makes SQLite create its own sqlite_sequence table.
    database.sql.execute_raw(
        "CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, city TEXT)"
    )
    yield database
    database.close()


def ask(db: Database, text: str, role: str = "admin", context: Any = None) -> UnifiedQueryResult:
    """Translate, validate, parse and run *text*, as the eBot route does."""
    sanitizer = PromptSanitizer()
    cleaned, _ = sanitizer.sanitize_input(text)
    if context is None:
        context = {"tables": db.sql.list_tables()}
    translation = NLQueryTranslator().translate(cleaned, context)
    validated = sanitizer.validate_translation(translation, role)
    assert validated.error is None, validated.error
    assert validated.translated_query is not None
    return QueryPlanner(db).execute(QueryParser().parse(validated.translated_query))


def refusal(db: Database, text: str, role: str = "admin") -> str | None:
    """The sanitizer's error for *text*, or None if it would run."""
    sanitizer = PromptSanitizer()
    translation = NLQueryTranslator().translate(text, {"tables": db.sql.list_tables()})
    return sanitizer.validate_translation(translation, role).error


def test_list_tables_runs_and_hides_internal_and_sqlite_tables(db):
    db.sql.execute_raw("CREATE TABLE orders (id INTEGER)")
    r = ask(db, "list tables", role="read_only")
    assert r.success, r.error
    names = sorted(row["name"] for row in r.data)
    # Database(":memory:") also holds _kv, _documents, ... and sqlite_sequence.
    assert names == ["orders", "users"]


def test_list_collections_runs_against_the_document_store(db):
    db.docs.insert("logs", {"msg": "a"})
    db.docs.insert("events", {"msg": "b"})
    r = ask(db, "list collections")
    assert r.success, r.error
    assert sorted(r.data) == ["events", "logs"]
    assert r.row_count == 2


def test_list_keys_returns_the_first_page_of_keys(db):
    db.kv.set_many({f"k{i:03d}": i for i in range(101)})
    r = ask(db, "list keys")
    assert r.success, r.error
    assert r.data == [f"k{i:03d}" for i in range(100)]
    assert r.metadata == {"limit": 100, "offset": 0, "truncated": True}


def test_get_key_reads_a_non_ascii_key_and_its_value(db):
    db.kv.set("café-token", {"owner": "Zoë"})
    r = ask(db, "get key café-token")
    assert r.success, r.error
    assert (r.data, r.row_count) == ({"owner": "Zoë"}, 1)


def test_insert_stores_a_quoted_value_with_spaces_and_non_ascii_text(db):
    r = ask(db, "insert name='Ada Lovelace' city=Zürich into users")
    assert r.success, r.error
    assert r.row_count == 1
    rows = db.sql.select("users", columns=["name", "city"]).rows
    assert rows == [{"name": "Ada Lovelace", "city": "Zürich"}]


def test_show_reads_back_what_insert_stored(db):
    ask(db, "add name=Grace city=Arlington to users")
    r = ask(db, "show all users", role="read_only")
    assert r.success, r.error
    assert [(row["name"], row["city"]) for row in r.data] == [("Grace", "Arlington")]
    assert r.metadata["columns"] == ["id", "name", "city"]


def test_find_matches_a_stored_number_only_when_the_value_is_unquoted(db):
    db.docs.insert("people", {"name": "Ada", "age": 30})
    db.docs.insert("people", {"name": "Bob", "age": "30"})
    bare = ask(db, "find people where age=30")
    assert bare.success, bare.error
    assert [d["data"]["name"] for d in bare.data] == ["Ada"]
    quoted = ask(db, 'find people where age="30"')
    assert [d["data"]["name"] for d in quoted.data] == ["Bob"]


def test_delete_removes_only_the_matching_row(db):
    db.sql.insert("users", {"name": "Ada", "city": "London"})
    db.sql.insert("users", {"name": "Bob", "city": "Paris"})
    r = ask(db, "delete from users where name=Ada")
    assert r.success, r.error
    assert r.row_count == 1
    assert [row["name"] for row in db.sql.select("users").rows] == ["Bob"]


def test_count_of_a_known_table_counts_its_rows_not_a_collection(db):
    db.sql.insert("users", {"name": "Ada"})
    db.sql.insert("users", {"name": "Bob"})
    r = ask(db, "how many users")
    assert r.success, r.error
    assert r.query_type == QueryType.SQL
    assert (r.data, r.row_count) == ({"count": 2}, 2)
    # Without the table list, the same words count a document collection.
    no_tables = ask(db, "how many users", context={})
    assert no_tables.query_type == QueryType.DOCUMENT
    assert no_tables.data == {"count": 0}


def test_a_write_the_role_may_not_make_is_refused_before_it_runs(db):
    error = refusal(db, "insert name=Mallory into users", role="read_only")
    assert error == "Permission denied: role 'read_only' cannot 'insert'"
    assert db.sql.count("users") == 0


@pytest.mark.parametrize("text", ["show _kv", "count _documents", "show sqlite_sequence"])
def test_an_internal_table_named_in_plain_english_is_refused(db, text):
    name = text.split()[-1]
    assert refusal(db, text) == f"Invalid or reserved name: '{name}'"
