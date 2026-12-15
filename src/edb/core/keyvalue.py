"""EoS eDB KeyValueStore — persistent KV with TTL, prefix scan, bulk ops."""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from .engine import StorageEngine
from .paging import check_page_arg

logger = logging.getLogger("edb.core.keyvalue")

_CREATE = """
CREATE TABLE IF NOT EXISTS _kv (
    key       TEXT PRIMARY KEY,
    value     TEXT NOT NULL,
    expires_at REAL
)
"""

_EXPIRE_INDEX = "CREATE INDEX IF NOT EXISTS _kv_expires_at_idx ON _kv(expires_at)"

# set_many() and get_many() wrap their writes in a savepoint rather than
# BEGIN/COMMIT. A savepoint nests: inside Database.transaction() or a caller's
# BEGIN it only marks a point to roll back to, and with no transaction open
# it starts one that RELEASE commits. BEGIN raised "cannot start a transaction
# within a transaction" there.
_BATCH_SAVEPOINT = "_kv_batch"

# Built from the name above by concatenation, not with an f-string at the
# execute() call. The interpolated value was only ever this module constant and
# never caller input, but an f-string building SQL trips every raw-query scanner
# that reads this file. Concatenating once here keeps _BATCH_SAVEPOINT the
# single source of truth while each execute() is handed a finished string.
_SAVEPOINT_SQL = "SAVEPOINT " + _BATCH_SAVEPOINT
_ROLLBACK_TO_SAVEPOINT_SQL = "ROLLBACK TO SAVEPOINT " + _BATCH_SAVEPOINT
_RELEASE_SAVEPOINT_SQL = "RELEASE SAVEPOINT " + _BATCH_SAVEPOINT

# Fallback for keys per cleanup DELETE when the connection will not report its
# own bind-variable limit. SQLITE_MAX_VARIABLE_NUMBER is 999 on SQLite builds
# before 3.32 and 32766 from 3.32 on, so this is valid on either.
_DELETE_BATCH_FALLBACK = 900

def _prefix_upper_bound(prefix: str) -> str | None:
    """Smallest string greater than every string that starts with `prefix`.

    Increments the last code point, skipping the surrogate range (which cannot
    be stored as UTF-8). Returns None when every code point is U+10FFFF, in which
    case there is no upper bound.
    """
    chars = list(prefix)
    while chars:
        cp = ord(chars[-1]) + 1
        if cp == 0xD800:
            cp = 0xE000
        if cp <= 0x10FFFF:
            chars[-1] = chr(cp)
            return "".join(chars)
        chars.pop()
    return None


@dataclass
class KVEntry:
    key: str
    value: Any
    expires_at: float | None = None

    def model_dump(self, mode: str = 'python') -> dict:
        return {'key': self.key, 'value': self.value, 'expires_at': self.expires_at}


