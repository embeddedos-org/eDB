"""Validators shared by the API request models."""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from edb.core.json_limits import check_json_value
from edb.core.paging import MAX_PAGE_LIMIT, MAX_PAGE_OFFSET


class RequestBody(BaseModel):
    """Base of the store routes' request bodies: an unknown field is a 422.

    Ignored, a misspelt optional field changed what the request meant: "tll"
    stored a key that never expired, and "fliter" matched every document.
    """

    model_config = ConfigDict(extra="forbid")


# Any JSON value, with NaN and Infinity rejected at any depth.
FiniteJSON = Annotated[Any, AfterValidator(check_json_value)]

# A whole JSON object, validated as one value so the enclosing mapping counts
# toward the depth limit. Annotating the *values* of a mapping instead
# (dict[str, FiniteJSON]) restarts the count at 0 for each field and ignores
# the mapping holding them, so such a request could nest one level deeper than
# a bare FiniteJSON value before being rejected.
FiniteJSONObject = Annotated[dict[str, Any], AfterValidator(check_json_value)]

_WHOLE_NUMBER = re.compile(r"[-+]?[0-9]+")


def _whole_number_text(value: Any) -> Any:
    """Refuse text that is not a whole number, before it is read as an int.

    A query string is always text, and pydantic reads "1.0" (or "5.", "1e2") as
    an int, so ?limit=1.0 meant limit=1 (eDB#302). strict=True, which the JSON
    bodies use (eDB#299), would refuse ?limit=5 too, so the text itself is
    checked here: an optional sign and digits. A minus is allowed so a
    negative value still gets the range error below, and a plus because +5 is
    as plain an integer as 5. Anything that is not text
    is passed on unchanged, so model fields and defaults are not affected.
    """
    if isinstance(value, str) and not _WHOLE_NUMBER.fullmatch(value):
        raise ValueError("must be a whole number")
    return value


# Paging bounds shared by every route that takes limit/offset (eDB#216), from
# edb.core.paging, which the query layer uses too (eDB#280). PageLimit and
# PageOffset are for query parameters, which arrive as text.
PageLimit = Annotated[int, Field(ge=1, le=MAX_PAGE_LIMIT), BeforeValidator(_whole_number_text)]
PageOffset = Annotated[int, Field(ge=0, le=MAX_PAGE_OFFSET), BeforeValidator(_whole_number_text)]

# The same bounds for JSON bodies, which take a JSON integer only (eDB#299).
# Without the text check, so a string such as "2.0" gets the standard
# "valid integer" error rather than "must be a whole number".
BodyPageLimit = Annotated[int, Field(ge=1, le=MAX_PAGE_LIMIT, strict=True)]
BodyPageOffset = Annotated[int, Field(ge=0, le=MAX_PAGE_OFFSET, strict=True)]
