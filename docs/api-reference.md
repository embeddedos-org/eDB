# eDB API Reference

Base URL: `http://localhost:8000`

All endpoints except `/auth/register`, `/auth/login`, and `/health` require a `Bearer` token in the `Authorization` header.

Request bodies of the `/kv`, `/docs`, `/graph` and `/sql` routes may hold only the fields listed here; an unknown one returns 422.

---

## Health

### `GET /health`
Returns server health status.

**Response:** `{"status": "healthy", "version": "0.1.0"}`

---

## Authentication

### `POST /auth/register`
Register a new user.

**Body:**
```json
{"username": "alice", "password": "secure123", "role": "read_only"}
```

### `POST /auth/login`
Authenticate and receive tokens.

**Body:** `{"username": "alice", "password": "secure123"}`

**Response:**
```json
{
  "access_token": "eyJ...",
  "refresh_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 3600
}
```

### `POST /auth/refresh`
Refresh an access token.

**Body:** `{"refresh_token": "eyJ..."}`

### `GET /auth/me`
Get current user profile. Requires auth.

### `POST /auth/password`
Change password. Requires auth.

**Body:** `{"current_password": "...", "new_password": "..."}`

A wrong current password returns 400. A new password shorter than 8 or longer than 128 characters is rejected by request validation and returns 422; one that passes the length check but breaks the strength rules returns 400.

Changing the password signs out every session of the user. The handler records a user-wide revocation cutoff, so access and refresh tokens issued before the change are rejected with 401 — including the one that made the call — and the response says to log in again. Token times are whole seconds, so a token issued in the same second as the change is kept for the rest of its lifetime: by default up to 60 minutes for an access token and 7 days for a refresh token.

### `POST /auth/logout`
Sign out. Requires auth.

**Body:** `{"refresh_token": "..."}` (optional)

Revokes the access token used for the call and, if given, that refresh token. Revocation works by blacklisting the token's `jti`. A token without a `jti` cannot be blacklisted, so rather than letting it through unrevokable, every route that needs a login rejects it with 401; the same applies to a token whose `jti` or `sub` is not a non-empty string, or whose `iat` is not a plain integer. Every token eDB has issued since logout revocation was added carries a `jti`, so only tokens minted before then are affected.

---

## SQL (Relational)

### `POST /sql/tables`
Create a table.

**Body:**
```json
{
  "name": "users",
  "columns": [
    {"name": "id", "col_type": "INTEGER", "primary_key": true},
    {"name": "name", "col_type": "TEXT", "nullable": false},
    {"name": "email", "col_type": "TEXT", "unique": true}
  ]
}
```

`col_type` is one of `INTEGER`, `REAL`, `TEXT`, `BLOB`, `BOOLEAN` and `JSON`. Two of them are stored as another SQLite type, which is what reads return:

- `JSON` columns are `TEXT`. A JSON object or array in an insert or update is stored as its JSON text; any other value, such as a string that already holds JSON, is stored as it is, and a number or `true`/`false` reads back as text (`"1.5"`, `"1"`). Reads return the text, not a parsed value; `null` is stored as SQL `NULL` and reads back as `null`.
- `BOOLEAN` columns are `INTEGER`. `true` and `false` are stored as `1` and `0`, and read back as `1` and `0`.

### `GET /sql/tables`
List all tables.

### `GET /sql/tables/{table_name}?limit=100&offset=0`
Get table data. `limit`: integer, 1 to 1000 (default 100); `offset`: integer, 0 to 9223372036854775807 (2**63 - 1), default 0. Out-of-range values return 422.

### `POST /sql/tables/{table_name}/select`
Query with filters.

**Body:**
```json
{
  "columns": ["name", "email"],
  "where": {"name": "Alice"},
  "order_by": "name ASC",
  "limit": 10
}
```

`limit` (1 to 1000) and `offset` (0 to 9223372036854775807, 2^63 - 1); out-of-range values return 422. Leave `limit` out to get every matching row.

### `POST /sql/tables/{table_name}/insert`
Insert a row.

Values must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"data": {"name": "Alice", "email": "alice@test.com"}}`

### `PUT /sql/tables/{table_name}/update`
Update rows.

Values must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"data": {"email": "newemail@test.com"}, "where": {"name": "Alice"}}`

### `DELETE /sql/tables/{table_name}/delete`
Delete rows.

**Body:** `{"where": {"name": "Alice"}}`

### `POST /sql/execute`
Execute raw SQL (requires `db:write` permission).

