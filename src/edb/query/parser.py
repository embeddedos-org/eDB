"""Query parser for eDB's JSON-based query DSL.

Parses incoming query dictionaries into typed query objects
that the planner can route to the correct store.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from edb.query.models import (
    DocumentQuery,
    KVQuery,
    QueryType,
    SQLQuery,
    UnifiedQuery,
)


class QueryParser:
    """Parses JSON/dict queries into typed query objects."""

    VALID_SQL_ACTIONS: ClassVar[set[str]] = {
        "select",
        "insert",
        "update",
        "delete",
        "raw",
        "create_table",
        "drop_table",
        "count",
    }
    VALID_DOC_ACTIONS: ClassVar[set[str]] = {
        "find",
        "find_by_id",
        "insert",
        "update",
        "delete",
        "count",
        "list_collections",
    }
    VALID_KV_ACTIONS: ClassVar[set[str]] = {"get", "set", "delete", "list", "exists", "count"}

    def parse(self, query_dict: dict[str, Any]) -> UnifiedQuery:
        """Parse a raw query dict into a UnifiedQuery.

        Expected format:
            {"type": "sql|document|kv", ...type-specific fields}
        """
        query_type = self._resolve_type(query_dict)

        # A field of the wrong type (e.g. "limit": "ten") fails the query model's
        # validation; report it as a parse error like every other bad query.
        # One parser per type. A type added to QueryType without a parser here
        # raises KeyError instead of being parsed as another type.
        parsers = {
            QueryType.SQL: self._parse_sql,
            QueryType.DOCUMENT: self._parse_document,
            QueryType.KV: self._parse_kv,
        }
        try:
            return parsers[query_type](query_dict)
        except ValidationError as e:
            raise QueryParseError(f"Invalid query fields: {e}") from e

    @staticmethod
    def _lower_str(q: dict[str, Any], field: str) -> str:
        """Return q[field] lower-cased, or raise QueryParseError if it is not a string."""
        value = q.get(field, "")
        if not isinstance(value, str):
            raise QueryParseError(f"'{field}' must be a string, got {type(value).__name__}")
        return value.lower()

    def _resolve_type(self, query_dict: dict[str, Any]) -> QueryType:
        raw_type = self._lower_str(query_dict, "type")
        type_map = {
            "sql": QueryType.SQL,
            "relational": QueryType.SQL,
            "document": QueryType.DOCUMENT,
            "doc": QueryType.DOCUMENT,
            "nosql": QueryType.DOCUMENT,
            "kv": QueryType.KV,
            "key_value": QueryType.KV,
            "keyvalue": QueryType.KV,
        }
        if raw_type not in type_map:
            raise QueryParseError(
                f"Invalid query type '{raw_type}'. Valid types: {', '.join(type_map.keys())}"
            )
        return type_map[raw_type]

    @staticmethod
    def _paging(q: dict[str, Any]) -> dict[str, Any]:
        """The query's limit and offset, leaving out any that is absent or null.

        A left-out field takes the model's default, the first 100 rows, keys or
        documents, as on the GET routes (eDB#280, eDB#298).
        """
        return {k: q[k] for k in ("limit", "offset") if q.get(k) is not None}

    @staticmethod
    def _check_fields(q: dict[str, Any], model: type[BaseModel]) -> None:
        """Refuse a field `model` lacks: "filter" on a table matched every row."""
        unknown = sorted(str(field) for field in q if field not in model.model_fields)
        if unknown:
            raise QueryParseError(
                f"Unknown field(s): {', '.join(unknown)}. Valid: {', '.join(model.model_fields)}"
            )

    def _parse_sql(self, q: dict[str, Any]) -> UnifiedQuery:
        self._check_fields(q, SQLQuery)
        action = self._lower_str(q, "action")
        if action not in self.VALID_SQL_ACTIONS:
            raise QueryParseError(f"Invalid SQL action '{action}'. Valid: {self.VALID_SQL_ACTIONS}")
        if action != "raw" and not q.get("table"):
            raise QueryParseError("SQL queries require a 'table' field")

        sql_query = SQLQuery(
            action=action,
            table=q.get("table", ""),
            columns=q.get("columns"),
            data=q.get("data"),
            where=q.get("where"),
            order_by=q.get("order_by"),
            raw_sql=q.get("raw_sql"),
            params=q.get("params"),
            **self._paging(q),
        )
        return UnifiedQuery(type=QueryType.SQL, sql=sql_query)

    def _parse_document(self, q: dict[str, Any]) -> UnifiedQuery:
        self._check_fields(q, DocumentQuery)
        action = self._lower_str(q, "action")
        if action not in self.VALID_DOC_ACTIONS:
            raise QueryParseError(
                f"Invalid document action '{action}'. Valid: {self.VALID_DOC_ACTIONS}"
            )
        if action != "list_collections" and not q.get("collection"):
            raise QueryParseError("Document queries require a 'collection' field")

        doc_query = DocumentQuery(
            action=action,
            collection=q.get("collection", ""),
            data=q.get("data"),
            filter=q.get("filter"),
            doc_id=q.get("doc_id"),
            merge=q.get("merge", True),
            **self._paging(q),
        )
        return UnifiedQuery(type=QueryType.DOCUMENT, document=doc_query)

    def _parse_kv(self, q: dict[str, Any]) -> UnifiedQuery:
        self._check_fields(q, KVQuery)
        action = self._lower_str(q, "action")
        if action not in self.VALID_KV_ACTIONS:
            raise QueryParseError(f"Invalid KV action '{action}'. Valid: {self.VALID_KV_ACTIONS}")
        # Checked here, not in the planner: KVQuery.value is None both for a
        # missing value and for null, which is a value like any other. A missing
        # key is left to the planner, which reports it for every action.
        if action == "set" and q.get("key") and "value" not in q:
            raise QueryParseError("KV 'set' requires a 'value' field")

        kv_query = KVQuery(
            action=action,
            key=q.get("key"),
            value=q.get("value"),
            ttl=q.get("ttl"),
            prefix=q.get("prefix"),
            **self._paging(q),
        )
        return UnifiedQuery(type=QueryType.KV, kv=kv_query)


class QueryParseError(Exception):
    """Raised when a query cannot be parsed."""
