"""Validators shared by the API request models."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, Field

from edb.core.json_limits import check_json_value
from edb.core.paging import MAX_PAGE_LIMIT, MAX_PAGE_OFFSET

# Any JSON value, with NaN and Infinity rejected at any depth.
FiniteJSON = Annotated[Any, AfterValidator(check_json_value)]

# A whole JSON object, validated as one value so the enclosing mapping counts
# toward the depth limit. Annotating the *values* of a mapping instead
# (dict[str, FiniteJSON]) restarts the count at 0 for each field and ignores
# the mapping holding them, so such a request could nest one level deeper than
# a bare FiniteJSON value before being rejected.
FiniteJSONObject = Annotated[dict[str, Any], AfterValidator(check_json_value)]

# Paging bounds shared by every route that takes limit/offset (eDB#216), from
# edb.core.paging, which the query layer uses too (eDB#280). Usable as a query
# parameter and as a model field.
PageLimit = Annotated[int, Field(ge=1, le=MAX_PAGE_LIMIT)]
PageOffset = Annotated[int, Field(ge=0, le=MAX_PAGE_OFFSET)]