**Body:** `{"sql": "SELECT COUNT(*) FROM users", "params": []}`

---

## Documents (NoSQL)

### `GET /docs/collections`
List all collections.

### `POST /docs/{collection}`
Insert a document.

Values must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"data": {"name": "Alice", "age": 30}, "doc_id": "optional-custom-id"}`

### `POST /docs/{collection}/find`
Find documents.

**Body:** `{"filter": {"name": "Alice"}, "limit": 10, "offset": 0}`

`limit` (1 to 1000) and `offset` (0 to 9223372036854775807, 2^63 - 1); out-of-range values return 422. Leave `limit` out to get every matching row.

### `GET /docs/{collection}/{doc_id}`
Get document by ID.

### `PUT /docs/{collection}/{doc_id}`
Update document.

Values must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"data": {"age": 31}, "merge": true}`

### `DELETE /docs/{collection}/{doc_id}`
Delete document.

---

## Key-Value

### `GET /kv/keys?prefix=user:`
List keys in key order, one page at a time.

`limit`: integer, 1 to 1000 (default 100); `offset`: integer, 0 to 9223372036854775807 (2^63 - 1), default 0. Out-of-range values return 422. Keys written or expired between pages can shift the later ones.

### `GET /kv/{key}`
Get value.

### `PUT /kv/{key}`
Set value.

Values must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"value": {"theme": "dark"}, "ttl": 3600}`

`ttl`: seconds, optional; a JSON number greater than 0 and finite. `0`, negative numbers, `NaN`, infinities, `true`, `false` and strings such as `"5"` return 422.

The key `keys` is reserved: `PUT /kv/keys` returns 409, because `GET /kv/keys` is the key-listing route and a value stored under it could not be read back. `DELETE /kv/keys` still removes an entry stored before this was enforced.

### `DELETE /kv/{key}`
Delete key.

---

## Graph

### `POST /graph/nodes`
Add a node.

`properties` must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"label": "person", "properties": {...}, "node_id": "optional-custom-id"}`

### `GET /graph/nodes/{node_id}`
Get a node by ID. 404 `Node not found` when there is no such node.

### `GET /graph/nodes?label=person&limit=100&offset=0`
List nodes, optionally filtered by label. `limit`: integer, 1 to 1000 (default 100); `offset`: integer, 0 to 9223372036854775807 (2^63 - 1), default 0. Out-of-range values return 422.

### `DELETE /graph/nodes/{node_id}`
Delete a node. 404 `Node not found` when there is no such node.

### `POST /graph/edges`
Add an edge.

`properties` must be valid JSON; `NaN` and infinities, at any depth, and values nested more than 100 levels deep, return 422.

**Body:** `{"source_id": "...", "target_id": "...", "relationship": "knows", "properties": {...}}`

### `GET /graph/nodes/{node_id}/edges?direction=both`
List a node's edges. `direction`: one of `out`, `in`, `both` (default `both`); anything else returns 422. `relationship` optionally filters by relationship.

### `POST /graph/traverse`
Traverse from a node.

**Body:** `{"start_id": "...", "relationship": "knows", "depth": 1}`

`depth`: integer, at least 1 (default 1); `0` and negative values return 422.

### `GET /graph/stats`
Get graph statistics (`node_count`, `edge_count`).

---

## ebot (AI)

### `POST /ebot/query`
Natural language query.

**Body:**
```json
{"text": "show all users", "execute": true}
```

**Response:**
```json
{
  "success": true,
  "original_text": "show all users",
  "translated_query": {"type": "sql", "action": "select", "table": "users"},
  "confidence": 0.7,
  "explanation": "SELECT all from 'users'",
  "result": {"success": true, "query_type": "sql", "data": [...], "error": null,
             "row_count": 100,
             "metadata": {"columns": ["id", "name"], "limit": 100, "offset": 0, "truncated": true}}
}
```

With `"execute": false` the response stops after `explanation`: the query is translated and checked, not run.

**One page at most:** a SQL `select`, a document `find` and a `list keys` return at most 100 results. `metadata` describes the page: `limit` (100), `offset` (0), and `truncated`, which is `true` when more matches exist; `row_count` is the number returned. eBot's translator sets no `limit` or `offset`, so this route only returns the first page. To read the rest, use the store's own routes, which take `limit` and `offset`: `GET /sql/tables/{table_name}` or `POST /sql/tables/{table_name}/select`, `POST /docs/{collection}/find`, and `GET /kv/keys`. These are offset pages over live data: a row, document or key written, deleted or expired between two requests shifts the later pages, so one can be repeated or missed.

