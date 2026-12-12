"""Key-Value store API routes for eDB."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.api.validation import FiniteJSON, PageLimit, PageOffset
from edb.auth.models import Permission
from edb.core.json_limits import check_json_value

router = APIRouter()

# GET /kv/keys lists keys, so an entry with this key could be written and
# deleted over HTTP but never read back (eDB#316).
RESERVED_KEY = "keys"


class KVSetRequest(BaseModel):
    value: FiniteJSON
    # Seconds, with the same rule as the query DSL (KVQuery.ttl): a zero or
    # negative TTL would store a key that is already expired, so it must be
    # positive and finite. Strict, as KVQuery.ttl is too (eDB#305), so true and
    # "5" are refused rather than converted (eDB#303); a JSON integer such as 5
    # is still a valid float.
    ttl: float | None = Field(default=None, gt=0, allow_inf_nan=False, strict=True)


@router.get("/keys")
def list_keys(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
    prefix: str | None = None,
    limit: PageLimit = 100,
    # With limit capped at MAX_PAGE_LIMIT, offset is how a client pages through
    # every key (eDB#260), in key order. Each page reads the store as it is then,
    # so keys written or expired between pages can shift the later ones.
    offset: PageOffset = 0,
    # The last key of the previous page: only keys after it are listed, so a
    # walk with `after` instead of `offset` never repeats a key and its pages do
    # not shift when others are written or expire, and each page costs the same
    # (eDB#281). It is not a snapshot: a key that expires before its page is
    # read is not listed.
    after: str | None = None,
) -> dict[str, Any]:
    """List keys in key order, optionally filtered by prefix, one page at a time.

    Page with ``after`` (the last key of the previous page) to walk every key
    once; ``offset`` also works but can shift when keys change between pages.
    ``truncated`` says whether more keys follow this page, and ``next_after``
    is the ``after`` for the next one (null on the last page), so a walk ends
    without asking for an empty page.
    """
    # One more key than the page, so the response can say whether the page is
    # the last one, as the kv list query does (eDB#280).
    keys = state.database.kv.list_keys(prefix or "", limit + 1, offset, after)
    page = keys[:limit]
    truncated = len(keys) > limit
    return {"keys": page, "truncated": truncated, "next_after": page[-1] if truncated else None}


@router.get("/{key:path}")
def get_value(
    key: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    """Get a value by key."""
    try:
        value = state.database.kv.get(key)
    except RecursionError as e:
        # Nested too deep for json.loads() to read at all, so there is no value to check.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="stored value cannot be returned as JSON: nested too deep to read",
        ) from e
    if value is None and not state.database.kv.exists(key):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Key not found")
    # A value stored outside the API's limits (a NaN, or nesting past 100 levels)
    # is answered with this error, not with a null or an opaque 500 (eDB#241).
    try:
        check_json_value(value)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"stored value cannot be returned as JSON: {e}",
        ) from e
    return {"key": key, "value": value}


@router.put("/{key:path}")
def set_value(
    key: str,
    request: KVSetRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Set a key-value pair. The key ``keys`` is reserved (see RESERVED_KEY)."""
    if key == RESERVED_KEY:
        raise HTTPException(
            # 409, not 422: the name collides with a route that owns it, and a
            # 422 from this route would read as a request-validation error,
            # whose detail is pydantic's list of errors.
            status_code=status.HTTP_409_CONFLICT,
            detail=f"The key '{RESERVED_KEY}' is reserved: GET /kv/{RESERVED_KEY} lists keys",
        )
    entry = state.database.kv.set(key, request.value, request.ttl)
    state.log_audit(
        event_type="query",
        action="kv_set",
        user_id=user.get("sub"),
        details={"key": key},
    )
    return cast(dict[str, Any], entry.model_dump(mode="json"))


@router.delete("/{key:path}")
def delete_key(
    key: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_DELETE))],
) -> dict[str, bool]:
    """Delete a key."""
    deleted = state.database.kv.delete(key)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Key not found")
    state.log_audit(
        event_type="query",
        action="kv_delete",
        user_id=user.get("sub"),
        details={"key": key},
    )
    return {"deleted": True}
