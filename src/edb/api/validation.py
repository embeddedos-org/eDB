"""Validators shared by the API request models."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, Field

from edb.core.json_limits import check_json_value

# Any JSON value, with NaN and Infinity rejected at any depth.
FiniteJSON = Annotated[Any, AfterValidator(check_json_value)]

# A whole JSON object, validated as one value so the enclosing mapping counts
# toward the depth limit. Annotating the *values* of a mapping instead
# (dict[str, FiniteJSON]) restarts the count at 0 for each field and ignores
# the mapping holding them, so such a request could nest one level deeper than
# a bare FiniteJSON value before being rejected.
FiniteJSONObject = Annotated[dict[str, Any], AfterValidator(check_json_value)]

# Paging bounds shared by every route that takes limit/offset (eDB#216). A
# negative LIMIT means "no limit" to SQLite and a value past its 64-bit range
# raises OverflowError, so both ends are bounded; MAX_PAGE_LIMIT is the most
# rows one request returns. Usable as a query parameter and as a model field.
MAX_PAGE_LIMIT = 1000
PageLimit = Annotated[int, Field(ge=1, le=MAX_PAGE_LIMIT)]
PageOffset = Annotated[int, Field(ge=0, le=2**63 - 1)]
