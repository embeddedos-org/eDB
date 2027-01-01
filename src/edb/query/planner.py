"""Query planner for eDB — routes parsed queries to the appropriate store."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from edb.core.database import Database
from edb.core.engine import StoredTextError
from edb.core.models import ColumnDefinition, ColumnType, TableSchema
from edb.query.models import (
    DocumentQuery,
    KVQuery,
    QueryType,
    SQLQuery,
    UnifiedQuery,
    UnifiedQueryResult,
)

# What a store raises when the query itself is at fault: SQLite refusing it
# (no such table or column, a constraint, bad raw SQL), a store's own check
# (a bad name, ORDER BY or value: ValueError), or an integer SQLite cannot
# hold (OverflowError, above 2**63 - 1). These are reported in the result.
# sqlite3.Error also covers a locked or failing database, which is not the
# query's fault; telling it apart would mean matching SQLite's messages. Stored
# text that is not valid UTF-8 is told apart: it is a StoredTextError, raised.
_QUERY_ERRORS = (sqlite3.Error, ValueError, OverflowError)


def _column_definitions(columns: Any) -> list[ColumnDefinition]:
    """Build create_table's columns, or raise ValueError for a malformed one.

    They come from the query's free-form data, so a wrong shape is the query's
    fault: an entry that is not an object, a missing or unknown field, a name
    that is not a string or an unknown col_type. Each used to surface as a
    TypeError or KeyError from deep in the store (eDB#367).
    """
    if not isinstance(columns, list):
        raise ValueError("create_table 'columns' must be a list of column objects")
    defs = []
    for col in columns:
        try:
            if not isinstance(col, dict):
                raise TypeError("a column must be an object")
            definition = ColumnDefinition(**col)
            if not isinstance(definition.name, str):
                raise TypeError("name must be a string")
            definition.col_type = ColumnType(definition.col_type)
        except (TypeError, ValueError) as e:
            raise ValueError(f"Invalid column definition {col!r}: {e}") from e
        defs.append(definition)
    return defs


def _page(limit: int, offset: int, fetched: int) -> dict[str, Any]:
    """The page metadata of a paged result, given how many rows were fetched.

    The store is asked for limit + 1 rows, so more than limit means the page
    is not the last one.
    """
    return {"limit": limit, "offset": offset, "truncated": fetched > limit}


class QueryPlanner:
    """Routes parsed queries to the correct store and executes them."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def execute(self, query: UnifiedQuery) -> UnifiedQueryResult:
        """Execute a unified query and return the result.

        A query the store refuses (see _QUERY_ERRORS) is reported in the
        result, with success False and the store's message in error. Any other
        exception is raised: it is a bug, not a fault in the query, and
        reporting it as one let POST /ebot/query answer it as the client's
        error, a 400, with the exception's text (eDB#367).
        """
        try:
            if query.type == QueryType.SQL and query.sql:
                return self._execute_sql(query.sql)
            elif query.type == QueryType.DOCUMENT and query.document:
                return self._execute_document(query.document)
            elif query.type == QueryType.KV and query.kv:
                return self._execute_kv(query.kv)
            else:
                return UnifiedQueryResult(
                    success=False,
                    query_type=query.type,
                    error="Invalid query: missing type-specific query data",
                )
        except (json.JSONDecodeError, StoredTextError):
            # A ValueError and an sqlite3.Error, but never the query's: client
            # values are checked before they are stored, so stored data that is
            # not JSON or not UTF-8 is damage in the database, a server fault
            # (eDB#367, eDB#406).
            raise
        except _QUERY_ERRORS as e:
            return UnifiedQueryResult(
                success=False,
                query_type=query.type,
                error=str(e),
            )

    def _execute_sql(self, q: SQLQuery) -> UnifiedQueryResult:
        store = self._db.sql

        if q.action == "select":
            # RelationalStore returns a QueryResult, not a bare row list.
            # Subscripting it raised "'QueryResult' object is not subscriptable",
            # which execute() swallowed into success=False for every SQL select.
            # One more row than the page, so the result can say whether the
            # page is the last one, as "kv list" does (eDB#298).
            result = store.select(
                table=q.table,
                columns=q.columns,
                where=q.where,
                order_by=q.order_by,
                limit=q.limit + 1,
                offset=q.offset,
            )
            rows = result.rows[: q.limit]
            columns = result.columns or (list(rows[0].keys()) if rows else [])
            return UnifiedQueryResult(
                query_type=QueryType.SQL,
                data=rows,
                row_count=len(rows),
                metadata={"columns": columns, **_page(q.limit, q.offset, len(result.rows))},
            )

        elif q.action == "insert":
            if not q.data:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.SQL,
                    error="Insert requires 'data'",
                )
            insert_result = store.insert(q.table, q.data)
            return UnifiedQueryResult(
                query_type=QueryType.SQL,
                data={"last_row_id": insert_result.last_row_id},
                row_count=insert_result.affected_rows,
            )

        elif q.action == "update":
            if not q.data or not q.where:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.SQL,
                    error="Update requires 'data' and 'where'",
                )
            update_result = store.update(q.table, q.data, q.where)
            return UnifiedQueryResult(
                query_type=QueryType.SQL,
                row_count=update_result.affected_rows,
            )

        elif q.action == "delete":
            if not q.where:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.SQL,
                    error="Delete requires 'where'",
                )
            delete_result = store.delete(q.table, q.where)
            return UnifiedQueryResult(
                query_type=QueryType.SQL,
                row_count=delete_result.affected_rows,
            )

        elif q.action == "raw":
            if not q.raw_sql:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.SQL,
                    error="Raw query requires 'raw_sql'",
                )
            params = tuple(q.params) if q.params else ()
            result = store.execute_raw(q.raw_sql, params)
            return UnifiedQueryResult(
                query_type=QueryType.SQL,
                # A statement with columns returns rows, even when there are none.
                data=result.rows if result.columns else None,
                # sqlite3 reports rowcount -1 for SELECT and DDL; that is "no rows", not a count.
                row_count=result.row_count or max(result.affected_rows, 0),
                metadata={"columns": result.columns},
            )

        elif q.action == "create_table":
            if not q.data or "columns" not in q.data:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.SQL,
                    error="create_table requires 'data' with 'columns' list",
                )
            # `columns` is already bound as list[str] earlier in this
            # function (line 61), so build the ColumnDefinitions under a
            # fresh name instead of reusing it.
            col_defs = _column_definitions(q.data["columns"])
            schema = TableSchema(name=q.table, columns=col_defs)
            store.create_table(schema)
            return UnifiedQueryResult(query_type=QueryType.SQL, data={"table_created": q.table})

        elif q.action == "drop_table":
            store.drop_table(q.table)
            return UnifiedQueryResult(query_type=QueryType.SQL, data={"table_dropped": q.table})

        elif q.action == "count":
            # The same shape as a document or key-value count (eDB#384): the
            # count in data["count"] and in row_count, whichever store answered.
            n = store.count(q.table, q.where)
            return UnifiedQueryResult(query_type=QueryType.SQL, data={"count": n}, row_count=n)

        return UnifiedQueryResult(
            success=False, query_type=QueryType.SQL, error=f"Unknown SQL action: {q.action}"
        )

    def _execute_document(self, q: DocumentQuery) -> UnifiedQueryResult:
        store = self._db.docs

        # find and count read only 'filter': with a doc_id they answered with
        # every document in the collection.
        if q.action in ("find", "count") and q.doc_id:
            return UnifiedQueryResult(
                success=False,
                query_type=QueryType.DOCUMENT,
                error=f"{q.action} does not take 'doc_id'; use find_by_id",
            )

        if q.action == "find":
            # One more document than the page, as for "select" (eDB#298).
            found = store.find(
                collection=q.collection,
                filter_dict=q.filter,
                limit=q.limit + 1,
                offset=q.offset,
            )
            docs = found[: q.limit]
            return UnifiedQueryResult(
                query_type=QueryType.DOCUMENT,
                data=[d.model_dump(mode="json") for d in docs],
                row_count=len(docs),
                metadata=_page(q.limit, q.offset, len(found)),
            )

        elif q.action == "find_by_id":
            if not q.doc_id:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.DOCUMENT,
                    error="find_by_id requires 'doc_id'",
                )
            doc = store.find_by_id(q.collection, q.doc_id)
            if doc:
                return UnifiedQueryResult(
                    query_type=QueryType.DOCUMENT,
                    data=doc.model_dump(mode="json"),
                    row_count=1,
                )
            return UnifiedQueryResult(query_type=QueryType.DOCUMENT, data=None, row_count=0)

        elif q.action == "insert":
            if not q.data:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.DOCUMENT,
                    error="Insert requires 'data'",
                )
            doc = store.insert(q.collection, q.data, q.doc_id)
            return UnifiedQueryResult(
                query_type=QueryType.DOCUMENT,
                data=doc.model_dump(mode="json"),
                row_count=1,
            )

        elif q.action == "update":
            if not q.doc_id or not q.data:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.DOCUMENT,
                    error="Update requires 'doc_id' and 'data'",
                )
            doc = store.update(q.collection, q.doc_id, q.data, q.merge)
            if doc:
                return UnifiedQueryResult(
                    query_type=QueryType.DOCUMENT,
                    data=doc.model_dump(mode="json"),
                    row_count=1,
                )
            return UnifiedQueryResult(
                success=False, query_type=QueryType.DOCUMENT, error="Document not found"
            )

        elif q.action == "delete":
            if not q.doc_id:
                return UnifiedQueryResult(
                    success=False,
                    query_type=QueryType.DOCUMENT,
                    error="Delete requires 'doc_id'",
                )
            deleted = store.delete(q.collection, q.doc_id)
            return UnifiedQueryResult(
                query_type=QueryType.DOCUMENT,
                data={"deleted": deleted},
                row_count=1 if deleted else 0,
            )

        elif q.action == "count":
            cnt = store.count(q.collection, q.filter)
            return UnifiedQueryResult(
                query_type=QueryType.DOCUMENT, data={"count": cnt}, row_count=cnt
            )

        elif q.action == "list_collections":
            collections = store.list_collections()
            return UnifiedQueryResult(
                query_type=QueryType.DOCUMENT,
                data=collections,
                row_count=len(collections),
            )

        return UnifiedQueryResult(
            success=False,
            query_type=QueryType.DOCUMENT,
            error=f"Unknown document action: {q.action}",
        )

    def _execute_kv(self, q: KVQuery) -> UnifiedQueryResult:
        store = self._db.kv

        if q.action == "get":
            if not q.key:
                return UnifiedQueryResult(
                    success=False, query_type=QueryType.KV, error="Get requires 'key'"
                )
            value = store.get(q.key)
            return UnifiedQueryResult(
                query_type=QueryType.KV,
                data=value,
                # A key can hold None (JSON null) and still exist; see #137.
                row_count=1 if value is not None or store.exists(q.key) else 0,
            )

        elif q.action == "set":
            if not q.key:
                return UnifiedQueryResult(
                    success=False, query_type=QueryType.KV, error="Set requires 'key'"
                )
            entry = store.set(q.key, q.value, q.ttl)
            return UnifiedQueryResult(
                query_type=QueryType.KV,
                data=entry.model_dump(mode="json"),
                row_count=1,
            )

        elif q.action == "delete":
            if not q.key:
                return UnifiedQueryResult(
                    success=False, query_type=QueryType.KV, error="Delete requires 'key'"
                )
            deleted = store.delete(q.key)
            return UnifiedQueryResult(
                query_type=QueryType.KV,
                data={"deleted": deleted},
                row_count=1 if deleted else 0,
            )

        elif q.action == "list":
            # One more key than the page, so the result can say whether the page
            # is the last one: eBot's "list keys" gets only the first page, and
            # without this a store of exactly 100 keys and one of 2,500 looked
            # the same (eDB#280).
            keys = store.list_keys(q.prefix or "", q.limit + 1, q.offset)
            page = keys[: q.limit]
            return UnifiedQueryResult(
                query_type=QueryType.KV,
                data=page,
                row_count=len(page),
                metadata=_page(q.limit, q.offset, len(keys)),
            )

        elif q.action == "exists":
            if not q.key:
                return UnifiedQueryResult(
                    success=False, query_type=QueryType.KV, error="Exists requires 'key'"
                )
            exists = store.exists(q.key)
            return UnifiedQueryResult(query_type=QueryType.KV, data={"exists": exists}, row_count=1)

        elif q.action == "count":
            cnt = store.count()
            return UnifiedQueryResult(query_type=QueryType.KV, data={"count": cnt}, row_count=cnt)

        return UnifiedQueryResult(
            success=False, query_type=QueryType.KV, error=f"Unknown KV action: {q.action}"
        )
