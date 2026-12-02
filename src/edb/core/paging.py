"""Bounds on the limit and offset that page through stored records.

Kept here, below both the API and the query layer, so each can apply the same
bounds without importing the other (eDB#280), as json_limits.py does for the
JSON checks.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

# Paging bounds shared by every route that takes limit/offset (eDB#216) and by
# the query layer (eDB#280). A negative LIMIT means "no limit" to SQLite and a
# value past its 64-bit range raises OverflowError, so both ends are bounded;
# MAX_PAGE_LIMIT is the most rows one request returns. Usable as a query
# parameter and as a model field.
MAX_PAGE_LIMIT = 1000
PageLimit = Annotated[int, Field(ge=1, le=MAX_PAGE_LIMIT)]
PageOffset = Annotated[int, Field(ge=0, le=2**63 - 1)]
