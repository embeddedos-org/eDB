# SPDX-License-Identifier: MIT
"""A document find or count with a doc_id is refused.

find and count read only 'filter', so a doc_id was ignored and the query
answered with every document in the collection, or counted them all, even
for an id that does not exist.
"""

from collections.abc import Generator

import pytest

from edb.core.database import Database
from edb.query.parser import QueryParser
from edb.query.planner import QueryPlanner


@pytest.fixture
def run() -> Generator:
    db = Database(":memory:")
    for i in (1, 2, 3):
        db.docs.insert("logs", {"n": i}, doc_id=f"id-{i}")
    planner, parse = QueryPlanner(db), QueryParser().parse
    yield lambda body: planner.execute(parse(body))
    db.close()


@pytest.mark.parametrize("action", ["find", "count"])
@pytest.mark.parametrize("doc_id", ["id-1", "no-such-id"])
def test_doc_id_is_refused(run, action: str, doc_id: str) -> None:
    r = run({"type": "document", "action": action, "collection": "logs", "doc_id": doc_id})
    assert r.success is False
    assert r.error == f"{action} does not take 'doc_id'; use find_by_id"


def test_find_by_id_still_reads_one_document(run) -> None:
    r = run({"type": "document", "action": "find_by_id", "collection": "logs", "doc_id": "id-2"})
    assert r.success is True
    assert r.data["data"] == {"n": 2}


def test_find_and_count_without_doc_id_are_unchanged(run) -> None:
    assert run({"type": "document", "action": "count", "collection": "logs"}).data == {"count": 3}
    r = run({"type": "document", "action": "find", "collection": "logs", "filter": {"n": 1}})
    assert r.success is True
    assert r.row_count == 1