**Status codes:** check the status code, and `result.success` when the body has a `result` (a request with `"execute": false`, or one refused before it ran, has none).

| Status | When | Body |
|---|---|---|
| 200 | Translated and, if `execute` is true, the query ran | as above |
| 200 | The text could not be translated, or the query uses something the caller may not (an internal `_` table, raw SQL other than "list tables", an action the role lacks) | `{"success": false, "original_text": ..., "error": ...}`; nothing ran |
| 400 | The query engine refused or failed the query (for example `no such table: nosuch`) | as above, with `result.success: false` and `result.error`. The top-level `success` stays `true`: the text was translated |
| 400 | The text looks like a prompt injection or SQL injection | `{"detail": {"message": "Query rejected", "warnings": [...]}}`, for example `"Potential SQL injection in natural language query"` |
| 422 | The request body is invalid | FastAPI's validation error, `{"detail": [...]}` |
| 422 | The query parser refused the translated query | the top-level fields as above, with `"result": {"success": false, "error": ...}` and nothing else in `result` |
| 401 | No token or a bad token | `{"detail": "Missing authentication token"}`, or another `detail` message |
| 403 | The role lacks the `ebot:query` permission (all three built-in roles have it) | `{"detail": ...}` |

An error outside the query engine is a 500; the query engine reports its own errors as the 400 above.

**Document find:** `find <collection> where <key>=<value>`

```json
{"text": "find sensors where threshold=42", "execute": true}
```

The filter value is built from the query text, then compared to the stored
value as JSON values:

| Query text | Filter value | Matches |
|---|---|---|
| `threshold=42` | `42` (number) | a stored `42` |
| `value=3.14`, `value=1e5` | number | the stored number |
| `active=true`, `active=false` | `true` / `false` (boolean) | a stored `true` / `false`, not `1` / `0` |
| `name=alice` | `"alice"` (string) | a stored `"alice"` |
| `id="25"`, `id='25'` | `"25"` (string) | a stored `"25"`, not `25` |

Text is read as a number only when it is exactly a JSON number. Forms that
Python would accept but no stored document can contain are left as strings:
`1_000`, `01`, `+25`, `0x10`, `nan`, `inf`, and `1e400` (which overflows). A
digit run longer than CPython's integer parsing limit (4300 digits) also stays
a string. Text is read as a boolean only when it is exactly `true` or `false`,
in lowercase. Quote a value to keep it a string when it would otherwise read as
a number or a boolean: `active="true"` matches the string `"true"`.

A numeric filter matches any numerically equal stored number: `value=3.0` also
matches a stored `3`, as JSON has one number type. A boolean matches only a
boolean, so `flag=1` does not match a stored `true` (#340). Quoted strings are
never equal to numbers, so `id="25"` and `id=25` stay distinct.

---

## Admin

### `GET /admin/users`
List all users (admin only).

### `PUT /admin/users/{user_id}/role`
Update user role.

**Body:** `{"role": "read_write"}`

400 `Cannot change your own role`; 409 `Cannot remove the last active admin`; 404 `User not found`; 422 for an unknown role.

### `DELETE /admin/users/{user_id}`
Deactivate a user.

400 `Cannot deactivate yourself`; 409 `Cannot remove the last active admin`; 404 `User not found`.

### `PUT /admin/users/{user_id}/activate`
Reactivate a deactivated user (admin only). Every token issued to the user before the second of the reactivation is revoked, so they log in again; tokens carry whole-second times, so one issued earlier in that same second stays valid.

200 `User reactivated; they must log in again`, or 200 `User is already active` if the user was not deactivated (nothing changes); 404 `User not found`.

### `GET /admin/audit?event_type=auth&limit=100&offset=0`
Get audit logs. `limit`: integer, 1 to 1000 (default 100); `offset`: integer, 0 to 9223372036854775807 (2**63 - 1), default 0. Out-of-range values return 422.

### `GET /admin/audit/verify`
Verify audit log hash chain integrity.

Returns `{"valid": true, "message": "...", "checkpoint": {"last_id": 42, "head": "..."}}`. The `checkpoint` is the newest entry's id and hash; when verification fails it is `null`, so never record a checkpoint from a failed verification. Pass a previously recorded checkpoint as `?last_id=42&head=...` to also check that no entry up to it was deleted. `last_id` and `head` must be given together, and `last_id` must be 1 to 9223372036854775807 (2^63 - 1); anything else returns 422.

### `GET /admin/stats`
Get database statistics.
