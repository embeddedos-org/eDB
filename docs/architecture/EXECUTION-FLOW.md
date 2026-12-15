# eDB: Execution flow

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Entry points

| Entry point | Defined in | What runs |
| --- | --- | --- |
| Library call | [`src/edb/core/database.py`](../../src/edb/core/database.py) | `Database(path)` creates a `StorageEngine`, opens a connection on the calling thread and creates the store tables |
| `edb serve [--host] [--port] [--db] [--reload]` | [`src/edb/cli.py`](../../src/edb/cli.py) | Resolves host, port and database path (flag, then `EDB_*`, then defaults `127.0.0.1:8000`, `edb_data.db`), exports them and runs uvicorn with the `edb.api.app:create_app` factory |
| `edb init [--db]` | `src/edb/cli.py` | Creates the database and the audit table |
| `edb shell [--db]` | `src/edb/cli.py` | Interactive SQL shell on the database |
| `edb backup --dest [--db]` | `src/edb/cli.py` | Online backup to a file |
| `edb restore SOURCE [--db]` | `src/edb/cli.py` | Validated restore through a temporary file |
| `edb check [--db]` | `src/edb/cli.py`, [`src/edb/core/schema_check.py`](../../src/edb/core/schema_check.py) | Read-only report of views and triggers that reach eDB's internal tables |
| `edb admin create --username [--password] [--db]` | `src/edb/cli.py` | Creates an admin user; prompts for the password when omitted |
| `edb version`, `python -m edb` | `src/edb/cli.py`, [`src/edb/__main__.py`](../../src/edb/__main__.py) | Prints the version; module entry calls `main()` |
| Container start | [`Dockerfile`](../../Dockerfile) | `edb serve` as user `edb`, database at `/data/edb.db` |
| UI prototype | [`package.json`](../../package.json) scripts; port in [`vite.config.ts`](../../vite.config.ts) | `npm run dev` (Vite on port 5178), `npm run build`, `npm test` |

## Main sequence diagrams

Service start (`edb serve`), from `src/edb/cli.py`, `src/edb/api/app.py` and `src/edb/api/dependencies.py`:

```mermaid
sequenceDiagram
  participant U as Operator
  participant C as edb CLI
  participant V as uvicorn
  participant F as create_app
  participant S as AppState
  participant E as StorageEngine
  U->>C: edb serve
  C->>C: resolve host, port, db path
  C->>V: run factory create_app
  V->>F: build app, middleware, routers
  V->>S: lifespan start
  S->>E: open Database (WAL for files)
  S->>S: users, revocation cleanup, RBAC, audit, optional admin
  S->>S: warn about views or triggers reaching internal tables
  V-->>U: serving
  U->>V: shutdown
  V->>S: lifespan end
  S->>E: close database
```

Authenticated write request (for example `PUT /kv/{key}`), from `src/edb/api/routes/kv.py` and `src/edb/api/dependencies.py`:

```mermaid
sequenceDiagram
  participant Cl as HTTP client
  participant M as Middleware (CORS, rate limit, logging)
  participant R as Route handler
  participant D as Auth dependency
  participant K as KeyValueStore
  participant A as AuditLogger
  Cl->>M: request with bearer token
  M->>R: forward (or 429 if over the limit)
  R->>D: require permission
  D->>D: verify JWT, check revocation, check role permission
  D-->>R: user claims (or 401 or 403)
  R->>K: set value
  K-->>R: committed
  R->>A: write audit entry after the commit
  R-->>Cl: 200 with result
```

## Build, test and release flow

| Workflow | Trigger | Jobs and what they do |
| --- | --- | --- |
| [`ci.yml`](../../.github/workflows/ci.yml) | Push to master, main, develop and `v*` tags; pull requests to master, main | `test`: Python 3.11, 3.12, 3.13 on ubuntu-22.04, macos-latest, windows-2022; ruff, mypy, unit tests with coverage, functional tests, performance tests (`continue-on-error: true`), Codecov upload. `integration`: Python 3.11 and 3.12 on Ubuntu. `build`: wheel, uploaded as `edb-wheel`. `release`: on `v*` tags, builds and creates a GitHub release |
| [`release.yml`](../../.github/workflows/release.yml) | Tags `v*.*.*` | `validate` (ruff, pytest, coverage report), `docker` (multi-arch image to GHCR), `pypi` (trusted publishing), `npm`, `release` (checksums, SBOMs, cosign bundles, GitHub release) |
| [`codeql.yml`](../../.github/workflows/codeql.yml), [`scorecard.yml`](../../.github/workflows/scorecard.yml) | Push, pull request, weekly schedule | Code scanning and OSSF Scorecard |
| [`nightly.yml`](../../.github/workflows/nightly.yml), [`weekly.yml`](../../.github/workflows/weekly.yml) | Cron | Full pytest run with coverage, extra scans, front-end type check and build |
| [`sync-release-branch.yml`](../../.github/workflows/sync-release-branch.yml) | Version tags | Moves the `release` branch to the tagged commit |
| [`linked-issue.yml`](../../.github/workflows/linked-issue.yml), [`auto-assign.yml`](../../.github/workflows/auto-assign.yml) | Pull requests | Linked-issue policy (organisation reusable workflow) and author assignment |
| [`book-build.yml`](../../.github/workflows/book-build.yml), [`video-build.yml`](../../.github/workflows/video-build.yml), [`deploy-pages.yml`](../../.github/workflows/deploy-pages.yml) | Docs paths, tags, releases, dispatch | Book PDF, promotional video, product page |

