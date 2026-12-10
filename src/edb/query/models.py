"""Query models for eDB's JSON-based query DSL."""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field

from edb.core.json_limits import check_json_value
from edb.core.paging import MAX_PAGE_LIMIT, MAX_PAGE_OFFSET

# The values a query writes get the same checks as the API request bodies
# (eDB#241): without them a NaN, or a value nested past MAX_JSON_DEPTH, was
# stored and then failed every response that tried to return it.
_StoredValue = Annotated[Any, AfterValidator(check_json_value)]
_StoredObject = Annotated[dict[str, Any], AfterValidator(check_json_value)]


def _json_encodable(value: Any) -> Any:
    """Return `value` unchanged, or raise ValueError if json.dumps() refuses it.

    The document and key-value stores store a value as JSON, so a value only a
    Python caller can pass (a set, an object) made the store raise TypeError
    from json.dumps(). The planner reports only a store's query errors since
    eDB#367, so that became an exception instead of a refused query; it is
    refused here, with the other unstorable values. Not for SQL row data,
    where bytes (for a BLOB column) are valid and are not JSON.
    """
    try:
        json.dumps(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"value is not JSON: {e}") from e
    return value


# Checked by check_json_value() first, so json.dumps() never meets a value
# nested deep enough to exceed the recursion limit.
_JsonValue = Annotated[_StoredValue, AfterValidator(_json_encodable)]
_JsonObject = Annotated[_StoredObject, AfterValidator(_json_encodable)]


class QueryType(StrEnum):
    """Type of query to execute."""

    SQL = "sql"
    DOCUMENT = "document"
    KV = "kv"


class SQLQuery(BaseModel):
    """A SQL-style query."""

    type: QueryType = QueryType.SQL
    action: str  # select, insert, update, delete, raw, count, ...
    table: str
    columns: list[str] | None = None
    data: _StoredObject | None = None
    where: dict[str, Any] | None = None
    order_by: str | None = None
    # One page for "select", with the range and defaults of KVQuery's "list"
    # and the GET routes (eDB#298): without a limit, eBot's "show all <table>"
    # returned every row. Strict ints, as the store requires.
    limit: int = Field(default=100, ge=1, le=MAX_PAGE_LIMIT, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_PAGE_OFFSET, strict=True)
    raw_sql: str | None = None
    params: list[Any] | None = None


class DocumentQuery(BaseModel):
    """A document store query."""

    type: QueryType = QueryType.DOCUMENT
    action: str  # find, insert, update, delete, count
    collection: str
    data: _JsonObject | None = None
    filter: dict[str, Any] | None = None
    doc_id: str | None = None
    merge: bool = True
    # One page for "find", with the range and defaults of KVQuery's "list"
    # and the GET routes (eDB#298): without a limit, eBot's "find <collection>
    # where ..." returned every document. Strict ints, as the store requires.
    limit: int = Field(default=100, ge=1, le=MAX_PAGE_LIMIT, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_PAGE_OFFSET, strict=True)


class KVQuery(BaseModel):
    """A key-value store query."""

    type: QueryType = QueryType.KV
    action: str  # get, set, delete, list, exists
    key: str | None = None
    value: _JsonValue = None
    # Seconds, as KeyValueStore.set() accepts. A zero, negative or non-finite TTL
    # gives an expires_at that is already past (the write is silently lost) or
    # never reached (the key never expires), so only positive finite values pass.
    # Strict, as KVSetRequest.ttl on PUT /kv/{key}: true and "5" are refused
    # rather than converted to a 1- or 5-second TTL (eDB#305); a JSON integer
    # such as 5 is still a valid float.
    ttl: float | None = Field(default=None, gt=0, allow_inf_nan=False, strict=True)
    prefix: str | None = None
    # One page of keys for "list", with the range and defaults of GET /kv/keys
    # (eDB#280): without a limit, eBot's "list keys" returned every key in one
    # response. The rule-based translator sets neither field, so it gets the
    # first 100. Strict: an int only, as KeyValueStore.list_keys() requires; a
    # bool, 1.0 or "50" would otherwise be converted before the store's own
    # check could refuse it.
    limit: int = Field(default=100, ge=1, le=MAX_PAGE_LIMIT, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_PAGE_OFFSET, strict=True)


class UnifiedQuery(BaseModel):
    """A unified query that wraps all query types."""

    type: QueryType
    sql: SQLQuery | None = None
    document: DocumentQuery | None = None
    kv: KVQuery | None = None


class UnifiedQueryResult(BaseModel):
    """Unified result from any query type."""

    success: bool = True
    query_type: QueryType
    data: Any = None
    error: str | None = None
    row_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
