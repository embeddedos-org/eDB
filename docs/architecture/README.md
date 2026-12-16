# eDB: Architecture document set

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

This directory is the architecture document set for eDB, written to the organisation [architecture template](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/architecture-template.md). The [adoption map](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/adoption-map.md) assigns eDB the **full set**: all eight files, each with every required heading. The adoption map names no section of `architecture.md` as a seed for eDB, so the set is written from the repository code and from the eDB rows of the organisation design: the L6 layer row, the repository ownership table, the gateway unit table, the [component catalog](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/baseline/component-catalog.md), the 37 [capability register](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/baseline/capability-register.md) entries that name eDB, the [flow matrix](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/baseline/flow-matrix.csv), the ecosystem diagrams, the contract index and the [end-to-end flow](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/end-to-end-flow.md) stages.

The set supersedes the single-file overview [`docs/architecture.md`](../architecture.md) as the design reference; where they disagree, the code at the recorded commit is the reference (see [In-repository design documents](#in-repository-design-documents)).

## Role in the ecosystem

eDB sits on runtime layer **L6 (context and data)**. The adoption map row reads "Host storage, event outbox, observations (L6)". The organisation architecture gives it this target responsibility:

| Field | Value (target, from `architecture.md` section 2, repository ownership table) |
| --- | --- |
| Authoritative responsibility | Host state, events, tasks, provenance and context storage |
| Explicitly not owned | Mandatory MCU database, duplicate artifact registry, its own identity or authorization authority (delegated to eSec) |
| Current state recorded by the design | Multi-model storage and a security audit log are owned today; events, outbox, tasks and provenance are planned; encryption at rest is not verified; library mode only in profiles until provenance, outbox and power-loss tests exist |

In the gateway profile (architecture.md section 5.1) eDB is the owner of the `eos-eventd` adapter (zone Z2, no implementation, EI19) and co-owner with eAI of the optional `eos-contextd` unit (Z2, library first, not started, EI09). The design states that eDB "can be a host library or a service; no logical function needs its own process". The catalog makes eDB the implementation home of "Events and state" (with `eos-eventd`) and "Context fabric" (with eSec and eFlow), and maps service family D (storage) to eos and eDB, E (observability) to eos, eSec and eDB adapters, and J (AI) to eAI, eFlow and eDB.

```mermaid
flowchart LR
  dev["eos device (EC10, EC18 producer)"] -. "target: flow F05" .-> evt["eos-eventd (eDB adapter, Z2)"]
  evt -. "target: flow F11" .-> edb["eDB (L6 host storage)"]
  edb -. "target: governed context (EC14), flow F12" .-> ctx["eos-contextd / agents (Z2, Z3)"]
  esec["eSec (identity, Z1)"] -. "target: identity delegated" .-> edb
  stack["embeddedos-stack (composer)"] -->|"lists eDB in ecosystem.json"| edb
  apps["eApps desktop-apps/edb"] -->|"vendored copy today (EI21)"| edb
  user["Python caller, edb CLI, HTTP client"] --> edb
  ui["eDB UI prototype"] -->|"eBot chat today"| eoff["eOffice API server"]
```

Caption: solid edges exist today; dotted edges are target state from the organisation design.

## Audited maturity

**Alpha** (Phase 1 audit, 2026-12-15, as printed in the adoption map). The adoption map prints no audit IDs for eDB. The repository declares the same level: `Development Status :: 3 - Alpha` in [`pyproject.toml`](../../pyproject.toml) and the "Status" section of [`README.md`](../../README.md).

## Document index

| File | Content |
| --- | --- |
| [SYSTEM-OVERVIEW.md](SYSTEM-OVERVIEW.md) | Purpose, scope, context, build and deployment targets |
| [COMPONENT-DESIGN.md](COMPONENT-DESIGN.md) | 18 subsystems with interfaces, structure, dependencies and tests; first design record for the `eos-eventd` adapter |
| [DATA-FLOW.md](DATA-FLOW.md) | Data objects, internal table schemas, flow-matrix participation, persistence, provenance and evidence |
| [DEPENDENCY-GRAPH.md](DEPENDENCY-GRAPH.md) | Python, npm, container and CI dependencies with versions and where pinned; organisation neighbours; licences |
| [EXECUTION-FLOW.md](EXECUTION-FLOW.md) | Entry points, sequences, workflow jobs, end-to-end stages, build DAG, update loop and qualification lanes |
| [ERROR-HANDLING.md](ERROR-HANDLING.md) | Exceptions, HTTP codes, CLI exit codes, timeouts, pass and not-run reading of every suite, rollback |
| [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md) | Assets, boundaries, zones, controls present, controls required, forbidden flows F28 to F34 |

Subsystem coverage (rule 9). "Described" means the subsystem has its own subsection in COMPONENT-DESIGN.md and its details are carried into the files named.

| Subsystem | Path | Where described | Status |
| --- | --- | --- | --- |
| Storage core | `src/edb/core/` | [COMPONENT-DESIGN.md §1](COMPONENT-DESIGN.md#1-storage-core), [DATA-FLOW.md](DATA-FLOW.md#internal-tables), [ERROR-HANDLING.md](ERROR-HANDLING.md#recovery-and-rollback) | Described |
| Query layer | `src/edb/query/` | [COMPONENT-DESIGN.md §2](COMPONENT-DESIGN.md#2-query-layer), [ERROR-HANDLING.md](ERROR-HANDLING.md#error-model-and-codes) | Described |
| eBot query assistant | `src/edb/ebot/` | [COMPONENT-DESIGN.md §3](COMPONENT-DESIGN.md#3-ebot-query-assistant), [ERROR-HANDLING.md](ERROR-HANDLING.md#error-model-and-codes) | Described; no design home (EI30) |
| HTTP service | `src/edb/api/` | [COMPONENT-DESIGN.md §4](COMPONENT-DESIGN.md#4-http-service), [EXECUTION-FLOW.md](EXECUTION-FLOW.md#main-sequence-diagrams), [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md#controls-present-today) | Described; no zone (EI30) |
| Authentication and authorization | `src/edb/auth/` | [COMPONENT-DESIGN.md §5](COMPONENT-DESIGN.md#5-authentication-and-authorization), [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md#identities-keys-and-signing) | Described; conflicts with ADR-207 clause 8 in profiles (EI09) |
| Security utilities | `src/edb/security/` | [COMPONENT-DESIGN.md §6](COMPONENT-DESIGN.md#6-security-utilities), [DATA-FLOW.md](DATA-FLOW.md#provenance-and-evidence-records-produced) | Described |
| CLI and configuration | `src/edb/cli.py`, `src/edb/__main__.py`, `src/edb/config.py`, `.env.example` | [COMPONENT-DESIGN.md §7](COMPONENT-DESIGN.md#7-cli-and-configuration), [EXECUTION-FLOW.md](EXECUTION-FLOW.md#entry-points) | Described |
| UI prototype | `src/*.tsx`, `src/components/`, `src/hooks/`, `index.html`, Vite and Vitest config | [COMPONENT-DESIGN.md §8](COMPONENT-DESIGN.md#8-ui-prototype) | Described; no owner in the design (tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| Standalone browser page | `browser/edb.html` | [COMPONENT-DESIGN.md §9](COMPONENT-DESIGN.md#9-standalone-browser-page) | Described; no owner in the design (tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| Test suites | `tests/`, `run_all_tests.py` | [COMPONENT-DESIGN.md §10](COMPONENT-DESIGN.md#10-test-suites), [ERROR-HANDLING.md](ERROR-HANDLING.md#pass-fail-and-not-run) | Described |
| Legacy tests | `tests_backup/` | [COMPONENT-DESIGN.md §11](COMPONENT-DESIGN.md#11-legacy-tests) | Described; not collected |
| Example | `examples/quickstart.py` | [COMPONENT-DESIGN.md §12](COMPONENT-DESIGN.md#12-example) | Described |
| Documentation collection | `docs/` | [COMPONENT-DESIGN.md §13](COMPONENT-DESIGN.md#13-documentation-collection), [In-repository design documents](#in-repository-design-documents) | Described |
| Promotional media tooling | `promo/` | [COMPONENT-DESIGN.md §14](COMPONENT-DESIGN.md#14-promotional-media-tooling) | Described; not applicable to the design |
| CI and release workflows | `.github/workflows/` | [COMPONENT-DESIGN.md §15](COMPONENT-DESIGN.md#15-ci-and-release-workflows), [EXECUTION-FLOW.md](EXECUTION-FLOW.md#build-test-and-release-flow), [DEPENDENCY-GRAPH.md](DEPENDENCY-GRAPH.md#ci-tooling) | Described |
| Container packaging | `Dockerfile`, `docker-compose.yml` | [COMPONENT-DESIGN.md §16](COMPONENT-DESIGN.md#16-container-packaging), [SYSTEM-OVERVIEW.md](SYSTEM-OVERVIEW.md#deployment-or-build-targets) | Described; no zone (EI30) |
| Package and project metadata | `pyproject.toml`, `package.json`, `package-lock.json`, `CITATION.cff`, `.coveragerc`, `codecov.yml`, `llms.txt`, `llms-full.txt` | [COMPONENT-DESIGN.md §17](COMPONENT-DESIGN.md#17-package-and-project-metadata), [DEPENDENCY-GRAPH.md](DEPENDENCY-GRAPH.md#build-and-runtime-dependencies) | Described |
| Agent and process guidance | `.ai/`, `AGENTS.md`, `CLAUDE.md` and nine other root process files | [COMPONENT-DESIGN.md §18](COMPONENT-DESIGN.md#18-agent-and-process-guidance) | Described; not applicable to the design |

## In-repository design documents

There are no repository-local ADRs (no `decisions/`, `docs/adr/` or `adr/` directory at 7726eac). The documents below carry design or positioning statements; each is reconciled against this set and the organisation design.

| Document | Relation to this set | Notes |
| --- | --- | --- |
| [`docs/architecture.md`](../architecture.md) | Superseded, with conflicts in detail | Agrees on the engine's connection model (WAL for files, shared `memdb` for `:memory:`, 5 s busy timeout). Disagrees with the code at 7726eac: it describes three stores (the code has five), "collections are SQLite tables with `id`, `data`, `created_at`, `updated_at`" (the code keeps all documents in one `_documents` table keyed by `doc_id, collection`, with no `updated_at`), a request path through the query parser for every request (only `/ebot/query` uses it), "all endpoints require JWT" (`GET /health` does not), and automatic purge of expired keys (removal happens on read or `prune_expired()`). Gap: documentation |
| [`docs/book/book.md`](../book/book.md) | Conflict | Chapters 4 to 21 largely follow the code (open issues [eDB#378](https://github.com/embeddedos-org/eDB/issues/378) and [eDB#336](https://github.com/embeddedos-org/eDB/issues/336) track examples and details). Chapter 1 shows a figure titled "eDB Replication & Sync Architecture — primary with WAL-based replica streaming" (no replication code exists under `src/edb/`) and offers an embedded mode for "IoT devices"; Appendix A lists the graph model as not done although `src/edb/core/graph.py` exists. Gap: claims |
| [`docs/api-reference.md`](../api-reference.md) | Agrees | Same route groups as `src/edb/api/routes/`; open documentation issues [eDB#325](https://github.com/embeddedos-org/eDB/issues/325) and [eDB#336](https://github.com/embeddedos-org/eDB/issues/336) |
| [`docs/getting-started.md`](../getting-started.md) | Agrees | Library and CLI usage only |
| [`docs/wiki/`](../wiki/Home.md) | Agrees (navigation only) | Snapshot of commit `0457c0ace631`; defers to the source tree |
| [`docs/manifest.json`](../manifest.json) | Conflict with the design and the code | Organisation build-chain manifest, a byte-identical copy of the file in eLLM, eAI, eos and embeddedos-org.github.io (version 1.2.0, `"license": "Apache-2.0"`). Its eDB entry describes a C and C++ engine for ARM Cortex-M, ESP32, Linux, Windows and macOS, tagline "SQL database that fits in 64KB RAM", dependency on eos, and v1.2.0 release files including a Cortex-M static library. The design does not give eDB an MCU database ("Mandatory MCU database" not owned), the package is Python 3.0.1 and MIT, and its stage model ("stage-4-layers, Middleware Layers") predates the v10.2.1 stages. Gap: claims |
| [`llms.txt`](../../llms.txt), [`llms-full.txt`](../../llms-full.txt) | `llms.txt` conflicts; `llms-full.txt` agrees | `llms.txt` calls eDB "an embedded database engine sized for MCU-class targets" for "constrained devices"; `llms-full.txt` concatenates the docs above |
| [`docs/site/index.html`](../site/index.html) | Conflict | Says eDB "runs anywhere from MCUs to servers", contrary to the design's ownership row. Gap: claims |
| Repository [`README.md`](../../README.md) | Agrees, one wording conflict | Module layout, status ("has not been qualified as a durable store") and the UI's dependency on port 3001 agree with this set; "the EoS services tier" is not a glossary term ([eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| [`AGENTS.md`](../../AGENTS.md) | Agrees | Same module layout and review split (storage, API, UI) |
| `.ai/`, `CLAUDE.md`, `HANDOFF.md`, `MEMORY.md`, `MODES.md`, `ORCHESTRATION.md`, `QUALITY.md`, `SECURITY-STANDARDS.md`, `TASKS.md`, `TESTING.md`, `VERIFY.md` | Not applicable | Process rules generated by `eos-ai-scaffold`; no architecture statements to reconcile |
| [`CHANGELOG.md`](../../CHANGELOG.md) and issue-numbered comments in `src/edb/` | Agree | Design notes recorded with the fixes they explain |

No in-repository document conflicts with an organisation ADR's decision text; the conflicts above are with the architecture.md ownership row and the adoption map, and with the code.

## Design-flow traceability

Status words: **implemented**, **partial**, **not implemented**, **not applicable**. Evidence paths are in eDB at 7726eac unless they name a design file. Gaps are listed in [Gaps](#gaps) and in the per-file Gaps tables.

### Catalog clusters

| Item | eDB part | Status | Evidence or reason | Tracked by |
| --- | --- | --- | --- | --- |
| Events and state (`eos-eventd`/eDB): observation/result to deduped durable event/state/outbox; acceptance "full disk, backup/restore, migration" | Implementation home | partial | Backup and restore exist (`StorageEngine.backup()`, `_cmd_restore` in `src/edb/cli.py`); no event, dedupe, outbox, full-disk test or migration | EI09, EI19, [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Context fabric (eDB/eSec/eFlow): events/docs to permission-filtered bounded view | Implementation home | not implemented | No context API, bounded view, provenance or freshness fields (DATA-FLOW internal tables) | EI09 |
| Service family D storage (eos/eDB) | Host storage | partial | Five data models in `src/edb/core/`; durability under power loss not verified | EI09 |
| Service family E observability (eos/eSec/eDB adapters) | Adapters | not implemented | Local logging and audit only (`src/edb/api/middleware.py`, `src/edb/security/audit.py`) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (trace contract, audit sink) |
| Service family J AI (eAI/eFlow/eDB) | Context and features | not implemented | No context, feature or vector store | EI09 |
| Durable workflow (eFlow): task storage | Task storage per OD-9 | not implemented | No task tables | OD-9, EI09 |
| Operator UX (gateway UI/eApps) | None in the design | not applicable by design; eDB ships a UI anyway | `src/App.tsx`, `browser/edb.html`; eOffice `apps/edb` | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (ownership) |

### Capability register entries naming eDB

| ID | Register owner text | Gate | Status | Evidence or reason | Tracked by |
| --- | --- | --- | --- | --- | --- |
| B06 | eDB state/outbox; eFleet reconciliation | G4 | not implemented | No desired, reported or observed state tables | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| C12 | eSec + eDB audit sink | G3 | partial | `_edb_audit_log` hash chain, `GET /admin/audit/verify`; no correlation with authorization outcome, no link to `eos-auditd` | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (audit sink) |
| D04 | eDB adapter; signed artifact/object store | G9 | not implemented | No object store; BLOB columns only (`ColumnType.BLOB`) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| D05 | eDB; eos storage; operator support | G4 | partial | `edb backup`, `edb restore` with `backup_problem()` validation; no schema version to verify on restore | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| D06 | eDB outbox; eFleet sync | G4 | not implemented | No outbox | EI09 |
| D08 | eDB event ingestion; gateway adapter | G3 | not implemented | No event ingestion schema or adapter | EI09, EI19 |
| D09 | eDB time-series adapter; optional upstream DB | G9 | not implemented | No time-series model | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| D10 | eDB + eSec data policy | G4 | not implemented | Key-value TTL only (`src/edb/core/keyvalue.py`); no retention, archive or deletion policy | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| E03 | eIPC/eFlow/eDB trace contract; host tracing adapter | G3 | not implemented | No correlation ID; no contract row | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (trace contract) |
| E08 | eNet bridge; eDB outbox; eFleet | G3 | not implemented | No outbox or spool | EI09 |
| I07 | eFleet twin; eDB local state | G9 | not implemented | No desired or reported state | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| I08 | eFleet analytics; eDB export | G9 | not implemented | No export | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| I09 | eDB outbox; eFleet sync | G4 | not implemented | No outbox | EI09 |
| I11 | eFleet storage adapter; eDB backup | G9 | not implemented | Local file backup only | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| I13 | eDB typed state + EoSim models + eFleet | G9 | not implemented | Graph store exists (`src/edb/core/graph.py`) but no typed state or simulated-versus-measured labels | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| J07 | eDB context fabric; eAI preprocessing | G9 | not implemented | No feature store | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| J09 | eAI metrics; eDB/observability | G5 | not implemented | No model metrics storage | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| J11 | eDB context/search adapter; optional vector index | G9 | not implemented | FTS5 lexical search exists (`src/edb/core/fts.py`, library only); no context adapter or vector index | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| K07 | eDB backup; eFleet enterprise storage | G9 | not implemented | No backup policy | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-06 | Observability platform (eDB trace contract part) | G2, G3, G4, G9 | not implemented | As E03 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (trace contract) |
| S2-13 | eStorage (eDB + eSec data policy part) | G2, G4 | not implemented | As D10 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-14 | eBackup | G4, G9 | partial | As D05 | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-18 | eMessage (eDB event ingestion part) | G3 | not implemented | As D08 | EI09, EI19 |
| S2-25 | eTrace (eDB trace contract part) | G2, G3 | not implemented | As E03 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (trace contract) |
| S2-36 | eAudit (eSec + eDB audit sink) | G3, G7 | partial | As C12 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (audit sink) |
| S2-39 | ePrivacy (eSec + eDB privacy policy) | G3, G4 | not implemented | As D10 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-47 | eAnalytics (eDB export part) | G9 | not implemented | As I08 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-48 | eSearch (eDB context fabric) | G9 | not implemented | As J11 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-49 | eSync (eDB outbox) | G4 | not implemented | As D06 | EI09 |
| S2-50 | eCloud (eDB backup and outbox parts) | G4, G9 | not implemented | As D06 and I11 | EI09 |
| S2-51 | eBackup, enterprise | G4, G9 | partial | As D05 | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| S2-60 | eTelemetry (eDB outbox) | G3 | not implemented | As E08 | EI09 |
| S2-63 | eDigitalTwin (eDB typed state, state/outbox, local state) | G4, G9 | not implemented | As B06 and I13 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| HW19 | Security epoch / data migration (eBoot/eSec/eDB) | G4 | not implemented | No schema version or migration module | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (migration share) |
| AO03 | Scoped memory and data rights (eDB/eSec) | G9 | not implemented | No memory or retrieval index exists | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| V1013 | World-model and predictive-state semantics (eAI/eDB) | G5, G9 | not implemented | No observed-versus-inferred labels | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| V1019 | Shared context quality and provenance (eDB/eFlow) | G5, G9 | not implemented | No provenance or freshness fields | EI09 |

Register entries found by searching the 292 entries of `capability-register.json` for "eDB"; CP05, CP08 and CP10 build on D08, D06 and D05 but name no owner and are not listed.

### Flow-matrix flows

| Flow | eDB role | Status | Evidence or reason | Tracked by |
| --- | --- | --- | --- | --- |
| flow F05 | Receive (`eos-eventd`) | not implemented | No adapter or EC10 parser | EI19, EI09 |
| flow F11 | Carry into state/context | partial | Transactional local API (`Database.transaction()`); no dedupe, freshness or provenance | EI09 |
| flow F12 | Produce bounded view for Z3 | not implemented | No context API or bounded view exists | EI09, EI14 |
| flow F15, flow F16 | Receive (`eos-eventd`) | not implemented | No adapter | EI19, EI20 |
| flow F17 | Produce audit records | partial | Local hash-chained log; no correlation ID, no `eos-auditd` link | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (audit sink) |
| flow F22 | Receive desired state | not implemented | No adapter or state tables | EI19 |
| flow F23 | Produce approved summaries | not implemented | No outbox | EI09 |
| flow F06, flow F07 | None (eSec's) | not applicable | eDB's service authorizes locally today (`require_permission`); target is eSec authorization | EI09 |
| flow F28, flow F32, flow F34 | Deny | not applicable today | No device, broker or actuation path exists in `src/edb/`; required controls for the target roles in [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md#controls-the-design-requires) | EI19 |
| flow F29 | Deny | not implemented | No negative test for audit deletion or key export from Z3 consumers; no Z3 consumer exists yet | EI09 |
| flow F30 | Deny | not applicable today | eDB has no maintenance or activation role | register HW19 |
| flow F31 | Deny | not implemented | The ADR-205 independent signer step is not part of eDB's release path | EI10, EI27 |
| flow F33 | Deny | not implemented | The eBot provider path has no explicit provider contract | EI30 |
| Other flows (F01 to F04, F08 to F10, F13, F14, F18 to F21, F24 to F27) | None | not applicable | Device, workflow, maintenance, factory and signing flows have no eDB endpoint | - |

### Ecosystem diagrams

| Diagram | Node | Status | Evidence or reason |
| --- | --- | --- | --- |
| `diagrams/00-end-to-end-flow.mmd` | `S4`, `S5`, `S6`, `S7`, `S9`, `S10`, `S11`, `S12` | partial | Per stage below |
| `diagrams/01-ecosystem.mmd` | No eDB node; falls under `DEV` (gateway) and `OPS` | not applicable | Diagram names no repositories at runtime |
| `diagrams/02-ownership-and-dependencies.mmd` | `AI` ("eAI, eLLM, eDB, eFlow, eVera") | partial | eDB builds alone in its `ci.yml`; edges `SPEC --> AI` (no contract consumed) and `AI --> BUILD` (no ebuild plan) not realised |
| `diagrams/03-adoption-journeys.mmd` | None | not applicable | Journeys A and B concern product entry |
| `diagrams/04-hardware-authorization.mmd` | None | not applicable | Hardware generation gates |
| `diagrams/05-build-dag.mmd` | `OS` (gateway Linux image, as a pinned package), then `VERIFY`, `REL`, `APPROVE`, `LOCK` | partial | Only `VERIFY` work exists ([EXECUTION-FLOW.md](EXECUTION-FLOW.md#build-dag-diagram-05)) |
| `diagrams/06-runtime.mmd` | `EVT` ("eos-eventd: events and local state Z2"), `CTX` ("eDB governed context Z2") | not implemented | EI19, EI09 |
| `diagrams/07-update-feedback.mmd` | `TEST`, `REC`, `INC`, `APPROVE` | partial | [EXECUTION-FLOW.md](EXECUTION-FLOW.md#update-and-feedback-loop-diagram-07) |
| `diagrams/08-qualification-lanes.mmd` | `E0`, `E2`, `G5`, `E5` | not implemented | [EXECUTION-FLOW.md](EXECUTION-FLOW.md#qualification-lanes-diagram-08) |
| `diagrams/09-storage-and-silicon.mmd` | `STORE` (eDB sits on it) | not applicable as owner | eDB consumes profile storage; no storage contract row (tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| `baseline/diagrams/01-system.mmd` | `E` ("Eventd and local state Z2") | not implemented | EI19 |
| `baseline/diagrams/03-storage.mmd` | `S` ("Bounded state and storage contract") | not implemented | No EC row (tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| `baseline/diagrams/04-daemon-readiness.mmd` | `E` ("eos-eventd and state"), after `S` storage recovery | not implemented | EI19 |
| `baseline/diagrams/07-engineering.mmd` | `M` ("Operate monitor patch migrate") | partial | Issues and fixes in eDB; no migration |
| `baseline/diagrams/08-gates.mmd` | `G3`, `G4`, `G5` | not implemented | Register gates above |
| `baseline/diagrams/02`, `05`, `06` | None | not applicable | Hardware, update state machine and control authority |

### End-to-end flow stages

| Stage | Status | Evidence or reason |
| --- | --- | --- |
| 1 to 3 (intent, plan, hardware) | not applicable | No eDB role |
| 4 Native build | partial | `python -m build` in `ci.yml`; not driven by ebuild |
| 5 Verification | partial | Unit and integration suites; stub suites counted ([eDB#435](https://github.com/embeddedos-org/eDB/issues/435)); no EC06 receipts |
| 6 Composition | partial | Listed in embeddedos-stack `ecosystem.json` with wrong build command ([eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| 7 Release | not implemented | No successful `release.yml` run ([eDB#436](https://github.com/embeddedos-org/eDB/issues/436), EI27) |
| 8 Factory and provisioning | not applicable | No eDB role |
| 9 Deploy | not implemented | `eventd` adapter (EI19) |
| 10 Operate | partial | Storage, audit, backup and restore; no events, outbox, tasks, provenance or migration (EI09) |
| 11 Update and recovery | not implemented | Register HW19 share; eDB not listed in stage 11 (tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437)) |
| 12 Feedback and change | partial | GitHub issues; no `decisions/` directory ([eDB#434](https://github.com/embeddedos-org/eDB/issues/434)) |

### Contract rows

| Contract | eDB role (contract index) | Status | Evidence or reason | Tracked by |
| --- | --- | --- | --- | --- |
| EC10 Observation / request / result | Consumer | not implemented | No EC10 parser or table | EI09, EI19 |
| EC14 Agent and context | Producer (with eFlow, eVera, eSyncBridge-Agents) | not implemented | No context API; the index has no schema | EI09, EI02 |
| EC18 Time/counter | Consumer | not implemented | No epoch or monotonic counter fields | EI09, EI19 |
| EC17 Status/error | Producer ("all runtime components") | not implemented | eDB-local codes ([ERROR-HANDLING.md](ERROR-HANDLING.md#error-model-and-codes)) | EI09, EI19 |
| EC07 Component release | Producer ("each producer repository") | not implemented | No component manifest; three version strings | EI27 |
| EC06 Test receipt | Evidence for eDB tests | not implemented | Coverage uploads only | EI18, EI28 |
| EC01 Product intent envelope | Listed in `gateway.units[]` as `eos-eventd` | not implemented | Unit has no implementation | EI19 |
| EC19 Media buffer | None | not applicable | eDB not a listed consumer | - |
| Trace contract (register E03, S2-25) | Co-owner | not implemented | No contract row | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Bounded state and storage contract (baseline diagram 03) | Consumer | not implemented | No contract row | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| eOffice `/api/ebot` chat interface | Consumer (UI prototype) | not applicable to the index today | Interface used by `src/hooks/useEBot.ts` has no row | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |

## Organisation ADRs

| ADR | Relation | Ratification status in this repository |
| --- | --- | --- |
| [ADR-207](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-207-runtime-domains-trust-zones-and-local-control-authority.md) Runtime domains, trust zones and local control authority | Reference (ref), per the adoption map | Not started: there is no `decisions/` directory at 7726eac, so `decisions/RATIFY-ADR-207.md` does not exist. ADR-207 records the eDB consequence as "Identity delegated to eSec" |
| [ADR-205](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-205-separate-draft-evidence-generation-signing-and-field-authority.md) Separate drafting, evidence, generation, signing and field authority | Cited by this set (provenance and signing); no record required by the adoption map | Not applicable |
| [ADR-208](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-208-typed-evidence-per-target-operation-and-artifact.md) Typed evidence per target, operation and artifact | Cited by this set (pass, fail and not-run semantics; evidence records); no record required by the adoption map | Not applicable |

## Contracts produced and consumed

The contract index rows naming eDB, and the ones it takes part in, are in the [Contract rows](#contract-rows) table of the traceability section above. eDB produces or consumes none of them today.

## Backlog items owned

| Item | Title | eDB share (from the acceptance criteria) | GitHub issue |
| --- | --- | --- | --- |
| EI09 | Authenticated runtime events, model admission, context | "eDB stays library-mode until provenance, outbox and power-loss tests exist; identity and authorization are delegated to eSec" | [embeddedos-org/eSec#21](https://github.com/embeddedos-org/eSec/issues/21) |
| EI18 | Evidence store and CI hygiene | Remove committed large media (eDB about 22 MB); no `continue-on-error` or `\|\| true` in required jobs; stay inside the allowlisted workflow files | [embeddedos-org/.github#58](https://github.com/embeddedos-org/.github/issues/58) |
| EI19 | Gateway base units | `eos-eventd` (eDB adapter, Z2) gets an owner, a backup, a zone and a first design record in `docs/architecture` | [embeddedos-org/eos#629](https://github.com/embeddedos-org/eos/issues/629) |
| EI27 | Component release-lane conformance | One tag-triggered release path in `release.yml`; release fails when the tag differs from the single version source; checksums, SBOM, provenance and EC07 manifest | [embeddedos-org/.github#60](https://github.com/embeddedos-org/.github/issues/60) |
| EI28 | Typed results and not-run reporting | Stub and skipped suites reported as not run; typed results per target | [embeddedos-org/.github#61](https://github.com/embeddedos-org/.github/issues/61) |
| EI30 | Trust-zone and plane placement | A zone, or "outside every profile", for "the eDB HTTP service, container image, UI prototype and assistant" | [embeddedos-org/.github#62](https://github.com/embeddedos-org/.github/issues/62) |

Related items that name eDB without listing it as an owner: EI21 (eApps copy to a pinned reference; eOffice storage to eDB; ADR-207 clause 8 cites it for identity), EI29 (contract rows for "storage (eDB) consumers"), OD-9 (task storage and outbox).

## Repository-local ADRs

None. The repository has neither `decisions/` nor `docs/adr/` at 7726eac. Design notes live in the documents reconciled in [In-repository design documents](#in-repository-design-documents).

## Current state

- Code: a Python package `edb` (version 3.0.1 in [`pyproject.toml`](../../pyproject.toml) and [`src/edb/__init__.py`](../../src/edb/__init__.py)) with a SQLite engine, five data models, a CLI, a FastAPI service and an optional query assistant; plus a React UI prototype ([`package.json`](../../package.json)) and a standalone page.
- 18 subsystems, all with a COMPONENT-DESIGN subsection; 12 in-repository documents or document groups reconciled; five conflict with the design or the code, and the repository README has one wording conflict.
- Of the 37 register entries naming eDB: 0 implemented, 5 partial, 32 not implemented.
- No ratification or reference records.

## Target state (v10.2.1)

- `decisions/RATIFY-ADR-207.md` merged as a reference record (adoption issue [eDB#434](https://github.com/embeddedos-org/eDB/issues/434)).
- This set kept current, with the `eos-eventd` first design record (EI19) moved from Proposed to Accepted by the eDB and eos maintainers.
- EI09, EI18, EI19, EI27, EI28 and EI30 acceptance criteria met for the eDB share.
- Every register entry naming eDB either implemented with tests or explicitly deferred by its gate (G9 entries) in the backlog.

## How to keep the set current

1. When a pull request changes a path cited here, update the citing file in the same pull request.
2. When a subsystem is added or removed, update the COMPONENT-DESIGN subsection list and the coverage table above.
3. After each release tag, re-verify every "Current state" section and update "Last verified against" in all eight files.
4. When an EI item, the adoption map, the capability register, the flow matrix or an ecosystem diagram changes, update the traceability tables, the "Target state (v10.2.1)" sections and the gaps tables.
5. Run `npx -y markdownlint-cli2 "docs/architecture/*.md"` before merging.

## Organisation design

- Package: <https://github.com/embeddedos-org/.github/tree/master/docs/ecosystem>
- End-to-end flow: <https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/end-to-end-flow.md>
- Adoption issue: <https://github.com/embeddedos-org/eDB/issues/434>
- Backlog issues: [EI09](https://github.com/embeddedos-org/eSec/issues/21), [EI18](https://github.com/embeddedos-org/.github/issues/58), [EI19](https://github.com/embeddedos-org/eos/issues/629), [EI27](https://github.com/embeddedos-org/.github/issues/60), [EI28](https://github.com/embeddedos-org/.github/issues/61), [EI30](https://github.com/embeddedos-org/.github/issues/62)

## Gap tracking

The gaps from the first pass that no existing backlog item covered are tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (one checklist; P1 gaps [eDB#435](https://github.com/embeddedos-org/eDB/issues/435) and [eDB#436](https://github.com/embeddedos-org/eDB/issues/436) have their own issues). Organisation-level gaps found in the same pass became backlog items EI27 to EI35 in the [ecosystem backlog](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/backlog/ecosystem-backlog.yaml). Gaps found in the second pass (2026-12-16, design-flow traceability) are in the "Second pass" section of [eDB#437](https://github.com/embeddedos-org/eDB/issues/437); those whose fix belongs in the organisation design are tracked there by EI36 to EI40 in the [ecosystem backlog](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/backlog/ecosystem-backlog.yaml) or by open decisions OD-13 to OD-16 ([open decisions](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/open-decisions.md)).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No ADR directory and no ADR-207 reference record | No `decisions/` or `docs/adr/` at 7726eac | [eDB#434](https://github.com/embeddedos-org/eDB/issues/434) |
| EC10, EC14, EC17 and EC18 are not implemented in eDB | `rg -i "outbox\|observation\|epoch" src/` finds nothing; see [DATA-FLOW.md](DATA-FLOW.md) | EI09 |
| Repository README places eDB in "the EoS services tier", while the design places it on layer L6 | [`README.md`](../../README.md), section "Where it fits in EoS"; architecture.md section 1.2 | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Public descriptions place eDB on MCUs and describe a C/C++ engine with release files no eDB workflow builds, contrary to the design ("Mandatory MCU database" not owned) and the code | `docs/manifest.json` eDB entry; `llms.txt`; `docs/site/index.html` | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Book statements without cited evidence: a replication architecture figure and a stale graph roadmap | `docs/book/book.md` chapter 1 figure and Appendix A | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| `docs/architecture.md` disagrees with the code on stores, document layout, request path, health route and expiry | Reconciliation table above | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| 19 capability-register entries owned by eDB have neither an implementation nor a backlog item (EI09 and EI19 cover the event, outbox and context entries only) | Register table above: B06, D04, D09, D10, I07, I08, I11, I13, J07, J09, J11, K07, S2-13, S2-39, S2-47, S2-48, S2-63, AO03, V1013 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Database-manager UI has no owner in the design and exists as divergent code in eDB and eOffice | [COMPONENT-DESIGN.md](COMPONENT-DESIGN.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Audit-sink role (C12, S2-36) undefined against Z1 `eos-auditd` and flow F17 | [DATA-FLOW.md](DATA-FLOW.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Trace contract (E03, S2-25) has no contract-index row | [DATA-FLOW.md](DATA-FLOW.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| "Bounded state and storage contract" (baseline diagram 03) has no contract-index row or owner | [DATA-FLOW.md](DATA-FLOW.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| UI prototype's use of eOffice `/api/ebot` has no contract row | [DATA-FLOW.md](DATA-FLOW.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Data-migration share (HW19, diagram 07 `REC`) not reflected in end-to-end stage 11 or the backlog | [EXECUTION-FLOW.md](EXECUTION-FLOW.md#gaps) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
