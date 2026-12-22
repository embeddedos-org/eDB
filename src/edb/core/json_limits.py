"""Limits on the JSON values eDB stores.

Kept here, below both the API and the query layer, so each can apply the same
checks without importing the other (eDB#241).
"""

from __future__ import annotations

import math
from typing import Any

# A value nested deeper than this is rejected (eDB#220): with 422 by the API, and
# with QueryParseError by QueryParser.parse() (eDB#241). Past about
# 300 levels FastAPI/Pydantic fails serializing the response, so the write
# succeeded and every response containing the value returned 500 — a value
# eDB could store but never return. 100 is far below the failure band and far
# above any value a client should be sending as one JSON document.
MAX_JSON_DEPTH = 100


def check_json_value(value: Any) -> Any:
    """Return `value` unchanged, or raise ValueError if eDB must not store it.

    Refused: NaN and infinities, nesting deeper than MAX_JSON_DEPTH, text that is
    not valid Unicode (half of a surrogate pair, as in "\\ud800"), and a dict key that is not a string, which json.dumps() would turn into one, so 1 and
    "1" would collide in the stored object (eDB#318).
    """
    return _check(value, storable_as_json=False)


def check_json_storable(value: Any) -> Any:
    """check_json_value(), and also refuse a value json.dumps() cannot store.

    For values stored as JSON text (documents, key-value values): a set or an
    object, which only a Python caller can pass, made the store's json.dumps()
    raise TypeError. Checked in the same walk, rather than by serializing the
    value an extra time (eDB#367 review). Not for SQL row data, where bytes (for
    a BLOB column) are valid and are not JSON.
    """
    return _check(value, storable_as_json=True)


# The types json.dumps() stores; bool is an int.
_JSON_SCALARS = (str, int, float, type(None))


def _check_text(text: str) -> None:
    """Refuse text UTF-8 cannot encode: it was stored, and then no response could carry it."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("text holds half of a surrogate pair, which is not valid Unicode") from None


def _check(value: Any, storable_as_json: bool) -> Any:
    # Python's JSON parser accepts NaN and Infinity, but they are not valid JSON.
    # Stored as-is, they were written to the database as invalid JSON and read
    # back as null, so a value containing one is rejected instead.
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
        if isinstance(item, str):
            _check_text(item)
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValueError(f"JSON object keys must be strings, not {key!r}")
                _check_text(key)
                stack.append((child, depth + 1))
        elif isinstance(item, (list, tuple)):
            # A tuple never comes from JSON, but a Python caller of the query layer
            # can pass one, and json.dumps() stores it as an array.
            stack.extend((v, depth + 1) for v in item)
        elif storable_as_json and not isinstance(item, _JSON_SCALARS):
            raise ValueError(f"value is not JSON: {type(item).__name__} is not a JSON type")
    return value
