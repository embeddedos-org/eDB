# eDB: Data flow

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Data objects and formats

eDB does not produce or consume any cross-repository format (EC row) today. Its data objects are local to a SQLite database file.

| Object | Format | Where stored | Defined in |
| --- | --- | --- | --- |
| User tables | SQLite tables with typed columns (`ColumnType`) | User-named tables | [`src/edb/core/relational.py`](../../src/edb/core/relational.py), [`src/edb/core/models.py`](../../src/edb/core/models.py) |
| Documents | JSON text with a document id and `created_at`, grouped by collection | `_documents`, `_doc_collections` | [`src/edb/core/document.py`](../../src/edb/core/document.py) |
| Key-value entries | Key, JSON text value, optional `expires_at` (wall-clock seconds) | `_kv` | [`src/edb/core/keyvalue.py`](../../src/edb/core/keyvalue.py) |
| Graph nodes and edges | Id, label or relationship, JSON properties, edge weight | `_graph_nodes`, `_graph_edges` | [`src/edb/core/graph.py`](../../src/edb/core/graph.py) |
| Full-text indexes | SQLite FTS5 virtual tables plus metadata | `_fts_meta` and per-index FTS tables | [`src/edb/core/fts.py`](../../src/edb/core/fts.py) |
| Users | Username, role, password hash, active flag | `_edb_users` | [`src/edb/auth/users.py`](../../src/edb/auth/users.py) |
| Revoked tokens | Token id or per-user revocation marker with expiry | `_edb_token_blacklist` | [`src/edb/auth/token_blacklist.py`](../../src/edb/auth/token_blacklist.py) |
| Audit entries | Timestamp (UTC text), event type, user, action, JSON details, IP address, previous hash, entry hash, hash version | `_edb_audit_log` | [`src/edb/security/audit.py`](../../src/edb/security/audit.py) |
| Query DSL objects | JSON objects (`type`, `action`, table or collection, filter, data) | In memory only | [`src/edb/query/models.py`](../../src/edb/query/models.py) |
| HTTP request and response bodies | JSON validated by pydantic models; non-finite numbers and nesting deeper than 100 are refused | In transit | [`src/edb/api/validation.py`](../../src/edb/api/validation.py), [`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py) |
| Backup file | A SQLite database file made with SQLite's online backup API | Path given to `edb backup --dest` | `StorageEngine.backup()` in [`src/edb/core/engine.py`](../../src/edb/core/engine.py) |

The names of the internal tables are listed once in [`src/edb/core/tables.py`](../../src/edb/core/tables.py); [`tests/unit/test_unit_tables.py`](../../tests/unit/test_unit_tables.py) checks that the stores create exactly those tables.

## Flow diagram

```mermaid
flowchart LR
  subgraph in["Inputs"]
    lib["Python caller"]
    http["HTTP JSON request"]
    nl["eBot natural-language text"]
    clicmd["edb CLI command"]
  end
  http --> val["Validation: pydantic, json_limits, InputValidator"]
  val --> authz["JWT check, revocation check, RBAC permission"]
  authz --> stores["Stores: sql, docs, kv, graph, fts"]
  nl --> san["PromptSanitizer"]
  san --> tr["NLQueryTranslator (rule-based or OpenAI-compatible)"]
  tr --> qp["QueryParser and QueryPlanner"]
  qp --> stores
  lib --> stores
  clicmd --> stores
  stores --> eng["StorageEngine"]
  authz --> audit["AuditLogger (hash chain)"]
  audit --> eng
  eng --> file[("SQLite file plus -wal and -shm")]
  file --> bk["edb backup: online backup copy"]
  bk --> rs["edb restore: validated copy replaces the file"]
  rs --> file
```

## Persistence

- **File databases** use SQLite WAL journal mode, set on every new connection by `_enable_wal()` in [`src/edb/core/engine.py`](../../src/edb/core/engine.py). The first switch of a new file is retried until the busy timeout ([`tests/integration/test_wal_cold_start_processes.py`](../../tests/integration/test_wal_cold_start_processes.py)). eDB sets no `synchronous` pragma, so SQLite's default for the build in use applies; durability under power loss is not verified.
- **In-memory databases** (`:memory:`) are a named `memdb` database shared by the engine's connections and lost on `close()` or process exit.
- **Transactions** are SQLite savepoints opened by `Database.transaction()` ([`src/edb/core/database.py`](../../src/edb/core/database.py)); an interrupt or error rolls the block back ([`tests/unit/test_unit_interrupts.py`](../../tests/unit/test_unit_interrupts.py)).
- **Backup and restore**: `edb backup` uses SQLite's online backup API; `edb restore` copies the source to a temporary file next to the target, validates it with `StorageEngine.backup_problem()` (read-only open, `PRAGMA quick_check`, at least one eDB table, no live `-wal`) and only then replaces the target ([`src/edb/cli.py`](../../src/edb/cli.py)).
- **Expiry**: key-value entries with a TTL are pruned (`prune_expired()` in `src/edb/core/keyvalue.py`); expired revoked-token rows are removed at service start (`src/edb/api/dependencies.py`).
- **Retention, export and schema versioning**: none implemented beyond the above.

## Provenance and evidence records produced

- **Runtime provenance (ADR-205, EI09)**: eDB stores no provenance for any record (no source identity, epoch, sequence or clock-uncertainty fields on stored data).
- **Audit records**: the audit log is a local hash chain over every stored field, keyed with HMAC-SHA256 when `EDB_AUDIT_KEY` is set (hash versions 2 and 3 in [`src/edb/security/audit.py`](../../src/edb/security/audit.py)); `GET /admin/audit/verify` checks the chain ([`src/edb/api/routes/admin.py`](../../src/edb/api/routes/admin.py)). It is an application audit log, not an ADR-208 evidence record.
- **Build and test evidence (ADR-208)**: CI uploads coverage reports to Codecov and the wheel as a workflow artifact (`edb-wheel`, 90-day retention) in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). `release.yml` defines checksums (`SHA256SUMS.txt`), CycloneDX and SPDX SBOMs and Sigstore bundles for release files; no successful `release.yml` run is on record. No typed EC06 test receipt is produced.

## Current state

eDB is a self-contained host store. Data enters through the library, the CLI or the HTTP API and stays in one SQLite file. No data flows between eDB and any other organisation repository at runtime. The only cross-repository flows are copies of the source (eApps `desktop-apps/edb`) and the composer's listing in embeddedos-stack `ecosystem.json`.

## Target state (v10.2.1)

```mermaid
flowchart LR
  dev["eos device: EC10 observation with EC18 time fields"] --> brk["Broker or eIPC (Z2)"]
  brk --> evt["eos-eventd (eDB adapter, Z2)"]
  z6["Z6 desired state"] --> evt
  evt --> store["eDB: events, state, outbox, provenance"]
  store --> api["eos-apid and workflow (Z2)"]
  store --> ctx["eos-contextd: governed context, EC14 (optional)"]
  ctx --> agent["Agent or MCP (Z3, proposal only)"]
```

Caption: target data flow from architecture.md section 5.1; nothing in it is implemented.

- Store EC10 observations, requests and results with identity, epoch, sequence, timestamp and clock uncertainty, freshness, units and quality; reject stale, duplicate and wrong-unit inputs (EC10 negative tests).
- Carry EC18 time and counter fields and survive clock jump, counter wrap and reset (EC18 negative tests).
- Provide a bounded, deduplicated, prioritised offline outbox; a restart never authorizes command replay (architecture.md sections 5.1 and 5.2; EI09).
- Produce EC14 context with provenance and freshness; retrieval inherits permissions and rejects or labels stale inputs (architecture.md section 5.4).
- Keep host state, migration and backup (architecture.md section 10).
- Name the evidence store, retention and owner for eDB CI evidence (EI18, EC06).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No EC10 observation, request or result storage and no outbox | No match for `outbox` or `observation` in `src/edb/`; [`README.md`](../../README.md) "Status" says outbox semantics are still to be established | EI09 |
| No EC18 epoch or monotonic counter on stored records; timestamps are wall-clock only | `expires_at` in `src/edb/core/keyvalue.py`; `timestamp` in `src/edb/security/audit.py` | EI09 |
| No provenance fields on stored data | Data object table above | EI09 |
| EC14 lists eDB as a producer, but the contract index holds no schema for EC14 | `contract-index.csv` row EC14 (`current_schema_ref` none) | EI02 |
| Power-loss durability is not tested; the only test named for crash recovery asserts a constant | [`tests/simulation/test_emulation_simulation.py`](../../tests/simulation/test_emulation_simulation.py) | EI09 |
| No typed test receipts (EC06) and no named evidence store, retention and owner for eDB | `ci.yml` uploads only coverage and the wheel artifact | EI18 |
