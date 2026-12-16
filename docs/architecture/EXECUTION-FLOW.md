# eDB: Execution flow

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Entry points

| Entry point | Defined in | What runs |
| --- | --- | --- |
| Library call | [`src/edb/core/database.py`](../../src/edb/core/database.py) | `Database(path)` creates a `StorageEngine`, opens a connection on the calling thread and creates the store tables (kv, fts, graph, sql, docs in that order) |
| `edb serve [--host] [--port] [--db] [--reload]` | [`src/edb/cli.py`](../../src/edb/cli.py) `_cmd_serve` | Resolves host, port and database path (flag, then `EDB_*`, then defaults `127.0.0.1:8000`, `edb_data.db`), exports them and runs uvicorn with the `edb.api.app:create_app` factory |
| `edb init [--db]` | `_cmd_init` | Creates the database and the audit table |
| `edb shell [--db]` | `_cmd_shell` | Interactive loop: SQL statements, `.tables`, `.collections`, `.graph`, `exit` |
| `edb backup --dest [--db]` | `_cmd_backup` | `StorageEngine.backup(dest)` (online backup) |
| `edb restore SOURCE [--db]` | `_cmd_restore` | Validated restore through a temporary file |
| `edb check [--db]` | `_cmd_check`, [`src/edb/core/schema_check.py`](../../src/edb/core/schema_check.py) | Read-only report of views and triggers that reach eDB's internal tables |
| `edb admin create --username [--password] [--db]` | `_cmd_admin_create` | Creates an admin user; prompts for the password when omitted |
| `edb version`, `python -m edb` | `_cmd_version`, [`src/edb/__main__.py`](../../src/edb/__main__.py) | Prints the version; the module entry calls `main()` |
| Container start | [`Dockerfile`](../../Dockerfile) | `edb serve` as user `edb`, database under `/data`, port 8000; settings from `EDB_*` environment variables |
| UI prototype | [`package.json`](../../package.json) scripts; port in [`vite.config.ts`](../../vite.config.ts) | `npm run dev` (Vite on port 5178), `npm run build` (`tsc && vite build`), `npm test` (`vitest run`) |
| Standalone page | [`browser/edb.html`](../../browser/edb.html) | Opened from disk; no server |
| Media and docs builds | [`promo/`](../../promo/promo_scene.py), [`docs/book/book.md`](../book/book.md) | Run only inside `video-build.yml` and `book-build.yml` |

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
  S->>S: UserManager, TokenBlacklist.cleanup_expired, RBACManager, AuditLogger, optional admin
  S->>S: find_internal_reach: warn about views or triggers reaching internal tables
  V-->>U: serving
  U->>V: shutdown
  V->>S: lifespan end
  S->>E: close database
```

Authenticated write request (for example `PUT /kv/{key}`), from `src/edb/api/routes/kv.py` and `src/edb/api/dependencies.py`:

```mermaid
sequenceDiagram
  participant Cl as HTTP client
  participant M as Middleware (rate limit, CORS, logging)
  participant R as Route handler
  participant D as require_permission
  participant K as KeyValueStore
  participant A as AuditLogger
  Cl->>M: request with bearer token
  M->>R: forward (or 429 if over the limit)
  R->>D: db:write
  D->>D: verify JWT, check revocation, check role permission
  D-->>R: user claims (or 401 or 403)
  R->>K: set value
  K-->>R: committed
  R->>A: write audit entry after the commit
  R-->>Cl: 200 with result
```

Restore (`edb restore SOURCE --db TARGET`), from `_cmd_restore` in `src/edb/cli.py` and `StorageEngine.backup_problem()` in `src/edb/core/engine.py`:

```mermaid
sequenceDiagram
  participant O as Operator
  participant C as edb restore
  participant T as Temporary file next to target
  participant P as backup_problem
  participant F as Target database
  O->>C: edb restore SOURCE --db TARGET
  C->>C: refuse missing source, source equal to target, live -wal on source
  C->>T: copy source
  C->>P: read-only open, quick_check, eDB table present, no live -wal
  P-->>C: problem or none
  alt problem found
    C-->>O: exit 1 with the reason, target unchanged
  else usable backup
    C->>F: replace target with the copy
    C->>F: remove old -wal and -shm
    C-->>O: exit 0
  end
