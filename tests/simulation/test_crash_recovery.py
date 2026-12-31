"""A killed process loses its open transaction and nothing it had committed.

This is a process crash, not a power loss: pages SQLite has handed to the operating
system survive it, so it does not show that they reach the disk.
"""

import os
import subprocess
import sys
from pathlib import Path

import edb
from edb.core.database import Database

WRITER = '''
import sys, time
from edb.core.database import Database

db = Database(sys.argv[1])
db.engine.execute("CREATE TABLE t (n INTEGER)")
db.fts.create_index("notes", ["body"])


def write(n):
    db.kv.set(f"k{n}", n)
    db.docs.insert("c", {"n": n}, doc_id=str(n))
    db.sql.insert("t", {"n": n})
    db.graph.add_node("L", node_id=str(n))
    db.fts.index_document("notes", str(n), {"body": "word"})


for n in range(20):
    write(n)
with db.transaction():
    for n in range(20, 40):
        write(n)
    print("in the transaction", flush=True)
    time.sleep(60)
'''


def test_a_killed_process_keeps_exactly_its_committed_writes(tmp_path):
    path = str(tmp_path / "crash.db")
    process = subprocess.Popen(
        [sys.executable, "-c", WRITER, path],
        env={**os.environ, "PYTHONPATH": str(Path(edb.__file__).parents[1])},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    try:
        assert process.stdout.readline() == "in the transaction\n"
    finally:
        process.kill()  # SIGKILL: no handler, no close(), no rollback
        process.wait()
        process.stdout.close()

    committed = {str(n) for n in range(20)}
    with Database(path) as db:
        assert db.engine.fetchall("PRAGMA integrity_check")[0][0] == "ok"
        assert set(db.kv.list_keys()) == {f"k{n}" for n in committed}
        assert {d.id for d in db.docs.find("c")} == committed
        assert {str(row["n"]) for row in db.sql.select("t").rows} == committed
        assert {node["id"] for node in db.graph.find_nodes()} == committed
        assert {hit.doc_id for hit in db.fts.search("notes", "word", limit=100)} == committed
        db.kv.set("after", 1)  # the lock went with the process
