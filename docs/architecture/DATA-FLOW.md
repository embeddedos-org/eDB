# eDB: Data flow

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Data objects and formats

eDB produces or consumes no cross-repository format that has an EC row today. Its data objects are local to one SQLite database file, plus in-browser state in the UI prototype and the standalone page.

| Object | Format | Where stored | Defined in |
| --- | --- | --- | --- |
| User tables | SQLite tables; column types `INTEGER`, `REAL`, `TEXT`, `BLOB`, `BOOLEAN`, `JSON` (`ColumnType`) | User-named tables | [`src/edb/core/relational.py`](../../src/edb/core/relational.py), [`src/edb/core/models.py`](../../src/edb/core/models.py) |
| Documents | JSON text per document, keyed by `doc_id` and collection, with `created_at` (epoch seconds, `REAL`) | `_documents`, `_doc_collections` | [`src/edb/core/document.py`](../../src/edb/core/document.py) |
| Key-value entries | Key, JSON text value, optional `expires_at` (wall-clock epoch seconds) | `_kv` | [`src/edb/core/keyvalue.py`](../../src/edb/core/keyvalue.py) |
| Graph nodes and edges | Id, label or relationship, JSON properties, edge `weight` (default 1.0) | `_graph_nodes`, `_graph_edges` | [`src/edb/core/graph.py`](../../src/edb/core/graph.py) |
| Full-text indexes | FTS5 virtual table `_fts_<name>(doc_id UNINDEXED, <fields>)` plus metadata | `_fts_meta`, `_fts_<name>` | [`src/edb/core/fts.py`](../../src/edb/core/fts.py) |
| Users | Id, username, password hash, role, active flag, ISO timestamps | `_edb_users` | [`src/edb/auth/users.py`](../../src/edb/auth/users.py) |
| Revoked tokens | Token id or per-user cutoff marker, user id, revoked and expiry times | `_edb_token_blacklist` | [`src/edb/auth/token_blacklist.py`](../../src/edb/auth/token_blacklist.py) |
| Audit entries | UTC timestamp, event type, user, action, JSON details, IP address, previous hash, entry hash, hash version | `_edb_audit_log` | [`src/edb/security/audit.py`](../../src/edb/security/audit.py) |
| Access token | HS256 JWT with claims `sub`, `username`, `role`, `type: "access"`, `jti`, `iat`, `exp` | Client side | [`src/edb/auth/jwt_handler.py`](../../src/edb/auth/jwt_handler.py) |
| Refresh token | HS256 JWT with claims `sub`, `type: "refresh"`, `jti`, `iat`, `exp` (default 7 days) | Client side | `src/edb/auth/jwt_handler.py`, `src/edb/config.py` |
| Query DSL objects | JSON (`type`, `action`, table or collection, filter, data, paging) and `UnifiedQueryResult` | In memory only | [`src/edb/query/models.py`](../../src/edb/query/models.py) |
| eBot translation | `TranslationResult` (`original_text`, `translated_query`, `confidence`, `explanation`, `error`) | In memory only | [`src/edb/ebot/models.py`](../../src/edb/ebot/models.py) |
| HTTP request and response bodies | JSON validated by pydantic models; non-finite numbers and nesting deeper than 100 are refused; pages at most 1000 rows | In transit | [`src/edb/api/validation.py`](../../src/edb/api/validation.py), [`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py), [`src/edb/core/paging.py`](../../src/edb/core/paging.py) |
| Backup file | A SQLite database file made with SQLite's online backup API | Path given to `edb backup --dest` | `StorageEngine.backup()` in [`src/edb/core/engine.py`](../../src/edb/core/engine.py) |
| Settings | `EDB_*` environment variables or `.env` | Process environment | [`src/edb/config.py`](../../src/edb/config.py), [`.env.example`](../../.env.example) |
| UI demo tables | `TableDef` (`id`, `name`, `columns`, `rows`) in React state, seeded with `users` and `projects` | Browser memory, lost on reload | [`src/hooks/useDatabase.ts`](../../src/hooks/useDatabase.ts) |
| Standalone page tables | JSON array under `localStorage` key `edb_data` | Browser `localStorage` | [`browser/edb.html`](../../browser/edb.html) |
| eBot chat request (UI) | JSON `{message, context: "eDB"}` posted to `http://localhost:3001/api/ebot/chat` | In transit to a service outside eDB | `browser/edb.html`, [`src/hooks/useEBot.ts`](../../src/hooks/useEBot.ts) |

### Internal tables

The names are listed once in [`src/edb/core/tables.py`](../../src/edb/core/tables.py) (`CORE_TABLES`, `API_TABLES`); [`tests/unit/test_unit_tables.py`](../../tests/unit/test_unit_tables.py) checks that the stores create exactly those tables.

| Table | Columns (from the `CREATE TABLE` statements) | Indexes | Created by |
| --- | --- | --- | --- |
| `_kv` | `key TEXT PRIMARY KEY`, `value TEXT NOT NULL`, `expires_at REAL` | `_kv_expires_at_idx` | `KeyValueStore` |
| `_doc_collections` | `name TEXT PRIMARY KEY` | - | `DocumentStore` |
| `_documents` | `doc_id TEXT`, `collection TEXT`, `data TEXT`, `created_at REAL`; primary key `(doc_id, collection)` | `idx_doc_coll` | `DocumentStore` |
| `_graph_nodes` | `node_id TEXT PRIMARY KEY`, `label TEXT`, `properties TEXT` | `idx_graph_nodes_label` | `GraphStore` |
| `_graph_edges` | `edge_id TEXT PRIMARY KEY`, `src`, `dst`, `relationship`, `properties TEXT`, `weight REAL` | `idx_edge_src`, `idx_edge_dst` | `GraphStore` |
| `_fts_meta` | `index_name TEXT PRIMARY KEY`, `fields TEXT` | - | `FullTextSearch` |
| `_edb_users` | `id`, `username UNIQUE`, `password_hash`, `role` (default `read_only`), `is_active`, `created_at`, `updated_at` | - | `UserManager` |
| `_edb_token_blacklist` | `token_jti TEXT PRIMARY KEY`, `user_id`, `revoked_at`, `expires_at` | Partial index on cutoff markers | `TokenBlacklist` |
| `_edb_audit_log` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `timestamp`, `event_type`, `user_id`, `username`, `action`, `details`, `ip_address`, `prev_hash`, `entry_hash`, `hash_version` (default 1) | - | `AuditLogger` |

Schema change is limited to adding a missing column in place: `created_at` on `_documents` and `hash_version` on `_edb_audit_log`. There is no schema version (`PRAGMA user_version`) and no migration module.

## Flow diagram

```mermaid
flowchart LR
  subgraph in["Inputs"]
    lib["Python caller"]
    http["HTTP JSON request"]
    nl["eBot natural-language text"]
    clicmd["edb CLI command"]
  end
  http --> val["Validation: pydantic, json_limits, paging, InputValidator"]
  val --> authz["JWT check, revocation check, RBAC permission"]
  authz --> stores["Stores: sql, docs, kv, graph"]
  nl --> san["PromptSanitizer"]
  san --> tr["NLQueryTranslator: rule-based or OpenAI-compatible"]
  tr --> qp["QueryParser and QueryPlanner"]
  qp --> stores
  lib --> stores
  lib --> fts["FullTextSearch: library only"]
  clicmd --> stores
  stores --> eng["StorageEngine"]
  fts --> eng
  authz --> audit["AuditLogger: hash chain"]
  audit --> eng
  eng --> file[("SQLite file plus -wal and -shm")]
  file --> bk["edb backup: online backup copy"]
  bk --> rs["edb restore: validated copy replaces the file"]
  rs --> file
  tr -. "only if EDB_EBOT_PROVIDER=openai" .-> prov["OpenAI-compatible API"]
```

## Flow-matrix participation

The baseline [flow matrix](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/baseline/flow-matrix.csv) defines flows between zones. eDB takes part in the rows below through its target roles (the `eos-eventd` adapter, the "state/context" store and governed context, register owners in the [capability register](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/baseline/capability-register.md)). The forbidden flows F28 to F34 are listed as required controls in [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md#controls-the-design-requires).

| Flow | Source to destination | eDB role | Required authority or constraint | Negative acceptance | eDB mechanism at 7726eac |
| --- | --- | --- | --- | --- | --- |
| flow F05 | Z0 device publisher to Z2 broker/eventd | Receiver (`eos-eventd` adapter) | ACL, schema, epoch, freshness | Broker loss, duplicate, malformed event | None: no adapter, no EC10 parser, no epoch field (EI19, EI09) |
| flow F11 | Z2 eventd to Z2 state/context | Destination store | Validated schema/dedupe, freshness, provenance | Full store, crash/restart, duplicate | Partial: a transactional local API exists (`Database.transaction()`, savepoints); no dedupe key, freshness or provenance fields; no full-store or crash test (EI09) |
| flow F12 | Z2 state/context to Z3 agent | Source of the bounded view | Data scope, access check at retrieval, redaction | Cross-tenant, stale or revoked source denied | None: no context API or bounded view exists (EI09, EI14) |
| flow F15 | Z3 model worker to Z2 aid/eventd | Receiver (`eos-eventd`) | Model/version, quality, status, no authority | Mock or invalid output rejected | None (EI19, EI20) |
| flow F16 | Z3 media worker to Z2 aid/eventd | Receiver (`eos-eventd`) | Clock, format, length, owner, permissions | Stale or revoked handle, invalid codec, backpressure | None; EC19 (media buffer, draft `media-buffer-draft.json`) does not list eDB or `eos-eventd` as a consumer |
| flow F17 | Z2/Z1 authorized producer to Z1 auditd | Producer of audit records; register C12 also names eDB as "audit sink" | Correlation IDs, bounded redacted record | Deny deletion and unbounded log pressure | Partial and local: `_edb_audit_log` hash chain in Z2 storage, no correlation ID, no link to `eos-auditd` (gap below) |
| flow F22 | Z6 fleet to Z2 local management | Receiver (`eos-eventd`, diagram `06-runtime.mmd` edge "desired configuration") | Site identity, version, no physical authority | Cross-site denied, partition reconciliation | None (EI19); register B06 and I07 keep desired and reported state in eDB |
| flow F23 | Z2 site exporter to Z6 fleet | Source (outbox; diagram `06-runtime.mmd` edge "approved summaries") | Redacted approved summaries, bounded queues | WAN outage and tenant leakage | None: no outbox (register E08, D06, I09; EI09) |
| flow F06 | Z2 operator API to Z1 trustd | Not eDB's flow; eDB's own service authorizes locally today | Verified user, operation and target scope | Wrong role, expired approval | eDB-local `require_permission`; target: authorization from eSec (ADR-207 clause 8) |

## Persistence

- **File databases** use SQLite WAL journal mode, set on every new connection by `_enable_wal()` in [`src/edb/core/engine.py`](../../src/edb/core/engine.py). The first switch of a new file is retried until the busy timeout ([`tests/integration/test_wal_cold_start_processes.py`](../../tests/integration/test_wal_cold_start_processes.py)). eDB sets no `synchronous` pragma, so SQLite's default for the build in use applies; durability under power loss is not verified.
- **Storage stack below eDB (target)**: the hardware engineering reference places "host eDB / artifact store / application state" on managed flash through a block driver and filesystem, and states that "a Linux block filesystem or database transaction alone cannot guarantee durability on a device with unsuitable flush or power-loss behavior" (baseline `hardware-engineering-reference.md`, managed NAND path). Diagram `09-storage-and-silicon.mmd` node `STORE` and baseline diagram `03-storage.mmd` node `S` ("Bounded state and storage contract") are the layer eDB sits on; that contract has no EC row (gap below).
- **In-memory databases** (`:memory:`) are a named `memdb` database shared by the engine's connections and lost on `close()` or process exit.
- **Transactions** are SQLite savepoints opened by `Database.transaction()` ([`src/edb/core/database.py`](../../src/edb/core/database.py)); an interrupt or error rolls the block back ([`tests/unit/test_unit_interrupts.py`](../../tests/unit/test_unit_interrupts.py)).
- **Backup and restore**: `edb backup` uses SQLite's online backup API; `edb restore` copies the source to a temporary file next to the target, validates it with `StorageEngine.backup_problem()` (read-only open, `PRAGMA quick_check`, at least one eDB table, no live `-wal`) and only then replaces the target and removes the old `-wal` and `-shm` files ([`src/edb/cli.py`](../../src/edb/cli.py)). Register D05 asks for a restore to a spare target that verifies "schema and required records"; with no schema version, the schema part cannot be checked.
- **Expiry**: key-value entries with a TTL are removed on `get()` or `prune_expired()` (`src/edb/core/keyvalue.py`); expired revocation rows are removed at service start (`TokenBlacklist.cleanup_expired()` called from `src/edb/api/dependencies.py`).
- **Retention, export, archival, deletion policy and schema versioning**: none implemented beyond the above (register D10, I08).

## Provenance and evidence records produced

- **Runtime provenance (ADR-205, EI09)**: eDB stores no provenance for any record: no source identity, epoch, sequence, correlation ID or clock-uncertainty fields on stored data (internal table columns above).
- **Audit records**: the audit log is a local hash chain over the seven stored fields, keyed with HMAC-SHA256 when `EDB_AUDIT_KEY` is set (hash versions 2 and 3 in [`src/edb/security/audit.py`](../../src/edb/security/audit.py)); `GET /admin/audit/verify` checks the chain and returns a checkpoint to keep outside the database ([`src/edb/api/routes/admin.py`](../../src/edb/api/routes/admin.py)). It is an application audit log, not an ADR-208 evidence record.
- **Build and test evidence (ADR-208)**: CI uploads coverage reports to Codecov and the wheel as a workflow artifact (`edb-wheel`, 90-day retention) in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). `release.yml` defines checksums (`SHA256SUMS.txt`), CycloneDX and SPDX SBOMs and Sigstore bundles for release files; no successful `release.yml` run is on record. No typed EC06 test receipt and no EC07 component manifest are produced.

## Current state

eDB is a self-contained host store. Data enters through the library, the CLI or the HTTP API and stays in one SQLite file. No data flows between eDB and any other organisation repository at runtime; the only outbound runtime path is the optional eBot provider. The cross-repository relationships are a source copy (eApps `desktop-apps/edb`), the composer's listing in embeddedos-stack `ecosystem.json`, and the UI prototype's calls to an eBot chat service on port 3001 that eOffice's API server provides.

## Target state (v10.2.1)

```mermaid
flowchart LR
  dev["eos device: EC10 observation with EC18 time fields"] -->|"flow F05"| brk["Broker or eIPC (Z2)"]
  brk --> evt["eos-eventd (eDB adapter, Z2)"]
  wk["Z3 model or media worker"] -->|"flow F15, flow F16"| evt
  z6["Z6 desired state"] -->|"flow F22"| evt
  evt -->|"flow F11"| store["eDB: events, state, outbox, provenance"]
  store --> api["eos-apid and workflow (Z2)"]
  store --> ctx["eos-contextd: governed context, EC14 (optional)"]
  ctx -->|"flow F12"| agent["Agent or MCP (Z3, proposal only)"]
  store -->|"flow F23 approved summaries"| fleet["Z6 site fleet"]
  store -.->|"flow F17, relation undefined"| auditd["eos-auditd (eSec, Z1)"]
```

Caption: target data flow from architecture.md section 5.1, diagram `06-runtime.mmd` and the flow matrix; nothing in it is implemented.

- Store EC10 observations, requests and results with identity, epoch, sequence, timestamp and clock uncertainty, freshness, units and quality; reject stale, duplicate and wrong-unit inputs (EC10 negative tests; flow F05, flow F11).
- Carry EC18 time and counter fields and survive clock jump, counter wrap and reset (EC18 negative tests).
- Provide a bounded, deduplicated, prioritised offline outbox; a restart never authorizes command replay (architecture.md sections 5.1 and 5.2; register D06, E08, I09; EI09).
- Keep desired, reported and observed state distinct and reject stale writes (register B06, I07, I13).
- Produce EC14 context with provenance and freshness; retrieval inherits permissions and rejects or labels stale or conflicting inputs (architecture.md section 5.4; register V1019, AO03).
- Keep host state, migration and backup (architecture.md section 10; register D05, HW19); retention, deletion and export under an eSec data policy (register D10, S2-39).
- Name the evidence store, retention and owner for eDB CI evidence (EI18, EC06).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No EC10 observation, request or result storage and no outbox (flow F05, flow F11, flow F23) | No match for `outbox` or `observation` in `src/edb/`; [`README.md`](../../README.md) "Status" says outbox semantics are still to be established | EI09, EI19 |
| No EC18 epoch or monotonic counter on stored records; timestamps are wall-clock only | `expires_at` in `src/edb/core/keyvalue.py`; `timestamp` in `src/edb/security/audit.py` | EI09 |
| No provenance or correlation fields on stored data | Internal table columns above | EI09 |
| EC14 lists eDB as a producer, but the contract index holds no schema for EC14 | `contract-index.csv` row EC14 (`current_schema_ref` none) | EI02 |
| Power-loss durability is not tested; the only test named for crash recovery asserts a constant | [`tests/simulation/test_emulation_simulation.py`](../../tests/simulation/test_emulation_simulation.py) | EI09 |
| No typed test receipts (EC06) and no named evidence store, retention and owner for eDB | `ci.yml` uploads only coverage and the wheel artifact | EI18, EI28 |
| No schema version or migration mechanism, so a restore cannot verify schema (register D05) | Internal tables section above | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Register C12 and S2-36 name eDB as an "audit sink" with eSec, while flow F17 and architecture.md section 5.3 put separately protected audit in Z1 `eos-auditd`; the design does not say whether eDB's `_edb_audit_log` becomes that sink's store, feeds it, or is retired in profiles | capability-register.md rows C12, S2-36; flow-matrix.csv row F17; architecture.md section 5.3 (Z1); `src/edb/security/audit.py` | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Register E03 and S2-25 name an "eIPC/eFlow/eDB trace contract" for correlation IDs across event, task, policy and outcome; the contract index has no such row and eDB stores no correlation ID | capability-register.md rows E03, S2-25; contract-index.csv (EC01 to EC19) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Baseline diagram `03-storage.mmd` names a "Bounded state and storage contract" that the host store sits on; the contract index has no row for it and no owner | baseline `diagrams/03-storage.mmd` node `S`; contract-index.csv; hardware-engineering-reference.md managed NAND path ("host eDB") | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| The UI prototype and the standalone page call eOffice's `/api/ebot/status` and `/api/ebot/chat` on port 3001; no contract row covers this interface, and EI29 lists application-to-AI requests from eOffice and eApps only | `src/hooks/useEBot.ts` (`API_BASE`), `browser/edb.html`; eOffice `README.md` (`@eoffice/server`, port 3001); EI29 acceptance criteria | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
