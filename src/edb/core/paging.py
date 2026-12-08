"""Bounds on the limit and offset that page through stored records.

Kept here, below both the API and the query layer, so each can apply the same
bounds without importing the other (eDB#280), as json_limits.py does for the
JSON checks. Plain numbers, so the core does not depend on a validation library;
each layer builds its own validated types from them.
"""

from __future__ import annotations

from edb.core.limits import MAX_SQLITE_INT

# Paging bounds shared by every route that takes limit/offset (eDB#216) and by
# the query layer (eDB#280). A negative LIMIT means "no limit" to SQLite and a
# value past its 64-bit range raises OverflowError, so both ends are bounded;
# MAX_PAGE_LIMIT is the most rows one request returns. The offset bound is the
# one definition in limits.py (eDB#285), not a second copy of the number.
MAX_PAGE_LIMIT = 1000
MAX_PAGE_OFFSET = MAX_SQLITE_INT
