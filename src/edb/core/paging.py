"""Bounds on the limit and offset that page through stored records.

Kept here, below both the API and the query layer, so each can apply the same
bounds without importing the other (eDB#280), as json_limits.py does for the
JSON checks. The bounds are plain numbers, so the core does not depend on a
validation library; each layer builds its own validated types from them.

The module also holds MAX_SQLITE_INT, the largest value SQLite can bind as an
INTEGER, and check_page_arg(), the limit/offset check shared by the key-value,
graph and relational stores and the audit log (eDB#285).
"""

from __future__ import annotations

# The largest value SQLite can bind as an INTEGER; a larger one raises
# OverflowError while binding. One definition for the stores, the audit log and
# the API (eDB#285).
MAX_SQLITE_INT = 2**63 - 1

# Paging bounds shared by every route that takes limit/offset (eDB#216) and by
# the query layer (eDB#280). A negative LIMIT means "no limit" to SQLite and a
# value past its 64-bit range raises OverflowError, so both ends are bounded;
# MAX_PAGE_LIMIT is the most rows one request returns.
MAX_PAGE_LIMIT = 1000
MAX_PAGE_OFFSET = MAX_SQLITE_INT


def check_page_arg(name: str, value: object, minimum: int = 0) -> None:
    """Raise unless ``value`` is an int SQLite can take as a LIMIT or OFFSET.

    The stores' own check, shared (eDB#285): only a real int is accepted, since
    a bool is an int subclass and SQLite would convert a str or a float ("-1"
    and -1.0 both mean "no limit", 2.0 reads as 2, 1.5 fails with "datatype
    mismatch"). The range is ``minimum`` to MAX_SQLITE_INT.

    Args:
        name: The argument's name, used in the error message.
        value: The value to check.
        minimum: The smallest value allowed: 1 for a limit that must return
            rows, 0 for an offset.

    Returns:
        None; the check only raises.

    Raises:
        TypeError: ``value`` is not an int, or is a bool.
        ValueError: ``value`` is outside ``minimum`` to MAX_SQLITE_INT.

    Example::

        check_page_arg("limit", 50, 1)     # passes
        check_page_arg("offset", -1)       # ValueError: offset must be between 0 and ...
        check_page_arg("limit", True, 1)   # TypeError: limit must be an int, not bool
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, not {type(value).__name__}")
    if not minimum <= value <= MAX_SQLITE_INT:
        raise ValueError(f"{name} must be between {minimum} and {MAX_SQLITE_INT}, not {value}")
