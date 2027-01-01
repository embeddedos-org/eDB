# Changelog

## [Unreleased]

### Added

- `EDB_CREATE_ADMIN` creates an admin at startup, from the new `EDB_ADMIN_USERNAME` and
  `EDB_ADMIN_PASSWORD` settings (#383). It was accepted and read by nothing, and there was no
  setting for the admin's credentials, so `edb admin create` was the only way to get the first
  admin. With `EDB_CREATE_ADMIN=true`, the API creates that admin when the database has no active
  admin, as `edb admin create` does, and writes an `admin_created_at_startup` audit entry; with an
  active admin already there nothing changes, so a restart neither adds an admin nor resets the
  password, and the two settings are not needed. When an admin is to be created, a missing username
  or password, a weak password, or a username that belongs to another user stops startup with an
  error that names the setting. Spaces around the username are removed. The password is a secret
  setting: it is masked in the config's `repr()`, and a settings error no longer quotes the values
  it was given. Off by default. A deployment that sets `EDB_CREATE_ADMIN=true` without the two new
  settings, which did nothing before, keeps starting while its database has an active admin; with
  none, it now fails to start: set them, or remove `EDB_CREATE_ADMIN`. `.env.example` set it to
  `true`, and now sets it to `false`, with the two new settings commented out.
- `edb check` and a startup warning for views and triggers that reach eDB's internal tables (#334).
  `POST /sql/execute` refuses to create them (#328), but one made another way (the `edb shell`, an
  earlier release, any SQLite tool) stays in the file: a view over `_edb_users` shows password hashes
  to anyone who may read it, and a trigger runs on every write to its table, through any route.
  `edb check --db PATH` lists each one with the internal tables it reaches and exits 1 if there is
  any (0 if not, 2 if the file cannot be checked); it opens the database read-only. The API logs a
  warning for each one at startup and still starts. Nothing is dropped or refused. An object SQLite
  cannot prepare is reported too, not skipped: one over an internal table that does not exist yet
  (a file eDB has not initialised) is reported as reaching it, and any other as unchecked. They are found by
  preparing, never running, a statement through each one under a SQLite authorizer, so quoted names
  and views over views are found too.
- `KeyValueStore.ttl(key)` returns the seconds until a key expires, or `None` if it never does.
- `AuditLogger.checkpoint()` and `verify_checkpoint()`, and a `checkpoint` (`last_id`, `head`) in the
  `GET /admin/audit/verify` response. Recorded outside the database and passed back as
  `?last_id=...&head=...`, it shows whether entries up to it were deleted, which `verify_chain()` alone
  cannot: deleting the newest entries left a valid, shorter chain. Entries written after a checkpoint
  are covered only by a newer one. Record a checkpoint only from a verification that passed (a failed
  one returns `checkpoint: null`), and keep it where the database's writers cannot reach it, such as
  another host; a later check that fails against it should be treated as an incident.
- `GET /graph/nodes` and `GraphStore.find_nodes()` take an `offset`, so nodes past the 1000-node
  `limit` can be read. Nodes are returned in the order they were added.
- `EDB_AUDIT_KEY` (`audit_key`): with it set, new audit entries are hashed with HMAC-SHA256 and the
  key (`hash_version` 3), so someone who can write the database but lacks the key can no longer edit an
  entry and recompute the chain unnoticed. On the first start with a key, eDB writes one keyed
  `audit_key_enabled` entry. With a key, `verify_chain()` (and `GET /admin/audit/verify`) rejects an
  unkeyed entry after a keyed one and a log with no keyed entry; without the key it cannot verify
  keyed entries. Unset, nothing changes. Changing or losing the key makes existing keyed entries fail.
  The key must be at least 32 characters. It protects the entries that are kept: removing all keyed
  entries, like deleting the newest ones, is detected only against a checkpoint recorded outside the
  database. eDB versions before this one report a keyed log as tampered, so enable the key only once
  rolling back to them is ruled out.
- `PUT /admin/users/{user_id}/activate` and `UserManager.reactivate_user()` reactivate a deactivated
  user; before, nothing could, short of editing `_edb_users` by hand. Reactivation revokes the tokens
  the user was issued before it, so they log in again: deactivation does not revoke tokens (they stop
  working because each request checks `is_active`), and without this an unexpired token from before
  the deactivation would work again. As for a password change, a token issued in the same second as
  the revocation is kept (token times are whole seconds). The revocation is written before the account
  is reactivated, and requests now check the account before token revocation, so no request sees the
  account active without the revocation. Every refusal is still a 401, but the `detail` changes for a
  token that fails two checks: a revoked token of an inactive or unknown user now reports
  `User not found or inactive` (before: `Invalid or expired token`, or `Invalid refresh token` on
  `/auth/refresh`), and on `/auth/me` and other routes a revoked token of the wrong type reports
  `Invalid token type` (before: `Invalid or expired token`); `/auth/refresh` still answers
  `Invalid refresh token` for a token of the wrong type. An unknown id returns 404; an already active
  user is left as it is, with its sessions, and the response says so.

### Fixed

- `InputValidator.validate_table_name()` and `validate_column_name()` reject a name that ends in a
  newline. The pattern was applied with `re.match()`, and `$` also matches just before a trailing
  newline, so `"users\n"` and `"_tmp\n"` were accepted as valid identifiers while every other
  non-identifier character was rejected. The pattern is now applied with `re.fullmatch()`, which
  anchors both ends with no newline exemption. Names that were already rejected are unaffected, and
  no valid identifier changes classification; a caller that relied on a trailing newline being
  accepted will now get `False`.
- Full-text search on a damaged index raises SQLite's error again (#823). Field names were quoted
  with double quotes, which SQLite reads as a string literal when no column matches, so a search
  after a field's column was dropped returned no results, and a recorded field missing from the
  table raised `IndexError`. Field names are now bracket-quoted, which keeps keyword fields such
  as `from` working and lets SQLite report the missing column.
- Full-text search works on an index with a field named like an SQL keyword, such as `from`, `order`
  or `group`. `create_index()` accepted these names, but `search()` put them into its `SELECT`
  unquoted, so every search on such an index was a syntax error that `search()` reported as no
  results. Field names are now quoted as identifiers in the `CREATE` and the `SELECT`.
- eBot inserts keep a quoted value whole: `insert name='Ada Lovelace' into users` now inserts
  `Ada Lovelace`. Before, a quoted value stopped at its first space or comma and the rest was dropped
  with no error. `into`, `to` and `in` are recognised as the table separator only outside a quoted
  value, so `insert name='Ada in Wonderland' into users` inserts the whole name into `users`; before,
  it inserted `Ada` into a table called `Wonderland`. A quote that does not close a value is an
  ordinary character of an unquoted value, as it was, and no longer swallows the pairs after it:
  `add name='Ada, city='Paris' into users` inserts both fields instead of dropping `city`. An unquoted
  value still ends at the first space, comma or quote. A quoted value has no escape for its own quote;
  since #341 a value that one would cut short, such as `name='Ada''s book'`, is refused.
- Processes that open a new database file at the same moment no longer fail with
  `database is locked` (#405). The first switch of a new file to WAL mode needs the file to
  itself, and SQLite does not wait for the busy timeout there, so with `uvicorn --workers N` on a
  first start, or the API and an `edb` command started together, every process but the first could
  fail at once: 71 to 80 of 120 processes in the issue's reproduction. `StorageEngine` now waits
  for that switch as it waits for any other lock, retrying for up to the 5-second busy timeout;
  once another connection has switched the file, the retry succeeds at once. A database that is
  already in WAL mode is not affected.
- `RelationalStore.insert_many()` inside a caller's transaction no longer lets a failed batch be
  committed (#393). If undoing the batch failed, its savepoint was released anyway, which kept the
  rows written before the failure; and if every row was written but releasing the savepoint failed,
  nothing undid the batch. Either way `insert_many()` raised, and a caller that caught the error and
  committed stored the batch. A failed release is now undone like any other failure, and if the undo
  itself fails, the caller's whole transaction is rolled back, its earlier writes included, as
  `DocumentStore.insert_many()` does since #362. The caller still gets the error that failed the batch:
  `Database.transaction()` replaced it with "no such savepoint" once the transaction had been rolled
  back inside its block, for documents too. Now an error on its way out is re-raised unchanged, and
  a block that ends normally after such a rollback raises an `OperationalError` that says so; a write
  made after the rollback was outside any transaction and was saved, as before.
- Stored text that is not valid UTF-8 is raised as damage in the database, not reported as a bad
  query, and its error no longer quotes the stored text (#406). `sqlite3` raised
  `OperationalError`, the error a bad query gives, so `QueryPlanner.execute()` returned it as
  `success: false` and `POST /ebot/query` answered 400 with the row's text in the body.
  `StorageEngine` now decodes stored text itself and raises `StoredTextError`, an
  `sqlite3.DataError`, whose message leaves the text out; the planner raises it as it raises stored
  data that is not JSON, so `POST /ebot/query` answers 500. So do the `/sql` routes, which
  answered 400 with the text in the body as well. A client that branches on 400 for these
  requests now gets 500 for this damage; a bad request is still 400.
- An eBot insert value that a quote would cut short is refused instead of stored short (#341).
  `insert name='Ada''s book' into books`, `name='Ada\'s book'`, `name=Ada's` and
  `title="The ""Best"" one"` each stored only the text before the inner quote (`Ada`, `The`) and
  dropped the rest without an error. They now insert nothing and answer with an error that names
  the field and says to wrap the value in the other quote (`name="Ada's book"`), which already
  worked. There is no escape syntax. A quote that is not closed before a comma, at the end or before
  the next pair reads as before (`name='Ada, city='Paris'` and `a='x b='y'` are still two pairs).
- `Database.transaction()` on a `":memory:"` database no longer commits work that a failed
  rollback left behind (#394). When a rollback fails, the engine discards the connection, which
  undoes the work, and `transaction()` refuses to commit on a replaced connection. The last
  connection to a `":memory:"` database is kept instead, since closing it would free the database,
  so a block that caught the error and ended normally committed it, including a batch that had
  been reported as failed. Such a connection is now marked while it is still in that transaction
  (`StorageEngine.kept_after_failed_rollback()`), and `transaction()` raises
  `sqlite3.OperationalError` and rolls the block back instead of committing it.
- Audit entries written by several processes at once keep one chain (#399). `AuditLogger.log()`
  read the newest entry's hash and inserted the next entry under a thread lock, which does not
  reach other processes, so two workers (`uvicorn --workers N`, or an `edb` command beside the API)
  could chain two entries to the same predecessor, and `verify_chain()` then reported the log as
  tampered. `log()` now takes SQLite's write lock (`BEGIN IMMEDIATE`) before reading the hash and
  commits after the insert, so a second writer waits, up to the busy timeout, and chains to the
  first one's entry. Inside a caller's transaction the entry is still written in that transaction
  and committed by the caller. A log already broken this way still fails `verify_chain()`.
- `EDB_CORS_ORIGINS` accepts an origin with a trailing slash. `http://localhost:3000/` never matched
  the `Origin` a browser sends, so that origin was blocked without a message.
- `FullTextSearch.search()` no longer returns no results for every error (#413). It caught any
  exception around its `MATCH` query and returned `[]`, the same as a search that matched nothing,
  so a malformed query, a failing or locked database, or a bug all looked like "no matches". A query
  FTS5 refuses (an unclosed quote, a bare `AND`, a column the index does not have, an empty query)
  now raises `FTSQueryError`, a `ValueError`, naming the index, the query and SQLite's reason. An
  index whose table was dropped or altered outside eDB raises SQLite's own error, as does any other
  failure. This is a breaking change for text passed straight in: `it's`, `hello-world` or `C++` is
  FTS5 syntax and now raises where it returned `[]`. `edb.core.fts.quote_query(text)` makes any text
  a literal phrase, so `search(index, quote_query(user_text))` finds what the user typed. A search
  on an index that does not exist still returns `[]`.
- `POST /ebot/query` no longer takes quadratic time over insert data. Reading `key=value` pairs
  re-tried a run of word characters from every offset when no `=` followed it, so a 16,000-character
  insert took 1.7s of CPU and a longer one proportionally more (CodeQL `py/polynomial-redos`). The
  pairs are now read in a single pass: the same input takes 0.6ms.
- `DocumentStore.find()` and `count()` no longer match JSON `true` with `1` or `false` with `0`
  (#340). Filter values were compared with Python's `==`, where `True == 1`, also inside lists and
  objects, so `{"enabled": 1}` returned documents storing `true` and `{"enabled": true}` returned
  documents storing `1`. A boolean now matches only a boolean; numbers still match as numbers (`1`
  matches `1.0`). This is a behaviour change: a caller that relied on `1` matching a stored `true`
  must filter for `true`. It applies to `POST /docs/{collection}/find`, the query planner and eBot,
  which all filter through `find()`. eBot's `find ... where flag = 1` no longer finds stored `true`
  values; `where flag = true` (or `false`), unquoted and in lowercase, now filters for the boolean,
  so it no longer matches a stored string `"true"` or `"false"`: quote the value (`where flag =
  "true"`) to match the string.
- `EDB_EBOT_PROVIDER=openai` now makes eBot translate with the LLM (`LLMTranslator`, with the `ebot`
  extra), using `EDB_EBOT_OPENAI_API_KEY` and `EDB_EBOT_OPENAI_MODEL`. Before, nothing built the LLM
  translator, the two settings were never read, and every `POST /ebot/query` answered "Provider
  'openai' not available". The LLM's query goes through the same checks as a rule-based one
  (permissions, no internal tables, no raw SQL but the table list) before it runs. A query with no
  `action`, an empty one or one that is not a string is refused as an invalid action (a non-string
  made that check raise a 500, and a missing one was reported as a permission error), and so is an
  LLM answer that is not a JSON object. Each LLM call waits at most 30 seconds, with one retry (`LLMTranslator`'s
  `timeout` and `max_retries`); the client's default was 10 minutes. Startup now refuses an
  `EDB_EBOT_PROVIDER` other than `rule_based` or `openai`, and `openai` without a non-blank
  `EDB_EBOT_OPENAI_API_KEY`, with an empty `EDB_EBOT_OPENAI_MODEL`, or without the `openai`
  package, instead of failing each request. Such a setting now stops the whole service from
  starting, not only eBot; with `EDB_EBOT_ENABLED=false` the openai settings are not checked.
  (eDB#382)
- `GET /kv/{key}` and `GET /docs/{collection}/{doc_id}` no longer answer a stored value that JSON
  cannot carry (#241). A value stored outside the API with a NaN or Infinity answered `200` with
  `"value": null`, a different value with no sign of it. Now it answers `500` with `stored value
  cannot be returned as JSON` and the reason. A value nested more than 100 levels is refused the
  same way, so a value of 101 to about 300 levels that the API served as `200` is now a `500` (a
  deliberate tightening: the API cannot store such a value). A value too deep to parse at all
  answers `500` with `nested too deep to read`. Values within the limits are unchanged, and the
  Python API still returns what is stored. Lists and find pages are not changed yet.
- Two `PUT /admin/users/{user_id}/activate` requests for the same user at the same time no longer
  revoke a login made in between (#375). Each read the user, revoked its tokens and reactivated it as
  separate steps, so both could see the user inactive; the second then revoked the tokens of a login
  made after the first had reactivated the user, and answered `User is already active`. The
  revocation and the reactivation are now one transaction that takes the write lock and checks the
  user again, so the second request waits for the first, up to the 5 s busy timeout, and then finds
  the user active and revokes nothing; a request that changes nothing (no such user, or already
  active) is answered without the lock. If SQLite rolls the transaction back while the tokens are
  revoked (a full disk, an I/O error), the user is not reactivated.
- `GET /admin/stats` counts users with `SELECT COUNT(*)` (`UserManager.count()`). It read every
  user, password hash included, to take the length of the list.
- `UserManager.ensure_admin_exists()` creates one first admin when several processes call it at
  once (#401). It checked for an active admin, then inserted one, with no lock between the two
  steps, so two `edb admin create` runs at once with different usernames could each see no admin
  and each create one. It now takes SQLite's write lock (`BEGIN IMMEDIATE`) before checking again
  and commits after the insert, so a second caller waits, up to the busy timeout, and then finds the
  first one's admin. When an admin already exists it answers without taking the lock. Inside a
  caller's transaction the admin is written in that transaction and committed by the caller.
- A change made through the API is answered as made even if its audit entry cannot be written
  (#367). Each route commits its change and then writes the entry; a failed write (the database
  locked past the busy timeout, or full) turned the finished change into a 500, or a 400 for
  `POST /sql/execute`, so a client that retried made the change twice. The routes that change data
  now write through `AppState.log_audit()`, which logs a database error at ERROR with the entry's
  event type and action (not the user) and answers as the change did; the change then has no audit
  entry. Any other error still raises. A login or a refusal changes no data, so a failed audit write
  there is still an error.
- Two password changes made at once with the same current password no longer both succeed (#403).
  `UserManager.change_password()` verified the current password, hashed the new one, then wrote it
  with an unconditional `UPDATE`, so a second change that had verified the same password in the
  meantime overwrote the first, both reported success, and the last write chose the password. The
  write now applies only over the hash that was verified: a change overtaken by another one writes
  nothing and returns `False`, and `POST /auth/password` answers it with 400, "Wrong current
  password". If the other change set the same password again, the password given is still
  current, so the change goes ahead.
- `KeyValueStore.set_many()` and `get_many()` now work inside `Database.transaction()` or a caller's
  `BEGIN`. They opened their own transaction with `BEGIN`, which raised `cannot start a transaction
  within a transaction` there and rolled back the caller's whole transaction. They now use a savepoint,
  which nests; outside a transaction they still commit on their own.
- `EDB_EBOT_ENABLED=false` turns eBot off (part of #383). The setting was read by nothing, so
  `POST /ebot/query` was always served. With it false, the API leaves out the eBot routes: the route
  answers 404 and is not in the OpenAPI schema. eBot stays on by default.
- The web UI's eBot sidebar shows the error when the chat service answers with one, and can be used
  again. It said "eBot Offline" until the page was reloaded, although the service had answered.
- eBot reads the name after filler words, and counts a SQL table as a table (#384). The translator
  took the first word after the verb as the name, so "Show me all users" queried a table called `me`,
  "list the users" one called `the`, and "count all users" counted a collection called `all`; words
  such as `me`, `the`, `all`, `every` and `my` are now skipped. `count <name>` and `how many <name>`
  always counted a document collection, so "how many users" answered 0 for a SQL table of users; when
  the name is a SQL table, `POST /ebot/query` now counts its rows. For this, the query engine gains a
  SQL `count` action (`{"type": "sql", "action": "count", "table": ..., "where": ...}`, answering
  `{"count": n}` like a document count) and `RelationalStore.count(table, where=None)`. Text that is
  only filler words ("show all") is no longer read as a table name.
- `KeyValueStore.get_many()` raises instead of returning when it cannot undo its own expired-key
  cleanup. Deleting an expired key can abort the whole transaction -- a trigger running
  `RAISE(ROLLBACK, ...)` does -- which destroys the savepoint, so the caller's transaction ends and
  its earlier writes are lost. That used to be reported as success, leaving later writes to run in
  autocommit outside the transaction the caller thought it still held. The cleanup is still
  best-effort when it can be undone cleanly: the expired rows simply stay until a later `get()` or
  `prune_expired()`.
- `EDB_AUDIT_ENABLED` and `EDB_API_RELOAD` take effect (part of #383). Both were accepted and read by
  nothing: `EDB_AUDIT_ENABLED=false` still wrote every audit entry, and `EDB_API_RELOAD=true` did not
  turn reload on. With `EDB_AUDIT_ENABLED=false`, `AuditLogger.log()` now writes nothing and returns
  0 (`AuditLogger(..., enabled=False)`), and the API logs a warning at startup; the entries already
  stored can still be read and verified. Auditing stays on by default. `edb serve` reloads with
  `--reload` or with `EDB_API_RELOAD=true`. `EDB_CREATE_ADMIN` still has no effect (#383).
- `DocumentStore.update()` reads and writes the document in one transaction, so two updates of the
  same document at the same time no longer lose one of them. Both merges reported success, but the
  second write was based on the version before the first, so `PUT /docs/{collection}/{doc_id}` with
  `{"a": 1}` and another with `{"b": 2}` could leave only one of the changes (#306). A second update
  now waits for the first, up to the 5-second busy timeout. This covers `update()` called on its own.
  Inside `Database.transaction()` it runs in the caller's transaction, as before, so two such
  transactions updating at the same time can still fail with `database is locked`, as before.
- `edb serve` reads `EDB_DB_PATH`, `EDB_API_HOST` and `EDB_API_PORT` from the environment and `.env`
  when `--db`, `--host` or `--port` is not given, and a flag that is given wins. Before, `--host` and
  `--port` always fell back to `127.0.0.1:8000`, a `.env` database path was replaced by `edb_data.db`,
  and an exported `EDB_DB_PATH` silently overrode `--db` while the startup banner showed the `--db` path.
- `POST /auth/register` answers `409 Username '...' already exists` when two requests register the
  same username at the same time; the second one ended in an unhandled `sqlite3.IntegrityError`, a
  500 (#311). `UserManager.create_user()` checks the name before hashing the password, which takes a
  while, so another request could take it in between; the database's `UNIQUE` constraint now decides,
  and `create_user()` raises the same `ValueError` either way, with the constraint error as its cause.
  This holds for `create_user()` called outside `Database.transaction()`, as the route calls it: inside
  one, the second writer gets `sqlite3.OperationalError: database is locked` instead.
- `POST /auth/password` signs out every session of the user: access and refresh tokens issued before
  the change are rejected, including the one used to make it, and the response says to log in again.
  Before, tokens issued with the old password stayed valid until they expired, because the marker
  `TokenBlacklist.revoke_all_for_user()` records was never checked. Token times are whole seconds, so
  a token issued in the same second as the change is kept for the rest of its lifetime: by default up
  to 60 minutes for an access token and 7 days for a refresh token.
- A raw query that returns no rows has `data: []` in its result, as a `select` does, instead of
  `null`. eBot's "list tables" on an empty database is one.
- The per-user token revocation check that runs on every authenticated request (the cutoff a
  password change writes) no longer slows down as revocations accumulate: `_edb_token_blacklist`
  gains a partial index on `(user_id, revoked_at)` holding only the cutoff markers, created on the
  next open of an existing database (if another process holds the database lock then, eDB starts
  without it, logs a warning and creates it on a later start). Before, the check read every user's cutoff markers; with
  100,000 of them it took about 23 ms per request, now about 0.005 ms, and a user's own revoked
  tokens (one per logout or refresh) are not in the index, so they cannot slow it either. eDB also
  removes revoked tokens that have expired anyway each time it starts
  (`TokenBlacklist.cleanup_expired()`, which nothing called); if the database is locked at that
  moment, it starts without the cleanup and logs a warning. Cutoff markers have no expiry, but a
  user keeps only the newest one (#337): only it is read, and it revokes every token an older one
  did, so `revoke_all_for_user()` deletes the user's older markers and the startup cleanup removes
  those already stored, in one pass over the table rather than one scan per row, so it no longer
  depends on the index, which can be missing at the first start after an upgrade. Measured in one
  run (CPython 3.11.7, SQLite 3.41.2, arm64 macOS, in-memory database, index absent, 10 markers per
  user): 20,000 markers took 0.014 s against 26.6 s for the previous query, and 100,000 took 0.088 s,
  so the cost grows linearly with the number of markers. The table grows with the
  number of users, not with every password change and reactivation.
- `POST /auth/refresh` and every route that needs a login reject a token without a `jti` with 401.
  `POST /auth/logout` could not revoke such a token, although it answered `Logged out successfully`, and
  a refresh token without one was not single-use. Every token eDB has issued since logout revocation
  was added carries a `jti`, so only tokens from before then are affected. The same check also
  rejects a token whose `jti` or `sub` is not a non-empty string, or whose `iat` is not a plain
  integer, rather than passing the claim to the blacklist query.
- A JSON object or array in a SQL insert or update is stored as JSON text. `POST /sql/tables/{table}/insert`
  and `PUT /sql/tables/{table}/update` answered 400 with the driver's "Error binding parameter" for
  one, so a `JSON` column only took a value already serialized as a string (#318).
  `RelationalStore.insert()`, `insert_many()` and `update()` now write a `dict`, `list` or `tuple`
  value with `json.dumps`, in any column, and refuse one holding NaN, an infinity or a `dict` key
  that is not a string, or nested more than 100 levels deep (the API's limit), or holding a value JSON
  has no type for (a `set`, `bytes`), with `ValueError`. Reads return the JSON text, as for a string
  stored before. The shared JSON check (`edb.core.json_limits.check_json_value()`) now refuses a
  non-string `dict` key everywhere it is used, so the query layer refuses one too (`QueryParseError`);
  over HTTP every JSON key is a string, so nothing changes there.
- `edb restore` refuses a `--source` that is not an eDB database before it replaces anything. It
  copied any file over the database and reported success, so a wrong `--source` (a text file, an empty
  or truncated download, another program's SQLite file) destroyed the database and its `-wal` (#314).
  The copy must now open as a SQLite database, pass `PRAGMA quick_check` and hold at least one of
  eDB's own tables (`_kv`, `_documents`, `_edb_users`, ...); otherwise the command prints why and exits
  with status 1, leaving the database untouched. It also refuses a `--source` that is the database
  itself, or that has a non-empty `-wal` beside it, since only the main file is copied and the writes
  in that `-wal` would be lost; a missing or unreadable `--source`, or a `--db` whose folder cannot be
  written, exits the same way instead of with a traceback. Each run copies to its own temporary file,
  so two restores of one database cannot swap copies. Checking that copy leaves no `-wal` or `-shm`
  beside it (#317). What it cannot check: a copy of the database
  file taken while eDB had it open, without its `-wal`, is a valid older snapshot and restores
  without the writes that were still in the `-wal`. Make backups with `edb backup`, which copies a
  consistent database. Stop the server before restoring: a running one keeps writing to the database
  it had open.
- An admin can no longer change their own role: `PUT /admin/users/{user_id}/role` on yourself is
  rejected with 400 `Cannot change your own role`, as deactivating yourself already was. Before, the
  only admin could demote themselves and leave nobody able to manage users through the API.
- A role change or deactivation that would leave no active admin is rejected with 409
  `Cannot remove the last active admin` (`UserManager.update_role()` and `deactivate_user()` raise
  `LastAdminError`). The check is part of the database write, so two admins demoting or deactivating
  each other at the same moment can no longer both succeed.
- `edb admin create` creates an admin when every remaining admin is deactivated, as a database could
  be left before this change. `UserManager.ensure_admin_exists()` counted deactivated admins, who
  cannot log in, so it refused and the only way to get an admin back was editing `_edb_users` by hand.
  A deactivated account still cannot be reactivated: no route or command does that.
- `RelationalStore.insert_many()` binds every row's values by column name. It used each row's own
  key order with the first row's column list, so `[{"a": 1, "b": 2}, {"b": 3, "a": 4}]` stored the
  second row as `a=3, b=4`. A row whose columns differ from the first row's now raises `ValueError`
  instead of binding values to the wrong columns.
- `RelationalStore.insert_many()` writes every row or none. A row that failed (a constraint, a bad
  value) left the rows before it written, because the engine commits each statement on its own
  (#324). The rows now go in one transaction, rolled back on any error, an interrupt included. Inside
  `Database.transaction()` they go in a savepoint of the caller's transaction, so a failed batch is
  undone even if the caller catches the error and commits. An empty batch, a bad table or column name
  and rows with different columns no longer wait for the write lock: they are answered before the
  transaction opens.
- A KV value or document nested more than 100 levels deep is rejected with 422 instead of being
  stored and then failing every response with 500. Past about 300 levels FastAPI/Pydantic could not
  serialize the response, so the write succeeded and the value could never be read back; the 422
  error path itself is also guarded, so a rejected input nested ~500+ levels deep still returns 422
  rather than a 500.
- A leading `~` in `EDB_DB_PATH` is the home directory. From `.env` it was used as it is, and eDB
  created a directory named `~` with a new, empty database.
- Values written through the query layer (`QueryParser` / `QueryPlanner`: `KVQuery.value`,
  `DocumentQuery.data`, `SQLQuery.data`) get the same checks as the API request bodies: a NaN or
  Infinity, or a value nested more than 100 levels deep, fails `QueryParser.parse()` with
  `QueryParseError` instead of being stored. The check now lives in `edb.core.json_limits`
  (`check_json_value()`, `MAX_JSON_DEPTH`), which both layers import. `POST /ebot/query` could not
  produce such values, since its translator only emits strings; Python code using the query layer
  directly could. A tuple is checked like a list, as `json.dumps()` stores it as an array. Raw-SQL
  `params` are bound as SQL values, not stored as JSON, and are not checked: a NaN there is still
  stored as SQL `NULL` (enforcing the limits in the stores themselves is #217).
- `Database` and `StorageEngine` accept a `pathlib.Path`. `Path(":memory:")` gave each thread a
  database of its own, and type checkers refused any `Path`.
- `GET /sql/tables/{table_name}` and `GET /admin/audit` reject a `limit` outside 1–1000, and an
  `offset` that is negative or past SQLite's 64-bit range, with 422. A negative `limit` returned every
  row, because SQLite reads it as "no limit", and a value past the 64-bit range failed with a 500 error.
- `RelationalStore.select()` and `AuditLogger.get_logs()` check `limit` and `offset` themselves, as
  the routes in front of them already did, so Python callers get an error instead of a wrong answer:
  `limit` takes an `int` from 1 and `offset` from 0, both up to 2^63 - 1, as on the routes
  (`select()` also takes `None`, meaning no limit or no offset). A negative `limit` returned every
  row or entry, a negative `offset` was ignored, and a value past 2^63 - 1 raised `OverflowError`;
  these, and `limit=0`, now raise `ValueError`. A `str`, `float` or `bool` raises `TypeError`: SQLite
  converted `"-1"` and `-1.0` to -1, which also returned everything. A caller that passed a negative
  `limit` to get every row breaks: pass `limit=None` (`select()`) instead. This is a breaking change
  to the Python API under Semantic Versioning.
- `KeyValueStore.list_keys(prefix)` (and `GET /kv/keys?prefix=`, the `kv list` query) now matches the
  prefix literally. It used SQL `LIKE`, so `_` and `%` in the prefix acted as wildcards and ASCII
  letters matched case-insensitively: `user_` also returned `userX`, `users` and `User_2`. The scan is
  now a key range (`key >= prefix AND key < next`), which also uses the key index.
- `KeyValueStore.get()` and `get_many()` (and `GET /kv/{key}` and eBot's `get`) no longer delete a
  value that another request writes while they are removing an expired key. They deleted the key
  outright, so a `set()` landing between their read and their delete was lost; they now delete it
  only while it is still expired. `get()` also returns that newly written value instead of `None`:
  keeping the row but answering from the stale read made `GET /kv/{key}` report the key as holding
  `null` while `exists()` said it was there.
- `QueryParser` refuses a field that the query type does not have. `filter` in a SQL query, or
  `where` in a document query, was ignored, so the query returned every row.
- `KeyValueStore.get_many()` removes every expired key it finds. Its cleanup `DELETE` named all of
  them in one statement plus a bind for the current time, one variable more than the `SELECT` that
  produced them is allowed to use, so a call holding exactly as many expired keys as SQLite permits
  bind variables raised inside the transaction, was rolled back by a handler that swallowed the
  error, and left every one of those rows in the database. The cleanup is now batched to the
  connection's reported limit.
- `KeyValueStore.get_many()` logs a warning, with the error, when its expired-key cleanup fails and
  is rolled back. The error was swallowed silently, so a failing cleanup looked like a working one
  while the expired rows stayed stored. The call still returns the values it read. The warning is
  logged before the rollback; if the rollback fails as well, its error is raised, since the connection
  may still be inside the transaction, where later writes would not be committed.
- A failed `ROLLBACK` no longer makes later writes disappear. It could leave the thread's connection
  inside its transaction, where `StorageEngine.commit()` does nothing, so every later write on that
  thread reported success and read back on the same connection but was never saved.
  `StorageEngine.rollback()`, which `KeyValueStore.get_many()` and `set_many()` now use instead of a
  `ROLLBACK` statement, and a failing `ROLLBACK TO SAVEPOINT` in an outermost
  `Database.transaction()` now close that connection (which rolls its transaction back) before
  raising, and the thread's next call opens a new one (`StorageEngine.discard_connection()`). A nested
  `transaction()` leaves the connection to the enclosing one, as before. If a failed
  `StorageEngine.rollback()` inside a `transaction()` block discards its connection, the block raises
  an error rather than failing on the closed connection: the work done before the discard was rolled
  back, and a write made after it is outside the transaction and was saved. The last connection of a
  `":memory:"` database is kept, with a warning, since closing it would free the database; there a
  `transaction()` block around a failed rollback ends normally and commits what the rollback left.
  New `StorageEngine.current_conn` returns the thread's connection without opening one.
- `DocumentStore` now stores each document's `created_at`. It was never saved, so `find()`,
  `find_by_id()`, `update()`, `GET /docs/{collection}/{doc_id}` and the document queries reported the
  time of the read as `created_at`, a different value on every call. `update()` keeps the original
  value. An existing database gains the column on open; documents written before that report
  `created_at: null`.
- `X-Process-Time` is sent whether or not the rate limiter is on. It was set by the rate limiter, so
  `EDB_RATE_LIMIT_ENABLED=false` removed it.
- `PUT /kv/{key}`, `POST /docs/{collection}` and `PUT /docs/{collection}/{doc_id}` reject `NaN`,
  `Infinity` and `-Infinity` anywhere in the value or document with 422. Python's JSON parser accepts
  them although they are not valid JSON, so they were stored as invalid JSON and read back as `null`.
- `POST /sql/tables/{table}/insert`, `PUT /sql/tables/{table}/update`, `POST /graph/nodes` and
  `POST /graph/edges` reject `NaN`, `Infinity` and `-Infinity` anywhere in the written data or
  properties with 422, like the KV and document routes since #219. They were stored and read back as
  `null`. Core-layer writers (library/CLI callers) still accept them; that is the design question in
  #223 step 2, not this change. These routes also inherit the 100-level nesting limit the KV and
  document routes gained in #220, validating each written object as one value so the object itself
  counts toward the limit.
- `FullTextSearch.index_document()` indexes a field that holds `None` as empty text. It used `str()`,
  so the field was stored as the word `None`: a search for `none` matched the document and its result
  reported the field as `"None"` instead of `""`.
- `RBACManager.get_permissions()` returns a copy. Changing the returned set changed the role for the
  whole process.
- `DocumentStore.insert()` for an existing `doc_id` updates the document in place. It used
  `INSERT OR REPLACE`, which gave the document a new rowid and moved it to the end of `find()`, so a
  client paging through it could skip one document and see another twice. `find()` also orders by
  `rowid` now, so insertion order is stated by the query rather than left to the planner.
- `GraphStore.add_node()` for an existing `node_id` updates the node in place. It used
  `INSERT OR REPLACE`, which gave the node a new rowid and moved it to the end of `find_nodes()`, so a
  client paging through it could skip one node and see another twice.
- `KeyValueStore.set()` and `set_many()` raise `TypeError` for a key that is not a string. A `None`
  key added a new row on every call that nothing could read or delete, and `5` was stored as `"5"`.
- `GET /graph/nodes?label=` no longer scans every node: `_graph_nodes` gains an index on `label`,
  named `idx_graph_nodes_label`. The index is created on the next open of an existing database and
  changes no results.
- `RelationalStore.create_table()` raises `ValueError` (`POST /sql/tables` answers 400) when the
  table exists with other columns. It kept the old table and reported it as created.
- `GraphStore.add_edge()` and `POST /graph/edges` refuse an edge whose source or target node does
  not exist (#312): `add_edge()` raises `ValueError` naming the missing node and the route returns
  404 with that message. Before, the edge was stored with no node owning it, and a node created
  later under that id inherited it. `GraphStore.shortest_path()` returns `None` when either end does
  not exist; it returned `[x]` for `shortest_path(x, x)` with no node `x`. `GraphStore.delete_node()`
  deletes the node and its edges in one transaction, so an edge added from another connection at the
  same moment cannot be left pointing at the deleted node, and `add_edge()` raises `TypeError` for a
  source or target id that is not a `str`.
- The audit entries of the key-value, document, graph, SQL table, admin and eBot routes record the
  `username` beside the `user_id`. It was `null`.
- `GraphStore.find_nodes()` and `GraphStore.get_edges()` check their own arguments, as the
  `/graph/*` routes already did, so Python callers get an error instead of a wrong answer.
  `find_nodes()` takes an `int` `limit` from 1 to 2^63 - 1 and `offset` from 0 to 2^63 - 1, and
  raises `ValueError` otherwise (`TypeError` for a value that is not an `int`, or is a `bool`): a
  negative `limit` returned every node, a negative `offset` was ignored, and a value past 2^63 - 1
  raised `OverflowError`.
  `get_edges()` takes `direction` `"out"`, `"in"` or `"both"`: any other value, such as `"outgoing"`,
  was answered as `"both"`. Its annotation is now `Literal["out", "in", "both"]` instead of `str`, so
  code that passes a plain `str` variable no longer passes a type checker such as mypy.
- `RelationalStore.create_table()` (and `POST /sql/tables`, the `sql create_table` query) now writes
  `ColumnDefinition.default` into the table as a `DEFAULT` clause. It was ignored, so a row inserted
  without that column got `NULL` instead of the default. Text, numbers, booleans and bytes are
  accepted; any other default is rejected with `ValueError` before the table is created.
- `AuditLogger.verify_chain()` (and `GET /admin/audit/verify`) now detects a changed `username` or
  `ip_address` in an audit entry. Both were stored but left out of the entry's hash, so an edited
  entry was reported as intact. New entries are hashed over every stored field (hash version 2, kept
  in a new `hash_version` column); entries written before keep the old hash and still verify, and an
  existing log gets the column when it is opened. `get_logs()` and `GET /admin/audit` return each
  entry's `hash_version`. An eDB older than this change reports a log as tampered once a version 2
  entry is in it, so upgrade every copy that verifies a shared log before one that writes to it.
- `edb backup` now refuses a `--db` path that does not exist: it prints `No database at <path>` and
  exits 1. It used to open the path with `Database()`, which created a new empty database there, back
  that up to `--dest` and report `Backup created` with exit status 0.
- `RelationalStore.select()`, `update()` and `delete()` (and the `/sql` table routes and `sql` queries
  that use them) now match a `None` value in `where` against `NULL`. They wrote `col = ?` with a
  `None` parameter, which is never true in SQL, so `where={"age": None}` matched no rows. A `None`
  value is now written as `col IS NULL`.
- `edb shell` prints the column header and `(0 rows)` for a query that matches no rows, and
  `OK (affected: 0)` for statements such as `CREATE TABLE`. Both printed `OK (affected: -1)`, sqlite3's
  rowcount for statements it does not count.
- `RelationalStore.list_tables()`, `DocumentStore.list_collections()` and
  `FullTextSearch.list_indexes()` return names in name order. They had no `ORDER BY`.
- eBot's rule-based translator (`POST /ebot/query`) no longer lowercases names, keys and values.
  It matched its patterns against the lowercased text, so `find users where name=Ada` searched for
  `ada` and found nothing, and `get key Session-Token` looked up `session-token`. Keywords still
  match in any case.
- eBot's rule-based translator (`POST /ebot/query`) no longer degrades to quadratic matching on
  queries containing a long run of spaces (polynomial ReDoS). The `find`, `get key`, `insert` and
  `delete` patterns paired a lazy `(.+?)` with an adjacent `\s*`/`\s+`, so the engine retried every
  split of the run: a 5,000-space `find ... where ... =` query took ~81s of CPU, and `delete` ~160s.
  The patterns are now unambiguous and the same query is handled in well under a millisecond.
  Translation results are unchanged.
- `Database(":memory:")` is one database shared by every thread that uses it. Each thread got its own
  empty database, so data written in one thread was missing in another (`no such table`). This needs
  SQLite 3.36 or newer; with an older SQLite, opening `:memory:` raises `RuntimeError` saying so. It has
  no WAL, so while one thread has a write transaction open, a reader in another thread waits for it and
  raises `database is locked` after 5 seconds. The database belongs to one process: a child created
  with `os.fork()` gets a copy, not a shared database.
- `POST /sql/execute` refuses eDB's and SQLite's internal tables with 403, as the other SQL routes
  do (#278): an admin token could read every password hash (`SELECT password_hash FROM _edb_users`)
  or delete the audit log. A SQLite authorizer checks each table a statement reaches, however it is
  named. The route also refuses creating views and triggers (they would run later without the
  check), `ATTACH` and `DETACH`, `VACUUM` (which attaches a database to rebuild into; it returned 200
  before), and setting pragmas (schema lookups such as `table_info` still work); dropping an existing
  view or trigger is allowed. Each refusal is written to the audit log as `sql_execute_refused`, and
  `sql_execute` entries log the statement with surrounding whitespace removed. The table routes
  (`GET /sql/tables/{table_name}` and the `select`, `insert`, `update` and `delete` routes) refuse a
  view with 403, so a view over an internal table created by the `edb sql` CLI or an earlier release
  cannot serve it; views created that way can no longer be read through them. The table routes also
  run under the same check, so a trigger created that way that reaches an internal table (deleting
  audit entries, copying password hashes) makes the write fail with 403, audited as
  `sql_table_refused`, instead of running.
- The key-value, document, graph and SQL routes refuse a request body with an unknown field (422).
  It was ignored, so `{"value": 1, "tll": 60}` stored a key that never expired and `{"fliter": ...}`
  returned every document.
- `DocumentStore.insert_many()` writes every document or none (#360). Each document was inserted
  and committed on its own, so one that could not be stored (a `set` or `bytes` value) left the
  documents before it written, and inside `Database.transaction()` a caller that caught the error
  committed them. Every document is now encoded before anything is written, and the batch goes in
  one transaction, rolled back on any error, an interrupt included; inside `Database.transaction()`
  it runs in a savepoint of the caller's transaction. If that savepoint cannot be rolled back (a
  disk error during the undo), the caller's whole transaction is rolled back rather than the
  savepoint released, so a caller that catches the error and commits can never store a failed batch.
- `StorageEngine.close()` (and `Database.close()`) closes the connections of every thread, not only
  the calling thread's. A thread that uses the engine afterwards opens a new connection; for
  `:memory:` that is a new, empty database.
- An interrupt (`KeyboardInterrupt`, `SystemExit`) inside `Database.transaction()`,
  `KeyValueStore.set_many()` or the expired-key cleanup in `KeyValueStore.get_many()` rolls the work
  back and is re-raised (#359). They rolled back only on `Exception`, so an interrupt left the
  connection inside its savepoint: the interrupted writes stayed visible on that connection, and
  every later write on it looked saved and was never committed (the state #267 describes). Each
  savepoint is now also opened inside the protected block, as `GraphStore.delete_node()` opens its
  transaction, so an interrupt that lands just after it opens is undone too; if the `SAVEPOINT`
  itself fails, nothing is rolled back. The other stores already handled this.
- `PUT /kv/keys` returns 409 instead of storing an entry that could never be read over HTTP:
  `GET /kv/keys` lists keys, so an entry under the key `keys` could be written and deleted but not
  read back (#316). The key is reserved for writes over HTTP; `DELETE /kv/keys` still removes an
  entry stored before, and `keys/...` keys are unaffected. The store and eBot queries are unchanged.
- `GET /admin/audit/verify` answers a bad `last_id` or `head` with the standard 422 body, a list of
  errors with `loc`, `type` and `msg`, like every other 422 from the API (#350). Its two own checks
  (both or neither of `last_id` and `head`; `last_id` from 1 to 2^63 - 1) raised 422 with a plain
  string `detail`, which a client handling 422s generically would iterate character by character.
  The status code and the checks are the same; a request that breaks both now gets the range error
  only (`?last_id=0` with no `head`: before, "must be given together"). The query parameters are now one pydantic model,
  which FastAPI supports from 0.115, so the minimum FastAPI version is raised from 0.110 to 0.115.
- The API rate limiter: a 429 now carries the CORS headers, so a browser app on an allowed origin can
  read it instead of seeing a CORS error; browser preflight (`OPTIONS`) requests no longer count
  against the limit; and setting the system clock back no longer keeps clients locked out, since the
  window is measured on a monotonic clock. `CORSMiddleware` now runs outside `RateLimitMiddleware`, so
  preflight requests are answered by CORS and are not rate limited at all: an accepted trade-off, as
  they need no authentication and reach no route. `X-Process-Time` and the request log measure
  durations on the monotonic clock too.
- `DocumentStore.find()` stops reading once its page is full (#353): it read, decoded and filtered
  every document in the collection before it took `offset` and `limit`, so a page of 10 from a large
  collection cost as much as reading all of it. It now reads documents in order, in batches of 256
  through the collection index, applies the filters to each, and stops after `offset` + `limit`
  matches; `limit=0` reads nothing. The results are the same. Each batch is read in full before
  `filter_fn` runs, and documents appended during the call are not read, so the scan always ends
  (it is not a snapshot: a document inserted after the newest one was deleted can reuse its rowid
  and be read). A document after the end of the page is no longer decoded, so a corrupt one there no
  longer raises; one inside the page still does. A `limit` or `offset` that is not an `int` raises
  `TypeError`. This applies to `POST /docs/{collection}/find`, eBot's `find` and the query planner.
- `FullTextSearch` no longer lets an index name reach another index whose name differs only in case.
  SQLite table names ignore case, so `Articles` and `articles` shared one table: `drop_index("articles")`
  deleted the documents of `Articles`, `delete_document("articles", ...)` deleted from it, and
  `create_index("articles", ...)` was accepted (#307). `create_index()` now refuses such a name, and
  `drop_index()` and `delete_document()` refuse a name that maps to another index's table, with
  `ValueError`. Where a database already records two such names for one table, `index_document()`,
  `search()`, `delete_document()` and `drop_index()` refuse both until one is removed from
  `_fts_meta`. `create_index()`, `drop_index()`, `delete_document()` and `index_document()` each run
  in one write transaction (or in the caller's, inside `Database.transaction()`), so a failed call
  leaves no table or row behind and a failed re-index keeps the previous document. Two creates at the
  same time cannot both pass the check; inside `Database.transaction()` the second one gets
  `sqlite3.OperationalError: database is locked` rather than the `ValueError`;
  `drop_index()` still removes a table that has no `_fts_meta` row. `delete_document()` on an index
  that does not exist now raises `ValueError`, as `index_document()` does, instead of
  `sqlite3.OperationalError`: a caller catching `sqlite3.OperationalError` there should catch
  `ValueError` instead.

### Changed

- **Behavior change: `QueryPlanner.execute()` raises an error that is not the query's fault** (#367).
  It caught every exception and returned it as `success: false` with the exception's text, so a bug
  in eDB looked like a fault in the query, and `POST /ebot/query` answered it with a 400 and that
  text. It now reports only `sqlite3.Error` (no such table or column, a constraint, bad raw SQL),
  `ValueError` (a store's own check, such as a bad name or `ORDER BY`) and `OverflowError` (an
  integer above 2^63 - 1); any other exception is raised, and the route answers 500, after writing
  an `nl_query_failed` audit entry. A malformed `create_table` column (not an object, an unknown
  field or `col_type`, a name that is not a string) is checked first and reported as `Invalid column
  definition`. A document or key-value value that `json.dumps()` refuses (a set, an object: only a
  Python caller can pass one) is refused by `QueryParser` with the other unstorable values. Stored
  document or key data that is not valid JSON is raised, not reported: it is damage in the database.
  A locked or failing database, and stored text that is not valid UTF-8, are still reported as
  `success: false`, as SQLite raises them as an `sqlite3.Error`.
- **Behavior change: `GraphStore` defaults match the `/graph` routes** (#286). `traverse()` walks 1
  hop by default, as `POST /graph/traverse` does (it walked 10), and `get_edges()` returns edges in
  both directions by default, as `GET /graph/nodes/{node_id}/edges` does (it returned outgoing
  edges only). Python callers that relied on the old defaults must pass `depth=10` or
  `direction="out"`. `traverse()` also checks `depth` as the route does: `ValueError` below 1 (0 or
  a negative depth returned the start node alone) and `TypeError` for a value that is not an `int`.
- **Behavior change: prefix matching is now case-sensitive and literal** in `list_keys`,
  `GET /kv/keys?prefix=` and the `kv list` query, like `get()` and `delete()`. `prefix=user` no longer returns
  `User_2`, and `_` and `%` match only themselves. Callers that relied on ASCII case folding must
  pass the exact case.
- **Behavior change: `depth` on `POST /graph/traverse` and `ttl` on `PUT /kv/{key}` must be JSON
  numbers.** The first refuses a `depth` of `true`, `false`, `3.0` or `"3"`, and the second a `ttl` of
  `true`, `false` or `"5"`, with 422; they were converted, so `"depth": true` traversed one level and
  `"ttl": "5"` set a 5-second TTL (#303). A `ttl` of `5` or `1.5` is still accepted. A `kv set` query
  built through `QueryParser` refuses the same `ttl` values with `QueryParseError` (#305); eBot's
  rule-based translator never sets a `ttl`, so no HTTP route reaches this today.
- **Behavior change: one paging range on every route.** `limit` must be 1 to 1000 and `offset` 0 or
  more (at most 2^63 - 1) in the bodies of `POST /sql/tables/{table_name}/select` and
  `POST /docs/{collection}/find` too, as on `GET /sql/tables/{table_name}`, `GET /admin/audit` and
  `GET /graph/nodes`; anything else returns 422. The select body had no bounds, so `"limit": -1`
  returned every row, and the find body accepted `"limit": 0`. Leaving `limit` out still works as before.
  A caller that sent `"limit": -1` or a value above 1000 to get a whole table can leave `limit` out,
  which still returns every row, or page with `limit` at most 1000 and an increasing `offset`.
- **Behavior change: `limit` and `offset` in a request body must be JSON integers.** The bodies of
  `POST /sql/tables/{table_name}/select` and `POST /docs/{collection}/find` refuse `true`, `false`, `1.0`
  and `"2"` with 422; they were converted, so `"limit": true` returned one row and `"offset": "1"`
  skipped one (#299). Query strings are unchanged: `GET` routes still read `?limit=2`.
- **Behavior change: the paged GET routes refuse a `limit` or `offset` that is not a whole number**
  (#302). `GET /sql/tables/{table_name}`, `GET /kv/keys`, `GET /admin/audit` and `GET /graph/nodes`
  read `?limit=1.0` as 1, `?limit=1_0` as 10 and `?offset= 5` (with a space before or after) as 5;
  these are now refused with 422, as the JSON bodies refuse `1.0` (#299). A whole number, with an
  optional `+` or `-` sign or leading zeros, is accepted as before, and a negative one still gets the
  range error. Every refused value now gets the error type `value_error` ("must be a whole number"),
  including `5.`, `1e2`, `0x10`, words and an empty value, which were already refused with
  `int_parsing`.
- **Behavior change: `GET /kv/keys` returns one page of keys.** It takes `limit` (1 to 1000, default
  100) and `offset`, like the other GET routes, and returns keys in key order; it returned every key
  in one response and ignored both. A client that read every key in one call must now page with an
  increasing `offset` until a page has fewer than `limit` keys; each page reads the store as it is
  then, so keys written or expired during the walk can make it skip or repeat a key.
  `KeyValueStore.list_keys()` takes optional `limit` and `offset` (an `int` from 0 to 2^63 - 1;
  otherwise `ValueError`, or `TypeError` for a value that is not an `int`) and now always returns
  keys in key order; without `limit` it still returns every key. This changes the response of a
  published route, a breaking change under Semantic Versioning.
- **Behavior change: `POST /ebot/query` answers a failed query with an error status** (#349). When
  the translated query failed to parse or to run, the route answered 200 with the failure only in
  `result.success` and `result.error`, so a client checking the status code saw success. It now
  answers 422 if the query parser refuses the translated query and 400 if the store refuses it (a
  missing table, a value it cannot take), with the same body; an unexpected error is no longer
  caught, so it is a 500 and its message no longer reaches the client (it was returned in
  `result.error`). A query that runs is still 200, and so are the earlier refusals (text eBot
  cannot translate, a name or action the role may not use), which report `success: false`. The
  top-level `success` says the text was translated and `result.success` whether it ran, so a 400 or
  422 can carry `success: true` at the top; the published schema declares both 422 shapes.
- **Behavior change: the `kv list` query returns one page of keys.** `POST /ebot/query` "list keys",
  like a `{"type": "kv", "action": "list"}` query run through `QueryPlanner`, returns at most 100 keys,
  in key order; it returned every key in one response (#280). The result's `metadata` gives the page's
  `limit` and `offset` and `truncated`, true when more keys follow. The query takes `limit` (1 to 1000,
  default 100) and `offset` (0 to 2^63 - 1), as `GET /kv/keys` does, and refuses a value outside that
  range or one that is not an integer (`true`, `1.0` and `"50"` included). eBot's rule-based
  translator sets neither, so through `POST /ebot/query` only the first page can be read. A caller
  that read every key with one query must now page with an increasing `offset` until `truncated` is
  false. This changes the response of a published route, a breaking change under Semantic Versioning.
- **Behavior change: SQL `select` and document `find` queries return one page too.** `POST /ebot/query`
  "show all <table>" and "find <collection> where ...", like `select` and `find` queries run through
  `QueryPlanner`, return 100 rows or documents unless they set `limit` (up to 1000); they returned
  every match in one response (#298). The result's `metadata` gives `limit`, `offset` and
  `truncated`, as for `kv list` (a `select` keeps its `columns` there too), and the queries take and
  check `limit` and `offset` the same way. eBot's rule-based translator sets neither, so through
  `POST /ebot/query` only the first page can be read; `truncated` says when more matches exist.
  `RelationalStore.select()` and `DocumentStore.find()` are unchanged: without `limit` they still
  return every match. A `find` page bounds the response, not the work: `DocumentStore.find()` still
  reads and filters the whole collection before it pages, and a `raw` query is not paged
  (#353). This changes the response of a published route, a breaking change under Semantic
  Versioning.

## [3.0.1] - 2026-05-16

### Production Release — Unified EmbeddedOS-org v3.0.1

This is the synchronized production release across all 18 EmbeddedOS-org repos.

- Refreshed governance: LICENSE, NOTICE, CITATION.cff, SECURITY.md
- CI/CD pipelines hardened: release.yml, book-build.yml, video-build.yml, deploy-pages.yml
- Release artifacts produced for: Linux x64/arm64, macOS x64/arm64, Windows x64, Docker, plus per-repo embedded/mobile/extension targets
- mdBook documentation built and deployed to GitHub Pages
- Promo video rendered and attached as a release asset

## [3.0.0] - 2026-05-13

### Production Release — Unified EmbeddedOS-org v3.0.0

This is the synchronized production release across all 18 EmbeddedOS-org repos.

- Refreshed governance: LICENSE, NOTICE, CITATION.cff, SECURITY.md
- CI/CD pipelines hardened: release.yml, book-build.yml, video-build.yml, deploy-pages.yml
- Release artifacts produced for: Linux x64/arm64, macOS x64/arm64, Windows x64, Docker, plus per-repo embedded/mobile/extension targets
- mdBook documentation built and deployed to GitHub Pages
- Promo video rendered and attached as a release asset

All notable changes to eDB will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-04-03

### Added
- Core multi-model storage engine (relational, document, key-value) on SQLite
- JSON-based query DSL with parser and planner
- JWT authentication with access and refresh tokens
- Role-Based Access Control (RBAC) with admin, read_write, read_only roles
- AES-256 encryption at rest for sensitive fields
- Tamper-resistant audit logging with hash chain
- Input sanitization and SQL injection prevention
- REST API via FastAPI with endpoints for SQL, documents, key-value, auth, and admin
- AI/ebot natural language query translation (rule-based + optional LLM)
- Prompt injection detection for AI queries
- CLI with `serve`, `init`, `shell`, and `version` commands
- Pydantic-based configuration with environment variable support
- Comprehensive test suite (unit + integration)
- GitHub Actions CI pipeline
- Architecture documentation and API reference
- Contributing guidelines and security policy

