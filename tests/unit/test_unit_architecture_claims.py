"""The stores keep their data the way architecture.md describes."""

import re
from pathlib import Path

from edb.core.database import Database

DOC = Path(__file__).parents[2] / "docs" / "architecture.md"


def test_the_document_table_has_the_columns_listed():
    listed = re.search(r"`_documents` \((.+?)\), and", DOC.read_text(encoding="utf-8"))
    assert listed is not None
    with Database(":memory:") as db:
        db.docs.insert("a", {})
        db.docs.insert("b", {})
        columns = [r["name"] for r in db.engine.fetchall("PRAGMA table_info(_documents)")]
        assert db.engine.fetchall("SELECT 1 FROM _documents") != []
        assert db.sql.list_tables() == []  # no table for each collection
    assert re.findall(r"`(\w+)`", listed[1]) == columns


def test_an_expired_key_stays_until_it_is_read_or_pruned():
    with Database(":memory:") as db:

        def stored():
            return {r["key"] for r in db.engine.fetchall("SELECT key FROM _kv")}

        db.kv.set("read", 1, ttl=-1)
        db.kv.set("not read", 1, ttl=-1)
        assert db.kv.list_keys() == []
        assert stored() == {"read", "not read"}
        assert db.kv.get("read") is None
        assert stored() == {"not read"}
        assert db.kv.prune_expired() == 1
        assert stored() == set()
