"""count() with a filter does not keep the documents it counts."""

import tracemalloc

from edb.core.database import Database


def peak(db, collection):
    db.docs.count(collection, {"kind": "a"})
    tracemalloc.start()
    try:
        db.docs.count(collection, {"kind": "a"})
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_memory_does_not_grow_with_the_count():
    with Database(":memory:") as db:
        for name, size in (("small", 500), ("large", 3000)):
            db.docs.insert_many(name, [{"kind": "a", "text": "x" * 500} for _ in range(size)])
        assert peak(db, "large") < 2 * peak(db, "small")


def test_the_count_is_that_of_find():
    with Database(":memory:") as db:
        db.docs.insert_many("c", [{"n": i % 3, "flag": i % 2 == 0} for i in range(700)])
        for wanted in ({"n": 1}, {"n": 1, "flag": True}, {"n": 9}, {"flag": 1}):
            assert db.docs.count("c", wanted) == len(db.docs.find("c", wanted))