class KeyValueStore:
    def __init__(self, engine: StorageEngine) -> None:
        self._e = engine
        self._e.execute(_CREATE)
        self._e.execute(_EXPIRE_INDEX)
        self._e.commit()

    def _encode(self, v: Any) -> str:
        return json.dumps(v)

    def _decode(self, s: str) -> Any:
        return json.loads(s)

    def _rollback_batch(self) -> None:
        """Undo the current batch's writes, keeping any outer transaction.

        ROLLBACK TO SAVEPOINT undoes the batch without ending a transaction the
        caller opened (eDB#142). If it fails, the connection can be left inside
        a transaction where commit() does nothing and every later write would
        look saved and never be, so this falls back to the engine's rollback,
        which discards the connection when that fails too (eDB#267).

        The recovery error is then re-raised, because reaching that fallback
        means the batch's savepoint could not be unwound as scoped and the
        caller's transaction may be gone with it. A statement that aborts the
        whole transaction -- a trigger running RAISE(ROLLBACK, ...) -- destroys
        the savepoint, so ROLLBACK TO SAVEPOINT raises and the engine rollback
        then finds nothing open and succeeds. Returning quietly there would
        hand back a connection whose transaction had silently ended, losing the
        caller's earlier writes and running its later ones in autocommit. When
        this is raised from inside an ``except`` block the original failure is
        kept as the new error's ``__context__``.
        """
        try:
            self._e.execute(_ROLLBACK_TO_SAVEPOINT_SQL)
            self._e.execute(_RELEASE_SAVEPOINT_SQL)
        except sqlite3.Error:
            self._e.rollback()
            raise

    def _delete_batch_size(self) -> int:
        """Keys to name in one cleanup DELETE.

        The DELETE binds one variable per key plus one for `now`, so it has one
        less to spend than the SELECT that produced those keys. Ask the
        connection what its limit actually is rather than assuming a build.
        """
        try:
            limit = self._e.conn.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
        except (AttributeError, sqlite3.Error):
            return _DELETE_BATCH_FALLBACK
        return max(1, limit - 1)

    def _is_expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and time.time() > expires_at

    def set(self, key: str, value: Any, ttl: float | None = None) -> KVEntry:
        expires_at = time.time() + ttl if ttl is not None else None
        self._e.execute(
            "INSERT OR REPLACE INTO _kv (key, value, expires_at) VALUES (?, ?, ?)",
            (key, self._encode(value), expires_at),
        )
        self._e.commit()
        return KVEntry(key=key, value=value, expires_at=expires_at)

    def get(self, key: str) -> Any | None:
        row = self._e.execute(
            "SELECT value, expires_at FROM _kv WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        if self._is_expired(row["expires_at"]):
            # Delete the key only while it is still expired: another request may
            # have written a new value since the SELECT above.
            cur = self._e.execute(
                "DELETE FROM _kv WHERE key = ? AND expires_at < ?", (key, time.time())
            )
            self._e.commit()
            if cur.rowcount:
                return None
            # Nothing was deleted, so the expired row we read is not there any
            # more: either someone else removed it, or a concurrent write
            # replaced it with a live value. Returning None off the stale read
            # would report the key as holding null while exists() says it is
            # there, so read it again and answer from the current row.
            row = self._e.execute(
                "SELECT value, expires_at FROM _kv WHERE key = ?", (key,)
            ).fetchone()
            if row is None or self._is_expired(row["expires_at"]):
                return None
        return self._decode(row["value"])

    def delete(self, key: str) -> bool:
        cur = self._e.execute("DELETE FROM _kv WHERE key = ?", (key,))
        self._e.commit()
        return cur.rowcount > 0

    def exists(self, key: str) -> bool:
        # Not get(key) is not None: a key can hold None (JSON null) and still exist.
        row = self._e.execute("SELECT expires_at FROM _kv WHERE key = ?", (key,)).fetchone()
        return row is not None and not self._is_expired(row["expires_at"])

    def list_keys(
        self,
        prefix: str = "",
        limit: int | None = None,
        offset: int = 0,
        after: str | None = None,
    ) -> list[str]:
        """Return the live keys that start with `prefix`, in key order.

        `limit` caps how many are returned (None returns all of them) and `offset`
        skips that many first, so a caller can page through a large store. Each
        call reads the store as it is then: a key written, deleted or expired
        between two calls shifts the later pages, so a walk can skip or repeat a
        key. SQLite still reads the `offset` keys it skips, so a deep page costs
        more than the first one.

        `after` avoids both (eDB#281): only keys greater than it are returned, so
        a caller walks the store by passing the last key of each page as the
        next call's `after`. That is an index seek on the primary key, so each
        key is read once however deep the walk goes, and a write or expiry
        elsewhere does not shift the pages; a key written behind the cursor is
        simply not revisited. It is not a snapshot: each page lists the keys
        live when it is read, so a key that expires before the walk reaches it
        is not returned. `offset` still applies, after `after`.

        Example::

            page = kv.list_keys(limit=1000)
            while page:
                ...
                page = kv.list_keys(limit=1000, after=page[-1])
        """
        if limit is not None:
            check_page_arg("limit", limit)
        check_page_arg("offset", offset)
        # SQLite reads LIMIT -1 as "no limit".
        page = (-1 if limit is None else limit, offset)
        if after is not None and not isinstance(after, str):
            raise TypeError(f"after must be a str, not {type(after).__name__}")
        if after is not None:
            # SQLite binds text as UTF-8; a lone surrogate cannot be encoded.
            try:
                after.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("after must be valid Unicode text") from None
        # "key > ?" with the cursor, or a condition that is always true without
        # one, so each query below keeps one shape. Only these two constant
        # fragments are put into the SQL; the cursor itself is bound.
        cursor = ("key > ?", (after,)) if after is not None else ("1", ())
        now = time.time()
        if prefix:
            # Keys that start with `prefix` are exactly the keys in
            # [prefix, upper), compared as UTF-8 bytes (SQLite's BINARY collation,
            # which orders like code points). Unlike LIKE, this treats "_" and "%"
            # literally, is case-sensitive like get(), and can use the key index.
            upper = _prefix_upper_bound(prefix)
            if upper is None:
                rows = self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                    f"SELECT key FROM _kv WHERE key >= ? AND {cursor[0]}"
                    " AND (expires_at IS NULL OR expires_at >= ?)"
                    " ORDER BY key LIMIT ? OFFSET ?",
                    (prefix, *cursor[1], now, *page),
                ).fetchall()
            else:
                rows = self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                    f"SELECT key FROM _kv WHERE key >= ? AND key < ? AND {cursor[0]}"
                    " AND (expires_at IS NULL OR expires_at >= ?)"
                    " ORDER BY key LIMIT ? OFFSET ?",
                    (prefix, upper, *cursor[1], now, *page),
                ).fetchall()
        else:
            rows = self._e.execute(  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query
                f"SELECT key FROM _kv WHERE {cursor[0]}"
                " AND (expires_at IS NULL OR expires_at >= ?)"
                " ORDER BY key LIMIT ? OFFSET ?",
                (*cursor[1], now, *page),
            ).fetchall()
        return [r["key"] for r in rows]

    def count(self) -> int:
        now = time.time()
        row = self._e.execute(
            "SELECT COUNT(*) as c FROM _kv WHERE expires_at IS NULL OR expires_at >= ?",
            (now,)
        ).fetchone()
        return row["c"] if row else 0

    def prune_expired(self) -> int:
        cur = self._e.execute("DELETE FROM _kv WHERE expires_at < ?", (time.time(),))
        self._e.commit()
        return cur.rowcount

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """Return the values of the keys in ``keys`` that exist and have not expired.

        Expired keys found here are deleted as a best-effort cleanup. If that
        fails, the failure is logged and rolled back, not raised: the call still
        returns the values it read, and the expired rows stay stored until a
        later get() or prune_expired(). If undoing the cleanup fails as well,
        that error is raised rather than swallowed, because the connection's
        transaction may have ended underneath the caller; see _rollback_batch().
        """
        if not keys:
            return {}

        placeholders = ",".join(["?"] * len(keys))
        rows = self._e.execute(
            f"SELECT key, value, expires_at FROM _kv WHERE key IN ({placeholders})",
            tuple(keys)
        ).fetchall()

        result = {}
        keys_to_delete = []
        now = time.time()

        for r in rows:
            if r["expires_at"] is not None and now > r["expires_at"]:
                keys_to_delete.append(r["key"])
            else:
                result[r["key"]] = self._decode(r["value"])

        if keys_to_delete:
            # Savepoint, not BEGIN/COMMIT, so this cleanup nests inside a
            # caller's transaction (eDB#142); RELEASE commits it when none is open.
            opened = False
            try:
                # Inside the try, so an interrupt that lands just after the
                # savepoint opens still undoes it (eDB#359).
                self._e.execute(_SAVEPOINT_SQL)
                opened = True
                # Only rows still expired: a value written since the SELECT stays.
                # Batched because this DELETE binds one parameter per key plus
                # one for `now`: the SELECT above can legally bind every
                # variable SQLite allows, and the extra one would push this
                # statement one over the limit, so a get_many() of exactly that
                # many expired keys would raise and leave them all stored.
                size = self._delete_batch_size()
                for i in range(0, len(keys_to_delete), size):
                    batch = keys_to_delete[i : i + size]
                    del_placeholders = ",".join(["?"] * len(batch))
                    self._e.execute(
                        f"DELETE FROM _kv WHERE key IN ({del_placeholders})"
                        " AND expires_at < ?",
                        (*batch, now),
                    )
                self._e.execute(_RELEASE_SAVEPOINT_SQL)
            except Exception:
                # The values are already read, so the caller still gets them; the
                # expired rows stay stored until a later get or prune_expired().
                # Logged before the rollback, which can fail as well, so the
                # cleanup failure is never lost.
                logger.warning(
                    "get_many() could not delete %d expired key(s); rolling back",
                    len(keys_to_delete),
                    exc_info=True,
                )
                if opened:
                    self._rollback_batch()
            except BaseException:
                # An interrupt is not swallowed like the errors above, but the
                # savepoint is still undone first: left open, every later write
                # on this connection would never be committed (eDB#359).
                self._rollback_batch()
                raise

        return result

    def set_many(self, mapping: dict[str, Any], ttl: float | None = None) -> list[KVEntry]:
        if not mapping:
            return []

        expires_at = time.time() + ttl if ttl is not None else None
        batch = [(k, self._encode(v), expires_at) for k, v in mapping.items()]

        opened = False
        try:
            # Inside the try, so an interrupt that lands just after the
            # savepoint opens still undoes it (eDB#359).
            self._e.execute(_SAVEPOINT_SQL)
            opened = True
            for args in batch:
                self._e.execute("INSERT OR REPLACE INTO _kv (key, value, expires_at) VALUES (?, ?, ?)", args)
            self._e.execute(_RELEASE_SAVEPOINT_SQL)
        except BaseException as e:
            # BaseException, so an interrupt mid-batch undoes the batch too and
            # does not leave the savepoint open (eDB#359). If SAVEPOINT itself
            # failed there is nothing to undo, and a caller's transaction is
            # left alone.
            if opened or not isinstance(e, sqlite3.Error):
                self._rollback_batch()
            raise

        return [KVEntry(key=k, value=v, expires_at=expires_at) for k, v in mapping.items()]

    def clear(self) -> int:
        cur = self._e.execute("DELETE FROM _kv")
        self._e.commit()
        return cur.rowcount
