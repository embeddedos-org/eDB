"""Validators shared by the API request models."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator

from edb.core.json_limits import check_json_value
from edb.core.paging import MAX_PAGE_LIMIT, PageLimit, PageOffset

# The paging bounds shared by every route that takes limit/offset (eDB#216) live
# in edb.core.paging so the query layer can use them too (eDB#280); they are
# re-exported here so the routes keep importing them from this module.
__all__ = [
    "MAX_PAGE_LIMIT",
    "FiniteJSON",
    "FiniteJSONObject",
    "PageLimit",
    "PageOffset",
]

# Any JSON value, with NaN and Infinity rejected at any depth.
FiniteJSON = Annotated[Any, AfterValidator(check_json_value)]

# A whole JSON object, validated as one value so the enclosing mapping counts
# toward the depth limit. Annotating the *values* of a mapping instead
# (dict[str, FiniteJSON]) restarts the count at 0 for each field and ignores
# the mapping holding them, so such a request could nest one level deeper than
# a bare FiniteJSON value before being rejected.
FiniteJSONObject = Annotated[dict[str, Any], AfterValidator(check_json_value)]
