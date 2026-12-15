# eDB: Error handling

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Error model and codes

**Library.** Errors are Python exceptions. The engine passes `sqlite3` errors through and adds a few named types:

| Exception | Raised when | Defined in |
| --- | --- | --- |
| `sqlite3.OperationalError` (including "database is locked") | SQLite refuses, or a lock is held past the busy timeout; also raised by `Database.transaction()` when the block's connection was discarded or rolled back inside the block | [`src/edb/core/engine.py`](../../src/edb/core/engine.py), [`src/edb/core/database.py`](../../src/edb/core/database.py) |
| `StoredTextError` (subclass of `sqlite3.DataError`) | Stored text is not valid UTF-8 (damage in the database); the message leaves the stored text out | `src/edb/core/engine.py` |
| `FTSQueryError` (subclass of `ValueError`) | FTS5 refuses a malformed search query | [`src/edb/core/fts.py`](../../src/edb/core/fts.py) |
| `QueryParseError` | The query DSL object is invalid | [`src/edb/query/parser.py`](../../src/edb/query/parser.py) |
| `PermissionDeniedError` | A role lacks a permission | [`src/edb/auth/rbac.py`](../../src/edb/auth/rbac.py) |
| `LastAdminError` | A change would leave no active admin | [`src/edb/auth/users.py`](../../src/edb/auth/users.py) |
| `ValueError` | Invalid arguments, for example paging bounds ([`src/edb/core/paging.py`](../../src/edb/core/paging.py)) or JSON values with NaN, infinity or nesting deeper than 100 ([`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py)) | Several modules |
| `RuntimeError` | `:memory:` requested on SQLite older than 3.36; a requested startup admin cannot be created | `src/edb/core/engine.py`, [`src/edb/api/dependencies.py`](../../src/edb/api/dependencies.py) |

**HTTP service.** Route handlers map errors to HTTP status codes with a JSON `detail` field. Codes used in `src/edb/api/`: 400 (refused request or store refusal), 401 (missing, invalid, expired or revoked token), 403 (permission denied), 404 (missing table, document, key, node or user), 409 (conflict: a username already taken, a change that would remove the last active admin, or a key name reserved by a route), 422 (request validation; the handler in [`src/edb/api/app.py`](../../src/edb/api/app.py) returns a generic 422 when the rejected input cannot be encoded), 429 (rate limit, [`src/edb/api/middleware.py`](../../src/edb/api/middleware.py)) and 500 (unexpected errors and `StoredTextError`, which is treated as database damage rather than a bad request). The eBot route returns the eBot body with `result.success` false when the parser refuses a translated query ([`src/edb/api/routes/ebot.py`](../../src/edb/api/routes/ebot.py)).

**CLI.** [`src/edb/cli.py`](../../src/edb/cli.py) prints a one-line message and exits with:

| Command | Exit 0 | Exit 1 | Exit 2 |
| --- | --- | --- | --- |
| `edb backup` | Backup written | No database at the path | - |
| `edb restore` | Restored | Missing source, source is the target, source has live WAL writes, cannot write next to the target, cannot read the source, source is not a usable eDB backup | - |
| `edb check` | No view or trigger reaches internal tables | At least one does, or one cannot be checked | File missing or cannot be opened |

**Configuration.** Invalid settings stop the service at startup: an unknown eBot provider, the `openai` provider without its package or API key, or an audit key that is too short (validators in [`src/edb/config.py`](../../src/edb/config.py); [`tests/unit/test_unit_config_settings.py`](../../tests/unit/test_unit_config_settings.py)).

The codes are eDB-local. None follows the EC17 namespaced status and error contract.

## Timeouts and retries

| Mechanism | Value | Where |
| --- | --- | --- |
| SQLite busy timeout per connection | 5 s (`_BUSY_TIMEOUT`) | `src/edb/core/engine.py` |
| WAL switch on a new file | Retried every 10 ms until the busy timeout, then the error is raised | `_enable_wal()` in `src/edb/core/engine.py` |
| Optional LLM provider | 30 s timeout, 1 retry (overriding the client defaults) | [`src/edb/ebot/llm_translator.py`](../../src/edb/ebot/llm_translator.py) |
| Rate limit window | `EDB_RATE_LIMIT_REQUESTS` per `EDB_RATE_LIMIT_WINDOW_SECONDS` (defaults 100 per 60 s), monotonic clock | `src/edb/api/middleware.py`, `src/edb/config.py` |
| Revoked-token cleanup at startup | Skipped with a warning if the database is locked; tried again on the next start | `src/edb/api/dependencies.py` |

There is no retry of writes inside eDB. A route that has committed its change does not fail the response if the audit entry for it cannot be written: the failure is logged at ERROR so that a client does not retry, and repeat, a completed change. Events that change no data (a login, a refusal) fail the request if their audit entry cannot be written ([`tests/integration/test_api_audit_write_failure.py`](../../tests/integration/test_api_audit_write_failure.py)).

## Pass, fail and not run

ADR-208 says a timeout or a stub is never a pass. The test suites at 7726eac fall into two groups:

| Suite | What it exercises | ADR-208 reading |
| --- | --- | --- |
| [`tests/unit/`](../../tests/unit) (45 test files) | eDB modules directly | Evidence of the behaviour each test checks |
| [`tests/integration/`](../../tests/integration) (29 test files) | HTTP API through FastAPI test clients; multi-process WAL start | Evidence of the behaviour each test checks |
| [`tests/functional/test_functional_e2e.py`](../../tests/functional/test_functional_e2e.py) | Asserts that the last item of a literal list is `"commit"`; imports nothing from eDB | Stub: must not count as a pass |
| [`tests/performance/test_performance_benchmarks.py`](../../tests/performance/test_performance_benchmarks.py) | Times an empty loop | Stub: must not count as a pass |
| [`tests/simulation/test_emulation_simulation.py`](../../tests/simulation/test_emulation_simulation.py) | `test_nvram_crash_recovery` asserts a constant `True` | Stub: must not count as a pass |

`ci.yml` runs the functional suite as a required step and the performance suite with `continue-on-error: true`; [`run_all_tests.py`](../../run_all_tests.py) runs the functional, performance and simulation suites together with the unit suite. A green run therefore includes three stub suites.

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

- **Transactions**: `Database.transaction()` opens a savepoint; on any exception, including `KeyboardInterrupt` and `SystemExit`, it rolls back to the savepoint and re-raises. If the rollback itself fails, the outermost transaction discards the thread's connection so that later writes are not silently uncommitted (docstring and code in `src/edb/core/database.py`; [`tests/unit/test_unit_interrupts.py`](../../tests/unit/test_unit_interrupts.py), [`tests/unit/test_unit_memory_failed_rollback.py`](../../tests/unit/test_unit_memory_failed_rollback.py)).
- **Raw SQL transaction control**: the raw SQL route rolls back and refuses statements that leave a transaction open (`src/edb/api/routes/sql.py`).
- **Restore**: `edb restore` validates the copy before replacing the target and removes stale `-wal` and `-shm` files of the old database, so that they are not replayed over the restored data (`src/edb/cli.py`).
- **Crash and power loss**: recovery relies on SQLite's WAL journal. No eDB test cuts power or kills a writer mid-transaction; power-loss behaviour is not verified.
- **Damage detection**: `StoredTextError` on invalid stored text; `PRAGMA quick_check` on restore sources; `edb check` for views and triggers over internal tables.

## Logging

- Python `logging` with named loggers (`edb.api`, `edb.api.middleware`, `edb.core.engine`, `edb.core.keyvalue`, `edb.security.audit`, `edb.ebot.llm`); level from `EDB_LOG_LEVEL` (default `INFO`) set in the app lifespan (`src/edb/api/app.py`).
- `RequestLoggingMiddleware` logs method, path, status and duration for every request; the rate limiter adds an `X-Process-Time` header.
- The audit log (`_edb_audit_log`) is a separate, hash-chained record of queries, authentication events and admin actions ([`src/edb/security/audit.py`](../../src/edb/security/audit.py)).
- No metrics, traces or health states beyond `GET /health`, which returns `{"status": "healthy", "version": ...}` without checking the database.

## Current state

Errors are explicit and typed within eDB, with many fixes recorded by issue number in the source and covered by unit and integration tests. The error vocabulary is local (Python exceptions, HTTP codes, CLI exit codes). Three test suites are stubs that pass without exercising eDB.

## Target state (v10.2.1)

- Status and error codes follow EC17: stable namespaced codes, unknown-code handling, retryability and side effects stated; no success code on a failure path.
- Request outcomes for stored requests use the application statuses in architecture.md section 5.2 (received, authorized, accepted, executing, completed, rejected, expired, outcome unknown); a restart never authorizes replay.
- Health distinguishes process alive, service ready, stream fresh and workflow healthy (architecture.md section 5.1).
- Power-loss, outbox and provenance tests exist and run in `ci.yml` before eDB leaves library-only mode (EI09).
- Stub tests are removed or replaced by real tests, and skipped or timed-out tests are reported as not run, never as pass (ADR-208; EC06 negative test "skip, timeout, unavailable, incomplete, wrong profile never pass").

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| Three test suites are stubs that pass without exercising eDB, and CI and `run_all_tests.py` count them | Suite table above; `ci.yml` steps "Run functional tests" and "Run performance benchmarks"; `run_all_tests.py` | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| No power-loss or killed-writer test | No such test under `tests/`; `test_nvram_crash_recovery` is a stub | EI09 |
| Error codes do not follow EC17 | Codes listed above; contract index row EC17 | EI09 |
| `GET /health` reports healthy without checking the database or distinguishing readiness | `health_check()` in `src/edb/api/app.py`; architecture.md section 5.1 | EI19 |