Coverage gates: `fail_under = 97` in [`.coveragerc`](../../.coveragerc) applies to the unit job; [`codecov.yml`](../../codecov.yml) sets a 100% project and patch target. These are configured gates, not a statement of achieved coverage; open issue [eDB#88](https://github.com/embeddedos-org/eDB/issues/88) tracks raising coverage.

Release evidence on record (GitHub Actions run list for `release.yml`, read 2026-12-15): all 19 recorded runs, from `v0.2.0-book` to `v1.9.0` including `v3.0.0` and `v3.0.1`, concluded `failure`. GitHub releases exist for several of these tags (for example `v3.0.1` and `v1.9.0`); which workflow or person created them is not verified. Two workflows react to version tags with a release job (`ci.yml` job `release` and `release.yml`).

The organisation allowlist (`governance/workflows.json` in `.github`) permits `ci.yml`, `pr-policy.yml`, `codeql.yml`, `scorecard.yml`, `scheduled.yml`, `release.yml` and `docs.yml`. Eight of eDB's twelve workflow files have other names, and `ci.yml` does not call the workflow guard or the approval gate ([eDB#431](https://github.com/embeddedos-org/eDB/issues/431)).

## Place in the end-to-end flow

| Stage | eDB role in the design | Current state |
| --- | --- | --- |
| 4 Native build, 5 Verification | Component build and tests in the owning repository's `ci.yml` | `ci.yml` builds the wheel and runs unit and integration tests |
| 6 Composition | Listed by embeddedos-stack | Listed in `ecosystem.json`; no component lock or profile entry verified |
| 7 Release | Component release record (EC07) through an allowlisted `release.yml` | `release.yml` exists; no successful run on record |
| 9 Deploy | `eos-eventd` adapter owner on the gateway (G profile) | Not implemented (EI19) |
| 10 Operate | Events, state and audit log; library mode until outbox, provenance and power-loss tests exist; "eDB manages host state, migration and backup" (architecture.md section 10) | Multi-model storage, an application audit log, `edb backup` and `edb restore` exist; events, outbox, tasks, provenance and schema migration do not (EI09) |

## Current state

eDB runs as an in-process library or as a single uvicorn process serving the FastAPI app. All work is synchronous SQLite access from request threads; there are no background workers, schedulers or message consumers. Key-value expiry is pruned on access or by explicit call, and revoked-token cleanup runs once at service start.

## Target state (v10.2.1)

- On the gateway, eDB runs in library mode inside `eos-eventd` and, optionally, `eos-contextd`; no separate eDB process is required (architecture.md section 5.1).
- Restart behaviour: a restart re-establishes the epoch, reads actual state and never replays commands (architecture.md section 5.2).
- CI: all jobs inside the seven allowlisted files; PR CI/CD after an approving review; required jobs with no `continue-on-error` and no `|| true` (EI18).
- Release: one release path through `release.yml` that produces a component release record (EC07) with typed evidence (ADR-208) and a signature from the release authority defined by ADR-205.

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No successful `release.yml` run is on record for any tag, and two workflows define a release job for version tags | `gh run list --workflow release.yml` (19 runs, all `failure`); `ci.yml` job `release`; `release.yml` job `release` | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Maturity wording without evidence: the GitHub release for `v1.4.0` is titled "eDB v1.4.0 — Production Ready", and `run_all_tests.py` prints "Running all production-ready tests", while the audited maturity is Alpha | `gh release list` (release `v1.4.0`); [`run_all_tests.py`](../../run_all_tests.py) | EI16 |
| Committed large media: a 22 MB marketing video is in the repository; EI18 asks for its removal with owner approval | [`docs/videos/edb_marketing.mp4`](../videos/edb_marketing.mp4) (22,581,701 bytes); EI18 acceptance criteria ("eDB about 22 MB") | EI18 |
| A step in the required `test` job is set to continue on error | `ci.yml` step "Run performance benchmarks" (`continue-on-error: true`) | EI18 |
| Workflow files outside the allowlist; no guard or approval gate | Workflow table above | [eDB#431](https://github.com/embeddedos-org/eDB/issues/431), EI18 |
| No gateway runtime role implemented (`eos-eventd`, outbox, restart reconciliation) | No such entry point in `src/edb/` | EI19, EI09 |