```

## Build, test and release flow

| Workflow | Trigger | Jobs, commands and outputs |
| --- | --- | --- |
| [`ci.yml`](../../.github/workflows/ci.yml) | Push to master, main, develop and `v*` tags; pull requests to master, main | `test` (Python 3.11, 3.12, 3.13 on ubuntu-22.04, macos-latest, windows-2022): `ruff check .`, `mypy . --ignore-missing-imports --no-strict-optional`, `pytest tests/unit/ --cov=.`, `pytest tests/functional/`, `pytest tests/performance/ --benchmark-json=benchmark.json` (`continue-on-error: true`), Codecov upload. `integration` (3.11, 3.12 on Ubuntu): `pytest tests/integration/ --cov=. --cov-fail-under=0`, Codecov upload. `build`: `python -m build`, artifact `edb-wheel` (90 days). `release` (on `refs/tags/v*`): `python -m build`, `softprops/action-gh-release` with `dist/*` |
| [`release.yml`](../../.github/workflows/release.yml) | Tags `v*.*.*`, `v*.*.*-*` | `validate`: `ruff check src/ tests/`, `pytest --cov=edb tests/`, `coverage report`. `docker`: QEMU, Buildx, multi-arch push to GHCR. `pypi`: trusted publishing. `npm`: `npm ci`, `npm run build`, `npm publish` when a token is set. `release`: checksums, CycloneDX and SPDX SBOMs (`anchore/sbom-action`), cosign bundles, GitHub release |
| [`codeql.yml`](../../.github/workflows/codeql.yml) | Push, pull request, Mondays 05:30 UTC | `analyze`: `pip install -e ".[dev]"`, CodeQL init, autobuild, analyze |
| [`scorecard.yml`](../../.github/workflows/scorecard.yml) | Push, Mondays 06:00 UTC, dispatch | `analysis`: OSSF Scorecard, SARIF upload |
| [`nightly.yml`](../../.github/workflows/nightly.yml) | Daily 03:00 UTC, dispatch | `nightly`: `ruff check src/ tests/`, `mypy src/edb/`, full `pytest --cov=edb`, extra scans. `frontend`: `npm ci`, `npx tsc --noEmit`, `npm run build` |
| [`weekly.yml`](../../.github/workflows/weekly.yml) | Sundays 06:00 UTC, dispatch | `full-test`: full `pytest --cov=edb --tb=long`, extra scans. `frontend`: `npm ci`, `npx tsc --noEmit`, `npm run build` |
| [`sync-release-branch.yml`](../../.github/workflows/sync-release-branch.yml) | Tags `vX.Y.Z` and `vX.Y.Z-rc.N` | `sync`: moves the `release` branch to the tagged commit |
| [`linked-issue.yml`](../../.github/workflows/linked-issue.yml) | Pull requests | `policy`: calls `embeddedos-org/.github/.github/workflows/linked-issue-policy.yml` at a pinned SHA |
| [`auto-assign.yml`](../../.github/workflows/auto-assign.yml) | Pull requests | `assign`: `toshimaru/auto-author-assign@v2.1.1` |
| [`book-build.yml`](../../.github/workflows/book-build.yml) | `docs/book/**` pushes and pull requests, `v*` tags, releases, dispatch | `validate`, `build-pdf` (Pandoc, Eisvogel 2.4.0), `attach-to-release` (tags and releases), `dev-release` (master pushes: prerelease `dev-latest`), `summary` |
| [`video-build.yml`](../../.github/workflows/video-build.yml) | `promo/**` pushes, published releases, dispatch | `render-video`: Manim render, artifact `eDB-promo-video`, attach to the release |
| [`deploy-pages.yml`](../../.github/workflows/deploy-pages.yml) | `docs/site/**` pushes to master, dispatch | `deploy`: GitHub Pages from `docs/site/` |

Coverage gates: `fail_under = 97` in [`.coveragerc`](../../.coveragerc) applies to the unit job; [`codecov.yml`](../../codecov.yml) sets a 100% project and patch target. These are configured gates, not a statement of achieved coverage; open issue [eDB#88](https://github.com/embeddedos-org/eDB/issues/88) tracks raising coverage.

Release evidence on record (GitHub Actions run list for `release.yml`, read 2026-12-15): all 19 recorded runs, from `v0.2.0-book` to `v1.9.0` including `v3.0.0` and `v3.0.1`, concluded `failure`. GitHub releases exist for several of these tags (for example `v3.0.1` and `v1.9.0`); which workflow or person created them is not verified. Five jobs can create or change a GitHub release: `ci.yml` job `release`, `release.yml` job `release`, `book-build.yml` jobs `attach-to-release` and `dev-release` (the `dev-latest` prerelease), and `video-build.yml` job `render-video` (attaches to a published release).

The organisation allowlist (`governance/workflows.json` in `.github`) permits `ci.yml`, `pr-policy.yml`, `codeql.yml`, `scorecard.yml`, `scheduled.yml`, `release.yml` and `docs.yml`. Eight of eDB's twelve workflow files have other names, and `ci.yml` does not call the workflow guard or the approval gate ([eDB#431](https://github.com/embeddedos-org/eDB/issues/431)).

```mermaid
flowchart LR
  pr["pull request"] --> ci["ci.yml: test, integration, build"]
  pr --> cq["codeql.yml"]
  pr --> li["linked-issue.yml, auto-assign.yml"]
  push["push to master"] --> ci
  push --> bb["book-build.yml: dev-release"]
  push --> dp["deploy-pages.yml"]
  tag["tag v*"] --> cir["ci.yml: release"]
  tag --> rel["release.yml: validate, docker, pypi, npm, release"]
  tag --> srb["sync-release-branch.yml"]
  tag --> bba["book-build.yml: attach-to-release"]
  pub["release published"] --> vb["video-build.yml"]
  cron["schedule"] --> ng["nightly.yml, weekly.yml, codeql.yml, scorecard.yml"]
```

## Place in the end-to-end flow

| Stage | eDB role in the design | Current state |
| --- | --- | --- |
| 4 Native build (EP4) | Component build through the owner's native tool; ebuild adapters drive native tools | `python -m build` in `ci.yml` job `build`; no ebuild plan or adapter call |
| 5 Verification (EP5) | Owner tests in `ci.yml`, typed receipts (EC06) | Unit and integration suites run; three stub suites are counted as passes ([eDB#435](https://github.com/embeddedos-org/eDB/issues/435)); no typed receipts |
| 6 Composition | Listed by embeddedos-stack in a component lock and profile | Listed in `ecosystem.json`; no component lock or profile entry verified |
| 7 Release (EP6) | Component release record (EC07) through one allowlisted `release.yml` | `release.yml` exists; no successful run on record; five jobs touch releases ([eDB#436](https://github.com/embeddedos-org/eDB/issues/436)) |
| 9 Deploy | `eventd` adapter owner on the gateway G profile ("eDB (`eventd` adapter)", stage 9 owning repos) | Not implemented (EI19) |
| 10 Operate | "eDB (events, state, audit log)" (stage 10 owning repos); library mode until outbox, provenance and power-loss tests exist; "eDB manages host state, migration and backup" (architecture.md section 10) | Multi-model storage, an application audit log, `edb backup` and `edb restore` exist; events, outbox, tasks, provenance and schema migration do not (EI09) |
| 11 Update and recovery | Not listed among stage 11 owning repos; register HW19 ("Security epoch / data migration", owner "eBoot/eSec/eDB") and diagram `07-update-feedback.mmd` node `REC` ("Authorized recovery, migration or restricted mode") give eDB a data-migration share | No migration mechanism; gap below |
| 12 Feedback and change | Issues, triage and ADRs in the owning repository | GitHub issues in eDB (for example [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)); no `decisions/` directory |

### Build DAG (diagram 05)

`diagrams/05-build-dag.mmd` has nodes for firmware, Linux image, model and hardware builds. eDB is a host component that would enter the gateway's "Linux image, optional profile" node (`OS`) as a pinned Python package and then "Declared test suites + artifact manifests" (`VERIFY`), "Release candidate + SBOM + provenance" (`REL`), "Independent review and signature" (`APPROVE`) and "Published release + exact compatibility record" (`LOCK`). Today its build runs only in its own `ci.yml` and `release.yml`; no exact lock, artifact manifest or independent signature step exists.

```mermaid
flowchart LR
  res["RES: resolve project, target, exact lock"] --> env["ENV: pinned host, tools, SDK"]
  env --> os["OS: Linux image, gateway profile; eDB wheel as a pinned package (target)"]
  os --> ver["VERIFY: eDB unit and integration suites; typed receipts (target)"]
  ver --> rel["REL: release candidate, SBOM, provenance; release.yml defines SBOM and checksums"]
  rel --> app["APPROVE: independent review and signature (target)"]
  app --> lock["LOCK: published release and compatibility record (target)"]
```

Caption: target placement; today only the `VERIFY` work (eDB `ci.yml`) and a release job definition exist.

### Update and feedback loop (diagram 07)

| Diagram 07 node | eDB part |
| --- | --- |
| `INC` Operate: observed incident or new requirement | Issues in eDB; no runtime health or incident record (`GET /health` reports only status and version) |
| `TEST` Build, affected tests and evidence in allowlisted workflows | `ci.yml` (allowlisted name); eight non-allowlisted workflow files (EI18, [eDB#431](https://github.com/embeddedos-org/eDB/issues/431)) |
| `APPROVE` Approving review and release signature | `CODEOWNERS` review; cosign keyless signing defined in `release.yml`, never completed |
| `REC` Authorized recovery, migration or restricted mode | `edb restore` (validated restore); no schema migration ([eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| `COMMIT` Confirm compatible set and maintenance ledger EI12 | Not applicable to eDB alone (embeddedos-stack) |

### Qualification lanes (diagram 08)

| Lane node | eDB evidence needed | State |
| --- | --- | --- |
| `E0` G0: inventory, contracts, ownership, security track EI15, claims EI16 | Truthful status and claims; owners named | Audited maturity Alpha; public descriptions conflict with the design (see [README.md](README.md#gaps)) |
| `E2` G3-G4: identity, link, lifecycle | architecture.md section 12.1 lists eDB under G3 with EI08, EI09, EI19, EI20, EI21, EI30: authenticated events, replay and freshness, offline, outbox and restart | Not started |
| `G5` real AI, AI profile only | eDB listed for G5 with EI09, EI20 (context for the AI profile) | Not started |
| `E5` G9: profile expansion | Register G9 entries (D04, D09, J11 and others) | Not started |

## Current state

eDB runs as an in-process library or as a single uvicorn process serving the FastAPI app. Store calls are synchronous SQLite access on the calling thread; route handlers declared with `def` run in FastAPI's thread pool. There are no background workers, schedulers or message consumers. Key-value expiry is applied on read or by explicit call, and revoked-token cleanup runs once at service start.

## Target state (v10.2.1)

- On the gateway, eDB runs in library mode inside `eos-eventd` and, optionally, `eos-contextd`; no separate eDB process is required (architecture.md section 5.1). `eos-eventd` starts after storage recovery and before `eos-apid` (baseline diagram `04-daemon-readiness.mmd`).
- Restart behaviour: a restart re-establishes the epoch, reads actual state and never replays commands (architecture.md section 5.2).
- CI: all jobs inside the seven allowlisted files; PR CI/CD after an approving review; required jobs with no `continue-on-error` and no `|| true` (EI18).
- Release: exactly one tag-triggered release path in `release.yml` that produces an EC07 component manifest, checksums, SBOM and provenance, signed under the authority ADR-205 defines (EI27).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No successful `release.yml` run is on record for any tag, and five jobs in four workflows create or change GitHub releases | `gh run list --workflow release.yml` (19 runs, all `failure`); jobs listed above | [eDB#436](https://github.com/embeddedos-org/eDB/issues/436), EI27 |
| Maturity wording without evidence: the GitHub release for `v1.4.0` is titled "eDB v1.4.0 — Production Ready", and `run_all_tests.py` prints "Running all production-ready tests", while the audited maturity is Alpha | `gh release list` (release `v1.4.0`); [`run_all_tests.py`](../../run_all_tests.py) | EI16 |
| Committed large media: a 22 MB marketing video is in the repository; EI18 asks for its removal with owner approval | [`docs/videos/edb_marketing.mp4`](../videos/edb_marketing.mp4) (22,581,701 bytes); EI18 acceptance criteria ("eDB about 22 MB") | EI18 |
| A step in the required `test` job is set to continue on error | `ci.yml` step "Run performance benchmarks" (`continue-on-error: true`) | EI18 |
| Workflow files outside the allowlist; no guard or approval gate | Workflow table above | [eDB#431](https://github.com/embeddedos-org/eDB/issues/431), EI18 |
| The UI smoke test is not run by any workflow | `src/__tests__/smoke.test.tsx`; no `npm test` or `vitest` in `.github/workflows/` | EI28 |
| No gateway runtime role implemented (`eos-eventd`, outbox, restart reconciliation) | No such entry point in `src/edb/` | EI19, EI09 |
| Register HW19 and diagram 07 node `REC` give eDB a data-migration share in update and recovery, but end-to-end stage 11 does not list eDB among its owning repositories and no backlog item carries eDB's part | capability-register.md row HW19; `diagrams/07-update-feedback.mmd`; end-to-end-flow.md stage 11 "Owning repos" | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
