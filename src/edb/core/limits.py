"""The largest value SQLite can bind, and the limit/offset check for it.

Kept here, below both the API and the query layer, so each can apply the same
bound and the same check without importing the other (eDB#285), as
json_limits.py does for the JSON checks and paging.py does for the route
bounds. One definition: the stores, the audit log and the API all take the
bound from here, so a request the route accepts cannot be refused by a store
with a 500 because one copy of the number drifted.
"""

from __future__ import annotations

# The largest value SQLite can bind as an INTEGER; a larger limit or offset
# would raise OverflowError while binding.
MAX_SQLITE_INT = 2**63 - 1


def check_page_arg(name: str, value: object, minimum: int = 0) -> None:
    """Raise unless `value` is an int SQLite can take as LIMIT or OFFSET.

    `minimum` is the smallest value the caller accepts: 0 for an offset and
    for a limit that may be 0, 1 for a limit that must return at least one row
    (select(), get_logs(), find_nodes()). A limit of None is the caller's own
    "no limit" and is never passed here.
    """
    # Only a real int is accepted: a float or a bool (an int subclass) in range
    # used to pass the range check, and SQLite read 2.0 as 2 and True as 1, or
    # failed on 1.5 with "datatype mismatch".
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, not {type(value).__name__}")
    if not minimum <= value <= MAX_SQLITE_INT:
        raise ValueError(f"{name} must be between {minimum} and {MAX_SQLITE_INT}, not {value}")
