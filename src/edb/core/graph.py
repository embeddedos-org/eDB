"""EoS eDB GraphStore — directed property graph with BFS/DFS traversal."""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from .engine import StorageEngine
from .paging import check_page_arg

_SCHEMA = """
CREATE TABLE IF NOT EXISTS _graph_nodes (
    node_id    TEXT PRIMARY KEY,
    label      TEXT NOT NULL DEFAULT '',
    properties TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS _graph_edges (
    edge_id       TEXT PRIMARY KEY,
    src           TEXT NOT NULL,
    dst           TEXT NOT NULL,
    relationship  TEXT NOT NULL DEFAULT '',
    properties    TEXT NOT NULL DEFAULT '{}',
    weight        REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS idx_edge_src ON _graph_edges(src);
CREATE INDEX IF NOT EXISTS idx_edge_dst ON _graph_edges(dst);
-- SQLite index names are schema-wide, not per-table, so IF NOT EXISTS would
-- silently skip this one if a user table already owned the name. Namespaced
-- after the table it indexes to keep that unlikely.
CREATE INDEX IF NOT EXISTS idx_graph_nodes_label ON _graph_nodes(label);
"""


class GraphStore:
    """
    Directed property graph.

    API (matches test expectations):
        add_node(label, properties={}, node_id=None) -> dict
        get_node(node_id) -> dict | None
        find_nodes(label=None, limit=100, offset=0) -> list[dict]
        delete_node(node_id) -> bool
        add_edge(src, dst, relationship, properties={}) -> dict
        get_edges(node_id, direction='both', relationship=None) -> list[dict]
        delete_edge(edge_id) -> bool
        traverse(start, relationship=None, depth=1) -> list[dict]
        shortest_path(src, dst) -> list[str] | None
        node_count() -> int
        edge_count() -> int

    find_nodes(), get_edges(), traverse() and add_edge() check their arguments
    and raise ValueError or TypeError instead of answering a different question
    (see their docstrings); add_edge() also raises ValueError unless both of its
    nodes exist.
    """

    def __init__(self, engine: StorageEngine) -> None:
        self._e = engine
        for stmt in _SCHEMA.strip().split(";"):
            s = stmt.strip()
            if s:
                self._e.execute(s)
        self._e.commit()

    # ── Nodes ────────────────────────────────────────────────────────────────
    def add_node(self, label: str, properties: dict | None = None,
                 node_id: str | None = None) -> dict[str, Any]:
        """Add a node, or replace the label and properties of an existing `node_id`.

        Raises TypeError if `label` is not a str, `node_id` neither a str nor
        None, or `properties` neither a dict nor None: SQLite would store the
        first two as text, unlike what is returned here.
        """
        if not isinstance(label, str):
            raise TypeError(f"label must be a str, not {type(label).__name__}")
        if node_id is not None and not isinstance(node_id, str):
            raise TypeError(f"node_id must be a str or None, not {type(node_id).__name__}")
        if properties is not None and not isinstance(properties, dict):
            raise TypeError(f"properties must be a dict or None, not {type(properties).__name__}")
        nid = node_id or str(uuid.uuid4())
        props = properties or {}
        self._e.execute(
            # An upsert keeps the rowid; INSERT OR REPLACE gave an updated node a new
            # one, moving it to the end of find_nodes() and breaking paging.
            "INSERT INTO _graph_nodes (node_id, label, properties) VALUES (?, ?, ?) "
            "ON CONFLICT(node_id) DO UPDATE SET label = excluded.label, "
            "properties = excluded.properties",
            (nid, label, json.dumps(props)),
        )
        self._e.commit()
        return {"id": nid, "label": label, "properties": props}

    def get_node(self, node_id: str) -> dict[str, Any] | None:
        row = self._e.fetchone(
            "SELECT * FROM _graph_nodes WHERE node_id = ?", (node_id,)
        )
        if row is None:
            return None
        return {"id": row["node_id"], "label": row["label"],
                "properties": json.loads(row["properties"])}

    def find_nodes(
        self, label: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Return up to `limit` nodes, skipping the first `offset`, in insertion order.

        With a `label`, only nodes carrying exactly that label. The empty string
        is a label like any other: ``find_nodes(label="")`` returns only the
        nodes whose label is empty, while ``label=None`` (the default) returns
        nodes of any label.

        Raises ValueError unless `limit` is at least 1 and `offset` at least 0,
        both at most MAX_SQLITE_INT (edb.core.paging), TypeError if either is
        not an int or is a bool, and TypeError if `label` is neither a str nor
        None.
        """
        # Checked here, not only by the route (eDB#206): SQLite reads a negative
        # LIMIT as "no limit", ignores a negative OFFSET, and cannot bind a value
        # past its 64-bit range.
        check_page_arg("limit", limit, 1)
        check_page_arg("offset", offset)
        # Without this, a non-str label is bound to the query and simply matches
        # nothing, so a type mistake reads as "no such nodes" -- the class
        # contract is to raise rather than answer a different question.
        if label is not None and not isinstance(label, str):
            raise TypeError(f"label must be a str or None, not {type(label).__name__}")
        # ORDER BY rowid is insertion order (add_node keeps the rowid on update),
        # so consecutive pages neither overlap nor skip nodes unless a node is
        # deleted between requests.
        if label is not None:
            rows = self._e.fetchall(
                "SELECT * FROM _graph_nodes WHERE label = ? ORDER BY rowid LIMIT ? OFFSET ?",
                (label, limit, offset),
            )
        else:
            rows = self._e.fetchall(
                "SELECT * FROM _graph_nodes ORDER BY rowid LIMIT ? OFFSET ?", (limit, offset)
            )
        return [{"id": r["node_id"], "label": r["label"],
                 "properties": json.loads(r["properties"])} for r in rows]

    def _node_exists(self, node_id: str) -> bool:
        row = self._e.fetchone("SELECT 1 FROM _graph_nodes WHERE node_id = ?", (node_id,))
        return row is not None

    def delete_node(self, node_id: str) -> bool:
        """Delete a node and every edge that starts or ends at it.

        Both deletes are one transaction, so an add_edge() on another
        connection cannot land between them and leave an edge to the deleted
        node (eDB#312): it waits for the write lock, up to the engine's busy
        timeout (5 s), and then finds the node gone. If the delete holds the
        lock longer than that, the add_edge() fails with sqlite3's "database is
        locked" instead. Inside Database.transaction() they are part of the
        caller's transaction. Returns True if the node existed.
        """
        if self._e.conn.in_transaction:
            return self._delete_node(node_id)
        try:
            # Inside the try, so an interrupt just after BEGIN still rolls back.
            self._e.execute("BEGIN IMMEDIATE")
            deleted = self._delete_node(node_id)
            self._e.execute("COMMIT")
        except BaseException:
            # BaseException, so an interrupt does not leave the connection in
            # the transaction (eDB#267).
            self._e.rollback()
            raise
        return deleted

    def _delete_node(self, node_id: str) -> bool:
        self._e.execute(
            "DELETE FROM _graph_edges WHERE src = ? OR dst = ?", (node_id, node_id)
        )
        cur = self._e.execute(
            "DELETE FROM _graph_nodes WHERE node_id = ?", (node_id,)
        )
        return cur.rowcount > 0

    # ── Edges ────────────────────────────────────────────────────────────────
    def add_edge(self, src: str, dst: str, relationship: str,
                 properties: dict | None = None, weight: float = 1.0) -> dict[str, Any]:
        """Add a directed edge from node ``src`` to node ``dst`` and return it.

        Both nodes must exist (eDB#312). The check and the insert are one
        statement, and delete_node() deletes a node and its edges in one
        transaction, so a node deleted at the same time cannot be left with an
        edge.

        Args:
            src: The id of the node the edge starts at.
            dst: The id of the node the edge ends at.
            relationship: The edge's type, such as ``"KNOWS"``.
            properties: The edge's properties; ``{}`` if None.
            weight: The edge's weight.

        Returns:
            The edge as a dict with ``id``, ``source_id``, ``target_id``,
            ``relationship``, ``properties`` and ``weight``.

        Raises:
            TypeError: ``src`` or ``dst`` is not a str.
            ValueError: ``src`` or ``dst`` is not an existing node. Nothing is
                written.

        Example::

            a = g.add_node("Person")["id"]
            b = g.add_node("Person")["id"]
            g.add_edge(a, b, "KNOWS")          # {"id": ..., "source_id": a, ...}
            g.add_edge(a, "nobody", "KNOWS")   # ValueError: target node 'nobody' does not exist
        """
        for name, value in (("src", src), ("dst", dst)):
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a str, not {type(value).__name__}")
        eid = str(uuid.uuid4())
        props = properties or {}
        cur = self._e.execute(
            "INSERT INTO _graph_edges (edge_id, src, dst, relationship, properties, weight) "
            "SELECT ?, ?, ?, ?, ?, ? "
            "WHERE EXISTS (SELECT 1 FROM _graph_nodes WHERE node_id = ?) "
            "AND EXISTS (SELECT 1 FROM _graph_nodes WHERE node_id = ?)",
            (eid, src, dst, relationship, json.dumps(props), weight, src, dst),
        )
        if cur.rowcount == 0:
            missing = [
                f"{end} node {node_id!r}"
                for end, node_id in (("source", src), ("target", dst))
                if not self._node_exists(node_id)
            ]
            if not missing:  # created between the insert and this check
                missing = [f"source node {src!r} or target node {dst!r}"]
            verb = "do" if len(missing) > 1 else "does"
            raise ValueError(f"{' and '.join(missing)} {verb} not exist")
        self._e.commit()
        return {"id": eid, "source_id": src, "target_id": dst,
                "relationship": relationship, "properties": props, "weight": weight}

    def get_edges(
        self,
        node_id: str,
        direction: Literal["out", "in", "both"] = "both",
        relationship: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return the edges leaving ("out"), entering ("in") or touching ("both") a node.

        With a `relationship`, only edges of that type. Raises ValueError for any
        other `direction`. The default is "both", as for
        GET /graph/nodes/{node_id}/edges (eDB#286; it was "out").
        """
        if direction == "out":
            query = "SELECT * FROM _graph_edges WHERE src = ?"
            params: tuple[Any, ...] = (node_id,)
        elif direction == "in":
            query = "SELECT * FROM _graph_edges WHERE dst = ?"
            params = (node_id,)
        elif direction == "both":
            query = "SELECT * FROM _graph_edges WHERE (src = ? OR dst = ?)"
            params = (node_id, node_id)
        else:
            # Any other value used to fall through to "both" and answer a
            # different question than the caller asked (eDB#206).
            raise ValueError(f"direction must be 'out', 'in' or 'both', not {direction!r}")
        if relationship is not None:
            query += " AND relationship = ?"
            params = (*params, relationship)
        rows = self._e.fetchall(query, params)
        return [{"id": r["edge_id"], "source_id": r["src"], "target_id": r["dst"],
                 "relationship": r["relationship"],
                 "properties": json.loads(r["properties"]),
                 "weight": r["weight"]} for r in rows]

    def delete_edge(self, edge_id: str) -> bool:
        cur = self._e.execute(
            "DELETE FROM _graph_edges WHERE edge_id = ?", (edge_id,)
        )
        self._e.commit()
        return cur.rowcount > 0

    # ── Traversal ────────────────────────────────────────────────────────────
    def traverse(self, start: str, relationship: str | None = None,
                 depth: int = 1) -> list[dict[str, Any]]:
        """BFS traversal returning node dicts up to `depth` hops.

        When *relationship* is given, only edges with that relationship
        are followed. `depth` is an int of at least 1, default 1, as for
        POST /graph/traverse (eDB#286; the default was 10, and 0 or a negative
        depth returned the start node alone). Raises ValueError for a depth
        below 1 and TypeError for one that is not an int.
        """
        # Not check_page_arg(): its upper bound is SQLite's integer limit,
        # which means nothing for a hop count.
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise TypeError(f"depth must be an int, not {type(depth).__name__}")
        if depth < 1:
            raise ValueError(f"depth must be at least 1, not {depth}")
        visited: dict[str, int] = {start: 0}
        queue = [start]
        result = []
        node = self.get_node(start)
        if node:
            result.append(node)
        while queue:
            next_q = []
            for nid in queue:
                current_depth = visited[nid]
                if current_depth >= depth:
                    continue
                if relationship is not None:
                    rows = self._e.fetchall(
                        "SELECT dst FROM _graph_edges WHERE src = ? AND relationship = ?",
                        (nid, relationship),
                    )
                else:
                    rows = self._e.fetchall(
                        "SELECT dst FROM _graph_edges WHERE src = ?", (nid,)
                    )
                for row in rows:
                    nb = row["dst"]
                    if nb not in visited:
                        visited[nb] = current_depth + 1
                        nb_node = self.get_node(nb)
                        if nb_node:
                            result.append(nb_node)
                        next_q.append(nb)
            queue = next_q
        return result

    def shortest_path(self, src: str, dst: str) -> list[str] | None:
        """BFS shortest path. Returns None if no path exists.

        Also None if ``src`` or ``dst`` is not an existing node, even when they
        are the same id (eDB#312).
        """
        if not (self._node_exists(src) and self._node_exists(dst)):
            return None
        if src == dst:
            return [src]
        visited: dict[str, str | None] = {src: None}
        queue = [src]
        found = False
        while queue and not found:
            node = queue.pop(0)
            rows = self._e.fetchall(
                "SELECT dst FROM _graph_edges WHERE src = ?", (node,)
            )
            for row in rows:
                nb = row["dst"]
                if nb not in visited:
                    visited[nb] = node
                    if nb == dst:
                        found = True
                        break
                    queue.append(nb)
        if not found:
            return None
        # Reconstruct path
        path: list[str] = []
        cur: str | None = dst
        while cur is not None:
            path.append(cur)
            cur = visited[cur]
        path.reverse()
        return path

    def node_count(self) -> int:
        row = self._e.fetchone("SELECT COUNT(*) FROM _graph_nodes")
        # COUNT(*) always returns exactly one row, but fetchone() is typed
        # Row | None; guard so both mypy and a closed DB stay honest.
        return int(row[0]) if row is not None else 0

    def edge_count(self) -> int:
        row = self._e.fetchone("SELECT COUNT(*) FROM _graph_edges")
        return int(row[0]) if row is not None else 0

