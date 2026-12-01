"""Limits on the JSON values eDB stores.

Kept here, below both the API and the query layer, so each can apply the same
checks without importing the other (eDB#241).
"""

from __future__ import annotations

import math
from typing import Any

# A value nested deeper than this is rejected with 422 (eDB#220). Past about
# 300 levels FastAPI/Pydantic fails serializing the response, so the write
# succeeded and every response containing the value returned 500 — a value
# eDB could store but never return. 100 is far below the failure band and far
# above any value a client should be sending as one JSON document.
MAX_JSON_DEPTH = 100


def check_json_value(value: Any) -> Any:
    """Return `value` unchanged, or raise ValueError if eDB must not store it."""
    # Python's JSON parser accepts NaN and Infinity, but they are not valid JSON.
    # Stored as-is, they were written to the database as invalid JSON and read
    # back as null, so a request containing one is rejected with 422 instead.
    # Iterative, not recursive: a value nested ~1000 deep must not blow the
    # stack while being rejected. Depth counts enclosing containers; the root
    # is 0, so a value wrapped in 100 lists is accepted and 101 is rejected.
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise ValueError(
                f"JSON values nested more than {MAX_JSON_DEPTH} levels deep are not accepted"
            )
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("NaN and Infinity are not valid JSON numbers")
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return value
