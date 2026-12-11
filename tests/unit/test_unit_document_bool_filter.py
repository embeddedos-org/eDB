"""DocumentStore.find() compares filter values as JSON values (eDB#340).

It compared with Python's ==, where True == 1 and False == 0, also inside lists
and dicts, so a filter for 1 returned documents storing true, and a filter for
true returned documents storing 1. JSON's true and 1 are different values.
"""

import pytest

from edb.core.database import Database
from edb.core.document import _json_equal
from edb.ebot.translator import NLQueryTranslator

STORED = {
    "bool_true": True,
    "int_one": 1,
    "float_one": 1.0,
    "bool_false": False,
    "int_zero": 0,
    "none": None,
    "list_true": [True],
    "list_one": [1],
    "obj_true": {"on": True},
    "obj_one": {"on": 1},
}


@pytest.fixture
def db():
    database = Database(":memory:")
    for name, value in STORED.items():
        database.docs.insert("flags", {"name": name, "enabled": value})
    yield database
    database.close()


def names(db, filter_dict):
    return sorted(d.data["name"] for d in db.docs.find("flags", filter_dict))


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [
        (1, ["float_one", "int_one"]),
        (1.0, ["float_one", "int_one"]),
        (True, ["bool_true"]),
        (0, ["int_zero"]),
        (False, ["bool_false"]),
        ([1], ["list_one"]),
        ([True], ["list_true"]),
        ({"on": 1}, ["obj_one"]),
        ({"on": True}, ["obj_true"]),
        (None, ["none"]),
    ],
)
def test_a_filter_matches_only_its_own_json_type(db, wanted, expected):
    assert names(db, {"enabled": wanted}) == expected
    # count() filters through find(), so it agrees.
    assert db.docs.count("flags", {"enabled": wanted}) == len(expected)


def test_paging_counts_only_the_documents_that_match(db):
    # Before, the bool documents took places in the page.
    page = db.docs.find("flags", {"enabled": 1}, limit=1, offset=1)
    assert [d.data["name"] for d in page] == ["float_one"]


@pytest.mark.parametrize(
    ("stored", "wanted", "equal"),
    [
        (True, True, True),
        (False, False, True),
        (True, False, False),
        (True, 1, False),
        (1, True, False),
        (False, 0, False),
        (0, False, False),
        (1, 1.0, True),
        ("1", 1, False),
        ("a", "a", True),
        (None, None, True),
        (None, False, False),
        ([1, [True]], [1, [True]], True),
        ([1, [True]], [1, [1]], False),
        ([1, 2], [1], False),
        ([1], [1, 2], False),
        ({"a": {"b": False}}, {"a": {"b": 0}}, False),
        ({"a": {"b": 0}}, {"a": {"b": 0.0}}, True),
        ({"a": 1}, {"a": 1, "b": 2}, False),
        ({"a": 1, "b": 2}, {"a": 1}, False),
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),
        ([1], (1,), False),
    ],
)
def test_json_equal(stored, wanted, equal):
    assert _json_equal(stored, wanted) is equal


def test_deeply_nested_values_compare_without_recursion(db):
    # The Python API stores any depth; == handled one this deep, and so must
    # the comparison that replaces it.
    def nested(leaf, depth=900):
        value = leaf
        for _ in range(depth):
            value = [value]
        return value

    db.docs.insert("deep", {"name": "one", "v": nested(1)})
    db.docs.insert("deep", {"name": "true", "v": nested(True)})
    assert [d.data["name"] for d in db.docs.find("deep", {"v": nested(1)})] == ["one"]
    assert [d.data["name"] for d in db.docs.find("deep", {"v": nested(True)})] == ["true"]


def test_filters_without_booleans_are_unchanged(db):
    db.docs.insert("people", {"name": "ada", "age": 36, "tags": ["x"]})
    db.docs.insert("people", {"name": "bob", "age": 36.0, "tags": ["y"]})
    found = db.docs.find("people", {"age": 36})
    assert sorted(d.data["name"] for d in found) == ["ada", "bob"]
    assert [d.data["name"] for d in db.docs.find("people", {"name": "ada", "tags": ["x"]})] == [
        "ada"
    ]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("find flags where enabled=true", True),
        ("find flags where enabled=false", False),
        ("find flags where enabled = true", True),
        ('find flags where enabled="true"', "true"),
        ("find flags where enabled='false'", "false"),
        ("find flags where enabled=True", "True"),
        ("find flags where enabled=TRUE", "TRUE"),
        ("find flags where enabled=1", 1),
        ("find flags where enabled=truth", "truth"),
    ],
)
def test_ebot_reads_unquoted_true_and_false_as_booleans(text, value):
    # The query text had no way to write a boolean, so once 1 stopped matching
    # true, eBot could not filter on one. Only JSON's own spelling is read as
    # a boolean; a quoted value stays text.
    query = NLQueryTranslator().translate(text).translated_query
    assert query["filter"] == {"enabled": value}
    assert type(query["filter"]["enabled"]) is type(value)
