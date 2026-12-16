# eDB: Error handling

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Error model and codes

**Library.** Errors are Python exceptions. The engine passes `sqlite3` errors through and adds named types:

| Exception | Raised when | Defined in |
| --- | --- | --- |
| `sqlite3.OperationalError` (including "database is locked") | SQLite refuses, or a lock is held past the busy timeout; also raised by `Database.transaction()` when the block's connection was discarded or rolled back inside the block | [`src/edb/core/engine.py`](../../src/edb/core/engine.py), [`src/edb/core/database.py`](../../src/edb/core/database.py) |
| `StoredTextError` (subclass of `sqlite3.DataError`) | Stored text is not valid UTF-8 (damage in the database); the message leaves the stored text out | `src/edb/core/engine.py` (`_decode_text`) |
| `FTSQueryError` (subclass of `ValueError`) | FTS5 refuses a malformed search query | [`src/edb/core/fts.py`](../../src/edb/core/fts.py) |
| `QueryParseError` | The query DSL object is invalid (unknown type or action, missing or non-JSON fields, paging out of bounds) | [`src/edb/query/parser.py`](../../src/edb/query/parser.py) |
| `PermissionDeniedError` | `RBACManager.check_permission()` finds the role lacks a permission | [`src/edb/auth/rbac.py`](../../src/edb/auth/rbac.py) |
| `LastAdminError` | A role change or deactivation would leave no active admin | [`src/edb/auth/users.py`](../../src/edb/auth/users.py) |
| `ValueError` | Invalid arguments: paging bounds ([`src/edb/core/paging.py`](../../src/edb/core/paging.py)), JSON values with NaN, infinity or nesting deeper than 100 ([`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py)), identifiers outside `[A-Za-z_][A-Za-z0-9_]*` (`relational.py`, `fts.py`), an empty `where` on update or delete, a password outside the policy (`validate_password_strength`) | Several modules |
| `RuntimeError` | `:memory:` requested on SQLite older than 3.36; a requested startup admin cannot be created | `src/edb/core/engine.py`, [`src/edb/api/dependencies.py`](../../src/edb/api/dependencies.py) |
| `UnifiedQueryResult(success=False, error=...)` | A store refuses a parsed DSL query; returned, not raised | [`src/edb/query/planner.py`](../../src/edb/query/planner.py) |
| `TranslationResult(error=...)` | eBot cannot translate the text ("Empty query", unrecognised phrase, provider failure); returned, not raised | [`src/edb/ebot/translator.py`](../../src/edb/ebot/translator.py), [`src/edb/ebot/llm_translator.py`](../../src/edb/ebot/llm_translator.py) |

**HTTP service.** Route handlers map errors to HTTP status codes with a JSON `detail` field:

| Code | Meaning in `src/edb/api/` |
| --- | --- |
| 200, 201 | Success; 201 for created users, documents, graph nodes and edges |
| 400 | Refused request or store refusal; eBot input with sanitizer warnings ("Query rejected"); eBot query the store refused (same body, `result.success` false) |
| 401 | Missing, invalid, expired or revoked token; wrong credentials at login |
| 403 | The role lacks the route's permission |
| 404 | Missing table, document, key, node or user |
| 409 | A username already taken, a change that would remove the last active admin, or the key name `keys` reserved by `GET /kv/keys` |
| 422 | Request validation; the handler in [`src/edb/api/app.py`](../../src/edb/api/app.py) returns a generic 422 when the rejected input cannot be encoded; eBot query the parser refused (eBot body, `result.success` false) |
| 429 | Rate limit ([`src/edb/api/middleware.py`](../../src/edb/api/middleware.py)) |
| 500 | Unexpected errors, and `StoredTextError`, which is treated as database damage rather than a bad request |

On `POST /ebot/query` a translation that fails, or a translation the sanitizer refuses for the caller's role, is answered 200 with `success: false` and an `error` field ([`src/edb/api/routes/ebot.py`](../../src/edb/api/routes/ebot.py)). The top-level `success` reports the translation and `result.success` the execution.

**CLI.** [`src/edb/cli.py`](../../src/edb/cli.py) prints a one-line message and ends with:

| Command | Exit 0 | Exit 1 | Exit 2 |
| --- | --- | --- | --- |
| `edb backup` | Backup written | No database at the path | - |
| `edb restore` | Restored | Missing source, source is the target, source has live WAL writes, cannot write next to the target, cannot read the source, source is not a usable eDB backup | - |
| `edb check` | No view or trigger reaches internal tables | At least one does, or one cannot be checked | File missing or cannot be opened |
| `edb admin create` | Admin created; also when it prints a refusal (passwords differ, password outside the policy, an admin already exists) | - | - |
| `edb init`, `edb version` | Done | Uncaught exception (Python default) | - |

**Configuration.** Invalid settings stop the service at startup: an unknown eBot provider, the `openai` provider without its package or API key, an audit key that is too short, or `EDB_CREATE_ADMIN` without valid admin settings (validators and `check_admin_settings()` in [`src/edb/config.py`](../../src/edb/config.py); [`tests/unit/test_unit_config_settings.py`](../../tests/unit/test_unit_config_settings.py)).

The codes are eDB-local. None follows the EC17 namespaced status and error contract, and two paths above answer with a success status while reporting a refusal (the eBot translation path and `edb admin create`); EC17's negative test is "success code on failure path".

```mermaid
flowchart TD
  err["error inside eDB"] --> kind{"where"}
  kind -->|"library"| exc["Python exception: sqlite3 errors, StoredTextError, FTSQueryError, ValueError, RuntimeError"]
  kind -->|"query layer"| res["UnifiedQueryResult success false"]
  kind -->|"HTTP route"| http{"mapped status"}
  http --> c4["400, 401, 403, 404, 409, 422, 429"]
  http --> c5["500 for StoredTextError and unexpected errors"]
  http --> c2["200 with success false on eBot translation refusal"]
  kind -->|"CLI"| cli["exit 0, 1 or 2 with one-line message"]
  kind -->|"settings"| cfg["validation error at startup"]
```

## Timeouts and retries

| Mechanism | Value | Where |
| --- | --- | --- |
| SQLite busy timeout per connection | 5 s (`_BUSY_TIMEOUT`) | `src/edb/core/engine.py` |
| WAL switch on a new file | Retried every 10 ms until the busy timeout, then the error is raised | `_enable_wal()` in `src/edb/core/engine.py` |
| Optional LLM provider | 30 s timeout, 1 retry (overriding the client defaults) | `src/edb/ebot/llm_translator.py` |
| Standalone page AI call | 15 s (`AbortSignal.timeout(15000)`) | [`browser/edb.html`](../../browser/edb.html) |
| Rate limit window | `EDB_RATE_LIMIT_REQUESTS` per `EDB_RATE_LIMIT_WINDOW_SECONDS` (defaults 100 per 60 s), monotonic clock | `src/edb/api/middleware.py`, `src/edb/config.py` |
| Access and refresh token lifetime | `EDB_JWT_ACCESS_EXPIRE_MINUTES`; `EDB_JWT_REFRESH_EXPIRE_DAYS` (default 7) | `src/edb/config.py`, [`src/edb/auth/jwt_handler.py`](../../src/edb/auth/jwt_handler.py) |
| Revoked-token cleanup at startup | Skipped with a warning if the database is locked; tried again on the next start | `src/edb/api/dependencies.py` |

There is no retry of writes inside eDB. A route that has committed its change does not fail the response if the audit entry for it cannot be written: the failure is logged at ERROR so that a client does not retry, and repeat, a completed change. Events that change no data (a login, a refusal) fail the request if their audit entry cannot be written ([`tests/integration/test_api_audit_write_failure.py`](../../tests/integration/test_api_audit_write_failure.py)).

## Pass, fail and not run

ADR-208 says a timeout or a stub is never a pass. The test suites at 7726eac:

| Suite | What it exercises | Where it runs | ADR-208 reading |
| --- | --- | --- | --- |
| [`tests/unit/`](../../tests/unit) (45 files) | eDB modules directly | `ci.yml` job `test`; `nightly.yml`; `weekly.yml`; `release.yml` job `validate` | Evidence of the behaviour each test checks |
| [`tests/integration/`](../../tests/integration) (29 files) | HTTP API through FastAPI test clients; multi-process WAL start | `ci.yml` job `integration`; full runs in `nightly.yml`, `weekly.yml`, `release.yml` | Evidence of the behaviour each test checks |
| [`tests/functional/test_functional_e2e.py`](../../tests/functional/test_functional_e2e.py) | Asserts that the last item of a literal list is `"commit"`; imports nothing from eDB | `ci.yml` job `test` (required step); `run_all_tests.py` | Stub: must not count as a pass |
| [`tests/performance/test_performance_benchmarks.py`](../../tests/performance/test_performance_benchmarks.py) | Times an empty loop | `ci.yml` job `test` with `continue-on-error: true`; `run_all_tests.py` | Stub: must not count as a pass |
| [`tests/simulation/test_emulation_simulation.py`](../../tests/simulation/test_emulation_simulation.py) | `test_nvram_crash_recovery` asserts a constant `True` | Full `pytest` runs; `run_all_tests.py` | Stub: must not count as a pass |
| [`src/__tests__/smoke.test.tsx`](../../src/__tests__/smoke.test.tsx) | Renders the UI prototype | No workflow | Not run |
| [`tests_backup/`](../../tests_backup/test_database.py) (15 files) | Older module tests | Outside `testpaths`; no workflow | Not run |

A green `ci.yml` or `run_all_tests.py` run therefore includes three stub suites ([eDB#435](https://github.com/embeddedos-org/eDB/issues/435)).

## Recovery and rollback

Transaction outcome in `Database.transaction()`, from the docstring and code in `src/edb/core/database.py`:

```mermaid
flowchart TD
  start["transaction() block starts: open savepoint"] --> body["run block"]
  body -->|"no exception"| commit["work kept; committed when the outermost transaction ends"]
  body -->|"any exception, including KeyboardInterrupt"| rb["roll back to savepoint"]
  rb -->|"rollback succeeds"| reraise["re-raise the exception"]
  rb -->|"rollback fails"| discard["outermost transaction discards the thread's connection"]
  discard --> reraise
```

- **Transactions**: `Database.transaction()` opens a savepoint; on any exception, including `KeyboardInterrupt` and `SystemExit`, it rolls back to the savepoint and re-raises. If the rollback itself fails, the outermost transaction discards the thread's connection so that later writes are not silently uncommitted ([`tests/unit/test_unit_interrupts.py`](../../tests/unit/test_unit_interrupts.py), [`tests/unit/test_unit_memory_failed_rollback.py`](../../tests/unit/test_unit_memory_failed_rollback.py)).
- **Batch writes**: `RelationalStore.insert_many()`, `DocumentStore.insert_many()` and `KeyValueStore.set_many()` each run as one transaction, or as a savepoint inside the caller's transaction (`_kv_batch` for key-value), so a failing item leaves none of the batch written.
- **Raw SQL transaction control**: the raw SQL route rolls back and refuses statements that leave a transaction open (`_RawSQLGuard` in `src/edb/api/routes/sql.py`).
- **Restore**: `edb restore` validates the copy before replacing the target and removes stale `-wal` and `-shm` files of the old database, so that they are not replayed over the restored data (`src/edb/cli.py`).
- **Crash and power loss**: recovery relies on SQLite's WAL journal. No eDB test cuts power or kills a writer mid-transaction; power-loss behaviour is not verified.
- **Damage detection**: `StoredTextError` on invalid stored text; `PRAGMA quick_check` on restore sources; `edb check` and the startup warning for views and triggers over internal tables; `GET /admin/audit/verify` for the audit chain.

## Logging

- Python `logging` with named loggers (`edb.api`, `edb.api.middleware`, `edb.core.engine`, `edb.core.keyvalue`, `edb.security.audit`, `edb.ebot.llm`); level from `EDB_LOG_LEVEL` (default `INFO`) set in the app lifespan (`src/edb/api/app.py`).
- `RequestLoggingMiddleware` logs method, path, status and duration for every request; the rate limiter adds an `X-Process-Time` header.
- The audit log (`_edb_audit_log`) is a separate, hash-chained record of queries, authentication events, admin actions and eBot events such as `ebot_injection_attempt`, `nl_query_executed` and `nl_query_failed` ([`src/edb/security/audit.py`](../../src/edb/security/audit.py), `src/edb/api/routes/ebot.py`).
- No metrics, traces or correlation IDs; `GET /health` returns `{"status": "healthy", "version": ...}` without checking the database.

## Current state

Errors are explicit and typed within eDB, with many fixes recorded by issue number in the source and covered by unit and integration tests. The error vocabulary is local (Python exceptions, HTTP codes, CLI exit codes). Three test suites are stubs that pass without exercising eDB, and two suites are never run.

## Target state (v10.2.1)

- Status and error codes follow EC17: stable namespaced codes, unknown-code handling, retryability and side effects stated; no success code on a failure path.
- Request outcomes for stored requests use the application statuses in architecture.md section 5.2 (received, authorized, accepted, executing, completed, rejected, expired, outcome unknown); a restart never authorizes replay.
- Health distinguishes process alive, service ready, stream fresh and workflow healthy (architecture.md section 5.1).
- flow F11 negative acceptance ("full store, crash/restart, duplicate") and the "Events and state" catalog acceptance ("full disk, backup/restore, migration") have tests in `ci.yml` before eDB leaves library-only mode (EI09).
- Stub tests are removed or replaced by real tests, and skipped or timed-out tests are reported as not run, never as pass (ADR-208; EC06 negative test "skip, timeout, unavailable, incomplete, wrong profile never pass"; EI28).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| Three test suites are stubs that pass without exercising eDB, and CI and `run_all_tests.py` count them | Suite table above; `ci.yml` steps "Run functional tests" and "Run performance benchmarks"; `run_all_tests.py` | [eDB#435](https://github.com/embeddedos-org/eDB/issues/435), EI28 |
| No power-loss, killed-writer or full-disk test | No such test under `tests/`; `test_nvram_crash_recovery` is a stub | EI09 |
| Error codes do not follow EC17, and two paths answer with a success status while reporting a refusal | Codes listed above; contract index row EC17 | EI09, EI19, EI28 |
| `GET /health` reports healthy without checking the database or distinguishing readiness | `health_check()` in `src/edb/api/app.py`; architecture.md section 5.1 | EI19 |
| No correlation ID in logs or audit entries, although register E03 names an eDB trace contract | Logging section above | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (see [DATA-FLOW.md](DATA-FLOW.md#gaps)) |
