# eDB: Security architecture

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

This file describes assets, trust boundaries and controls. Open security findings are tracked through private security advisories (backlog item EI15); this document does not describe them. Vulnerability reports follow [`SECURITY.md`](../../SECURITY.md), which points to the organisation security policy.

## Assets

| Asset | Where it lives |
| --- | --- |
| Stored application data (tables, documents, key-value entries, graph, full-text indexes) | The SQLite database file and its `-wal` and `-shm` files ([`src/edb/core/engine.py`](../../src/edb/core/engine.py)) |
| Backup files | Paths chosen by the operator for `edb backup` ([`src/edb/cli.py`](../../src/edb/cli.py)) |
| User accounts and password hashes | `_edb_users` ([`src/edb/auth/users.py`](../../src/edb/auth/users.py)) |
| Token signing secret, encryption key, audit key | `EDB_JWT_SECRET`, `EDB_ENCRYPTION_KEY`, `EDB_AUDIT_KEY` settings ([`src/edb/config.py`](../../src/edb/config.py)) |
| Audit log integrity | `_edb_audit_log` hash chain ([`src/edb/security/audit.py`](../../src/edb/security/audit.py)) |
| Optional LLM provider API key | `EDB_EBOT_OPENAI_API_KEY` setting (`src/edb/config.py`) |
| Release artifacts and their integrity records | Wheels, sdist, container image, checksums, SBOMs and signature bundles defined in [`.github/workflows/release.yml`](../../.github/workflows/release.yml) |
| Target: events, outbox, provenance and governed context | Not implemented; would live in the same store (EI09) |

## Trust boundaries and zones

**Today.** eDB has these boundaries:

1. **HTTP boundary**: between HTTP clients and the FastAPI service; every data route requires a bearer token and a role permission (`require_permission` in [`src/edb/api/dependencies.py`](../../src/edb/api/dependencies.py)).
2. **Outbound provider boundary**: between the service and an OpenAI-compatible API, crossed only when `EDB_EBOT_PROVIDER=openai` is configured.
3. **File-system boundary**: the database file, its journal files and backups are protected by the host's file permissions; eDB does not manage them.
4. **Library boundary**: in library mode the calling process is trusted with the whole database; the HTTP controls do not apply.
5. **Browser boundary**: the UI prototype and `browser/edb.html` run in a browser and call a service on `localhost:3001` that eDB does not provide.
6. **CI and release boundary**: GitHub Actions workflows with the tokens and identities they are granted (`permissions:` blocks in each workflow file).

**Zones (ADR-207; diagram `06-runtime.mmd`).** The design places eDB's runtime roles as follows. Diagram `04-hardware-authorization.mmd` (hardware generation and release gates) assigns eDB no node.

| Zone | Definition (architecture.md section 5.3) | eDB placement | Source |
| --- | --- | --- | --- |
| Z0 | Device-local controller, ingress and protection | None. eDB is not an MCU database ("Mandatory MCU database" is explicitly not owned) and has no device code | architecture.md ownership row |
| Z1 | eSec trust, policy, key use and separately protected audit | eDB consumes identity and policy from `eos-trustd`; relation to `eos-auditd` undefined (gap) | ADR-207 clause 8; register C12 |
| Z2 | Restricted local services: adapter, event and state, operator API, workflow, model admission | `eos-eventd` (eDB adapter) and `eos-contextd` (eDB with eAI), eDB in library mode; diagram 06 nodes `EVT` and `CTX` | architecture.md section 5.1; EI19; EI09 |
| Z3 | Inference workers, media parsers, agents, MCP, third-party apps, connectors | Receives governed context from eDB through flow F12; never authority | architecture.md section 5.4 |
| Z4 | Maintenance and updater, factory, repair | None; eDB data migration during update is a register HW19 share (see [EXECUTION-FLOW.md](EXECUTION-FLOW.md#gaps)) | register HW19 |
| Z5 | Engineering, editor, CI and lab | eDB's CI and release workflows | architecture.md section 5.3 |
| Z6 | Tenant-scoped site, fleet and cloud | Desired state enters eDB only through `eos-eventd` (flow F22); approved summaries leave through the outbox (flow F23) | diagram 06 edges; flow matrix |
| Not placed | - | eDB HTTP service, container image, UI prototype and eBot assistant | end-to-end-flow.md gap 28; EI30 |

```mermaid
flowchart LR
  subgraph today["Today"]
    cl["HTTP client"] -->|"bearer token"| svc["eDB service: auth, RBAC, audit"]
    svc --> db[("SQLite file")]
    lib["Library caller (trusted process)"] --> db
    svc -. "optional, outbound" .-> llm["OpenAI-compatible API"]
    ui["UI prototype in browser"] -. "localhost:3001" .-> ext["eOffice API server"]
    ci["CI and release workflows (Z5)"] --> art["Release artifacts"]
  end
  subgraph target["Target (ADR-207), not implemented"]
    z1["Z1 eos-trustd: identity and policy"] --> z2["Z2 eos-eventd and eos-contextd with eDB library"]
    z6["Z6 desired state"] -->|"flow F22"| z2
    z2 -->|"flow F12: governed, provenanced context"| z3["Z3 agents and model workers: proposal only"]
    z2 -.->|"flow F17"| z1a["Z1 eos-auditd"]
  end
```

## Identities, keys and signing

**Present.**

- Local user identities with three roles, `admin`, `read_write` and `read_only`, and ten permissions ([`src/edb/auth/models.py`](../../src/edb/auth/models.py)).
- Access and refresh tokens signed with HS256 (PyJWT), each carrying a unique `jti` so it can be revoked ([`src/edb/auth/jwt_handler.py`](../../src/edb/auth/jwt_handler.py)); revocation per token and per user ([`src/edb/auth/token_blacklist.py`](../../src/edb/auth/token_blacklist.py)).
- Secrets are supplied through `EDB_*` settings read by `src/edb/config.py`.
- Release signing is defined as Sigstore cosign keyless signing in the `release` job of `release.yml`; PyPI publication is defined with OIDC trusted publishing (`id-token: write`). No successful `release.yml` run is on record, so no published signature is verified.

**Required by the design.**

- Identity and authorization in EoS profiles come from eSec; eDB keeps no repository-local identity authority there (ADR-207 clause 8; EI09).
- Build, release signing, maintenance, factory and runtime authorities are separate; a CI job does not hold field authority (ADR-205; EI10).
- Peer identity for runtime events is authenticated and replay-protected before eDB stores them (EI09; EC10; flow F05).

## Supply-chain controls

| Control | Where |
| --- | --- |
| Code scanning | [`.github/workflows/codeql.yml`](../../.github/workflows/codeql.yml) |
| OSSF Scorecard | [`.github/workflows/scorecard.yml`](../../.github/workflows/scorecard.yml) |
| SBOM (CycloneDX and SPDX), SHA-256 checksums, cosign bundles | `release` job in `release.yml` (defined; no successful run on record) |
| Locked npm dependency tree for the UI prototype | [`package-lock.json`](../../package-lock.json) |
| Review by code owners on every path | [`CODEOWNERS`](../../CODEOWNERS) |
| Linked-issue policy through the organisation reusable workflow, pinned by commit | [`.github/workflows/linked-issue.yml`](../../.github/workflows/linked-issue.yml) |
| Lint and type check on every push and pull request | `ruff check .` and `mypy .` in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) |
| Scheduled dependency and secret scans | `nightly.yml`, `weekly.yml` (scan steps listed in [EXECUTION-FLOW.md](EXECUTION-FLOW.md#build-test-and-release-flow)) |

## Controls present today

| Control | Where | Test evidence |
| --- | --- | --- |
| Password hashing with bcrypt and a password-strength rule | `src/edb/auth/users.py` | [`tests/unit/test_unit_users.py`](../../tests/unit/test_unit_users.py) |
| Token verification, revocation and logout | `src/edb/auth/jwt_handler.py`, `src/edb/auth/token_blacklist.py`, `src/edb/api/dependencies.py` | [`tests/integration/test_api_token_revocation.py`](../../tests/integration/test_api_token_revocation.py), [`tests/unit/test_unit_token_blacklist.py`](../../tests/unit/test_unit_token_blacklist.py) |
| Per-route permission checks (`require_permission`) | `src/edb/api/dependencies.py`, `src/edb/api/routes/*.py` | [`tests/unit/test_unit_rbac.py`](../../tests/unit/test_unit_rbac.py), [`tests/integration/test_api_sql_admin_auth.py`](../../tests/integration/test_api_sql_admin_auth.py) |
| Raw SQL restricted to the `db:raw_sql` permission, which only `admin` holds | `src/edb/api/routes/sql.py`, `src/edb/auth/models.py` | `tests/integration/test_api_sql_admin_auth.py` |
| Internal tables and views refused as targets of the table routes | `_reject_internal_table`, `_reject_view` in `src/edb/api/routes/sql.py` | `tests/integration/test_api_sql_admin_auth.py` |
| Last-admin protection | `src/edb/auth/users.py` | `tests/unit/test_unit_users.py` |
| Request validation: pydantic models, JSON depth and non-finite limits, paging bounds, identifier rules | [`src/edb/api/validation.py`](../../src/edb/api/validation.py), [`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py), [`src/edb/core/paging.py`](../../src/edb/core/paging.py), [`src/edb/security/input_validation.py`](../../src/edb/security/input_validation.py) | [`tests/integration/test_api_json_depth_limit.py`](../../tests/integration/test_api_json_depth_limit.py), [`tests/unit/test_unit_input_validation.py`](../../tests/unit/test_unit_input_validation.py) |
| Rate limiting per client address and a configured CORS origin list | [`src/edb/api/middleware.py`](../../src/edb/api/middleware.py), [`src/edb/api/app.py`](../../src/edb/api/app.py) | [`tests/integration/test_api_rate_limit_cors.py`](../../tests/integration/test_api_rate_limit_cors.py) |
| Service binds to `127.0.0.1` unless configured otherwise | `api_host` default in `src/edb/config.py` | [`tests/unit/test_unit_cli.py`](../../tests/unit/test_unit_cli.py) |
| Hash-chained audit log, HMAC-keyed when an audit key is set, with chain and checkpoint verification | `src/edb/security/audit.py`; `GET /admin/audit/verify` in [`src/edb/api/routes/admin.py`](../../src/edb/api/routes/admin.py) | [`tests/unit/test_unit_audit.py`](../../tests/unit/test_unit_audit.py), [`tests/unit/test_unit_audit_concurrent_writers.py`](../../tests/unit/test_unit_audit_concurrent_writers.py) |
| Report of views and triggers that reach internal tables (`edb check`, startup warning) | [`src/edb/core/schema_check.py`](../../src/edb/core/schema_check.py) | [`tests/unit/test_unit_schema_check.py`](../../tests/unit/test_unit_schema_check.py) |
| eBot input sanitizer and role check on translated queries | [`src/edb/ebot/sanitizer.py`](../../src/edb/ebot/sanitizer.py) | [`tests/unit/test_unit_ebot.py`](../../tests/unit/test_unit_ebot.py) |
| Validated restore before replacing a database | `_cmd_restore` in `src/edb/cli.py`; `StorageEngine.backup_problem()` | `tests/unit/test_unit_cli.py` |
| Container runs as a non-root user | [`Dockerfile`](../../Dockerfile) (`USER edb`) | not verified by a test |

## Controls the design requires

General controls:

- **Identity delegation**: no repository-local identity authority in an EoS profile; identity and authorization from eSec (ADR-207 clause 8; EI09).
- **Authenticated, fresh runtime input**: observations and requests are accepted only with authenticated identity, epoch, sequence and freshness, and stale, duplicate and replayed inputs are rejected (EC10, EC18; flow F05 and flow F11; EI09).
- **Governed context**: retrieval inherits permissions, carries provenance and rejects or labels stale or conflicting inputs; agents receive context, never authority (architecture.md section 5.4; EC14; flow F12; register V1019, AO03).
- **Separated authorities and signed artifacts**: releases are signed by the release authority defined in ADR-205, with typed evidence per exact artifact (ADR-208).
- **Admission rule**: a component with open private security findings cannot enter a profile until they are fixed or owner-accepted (ADR-207 clause 9; EI15).
- **Isolation evidence**: isolation claims need enforcement plus tests; names and process boundaries alone are not evidence (ADR-207 clause 10).
- **Secrets and claims with evidence**: deployment secrets come from the key and secret handling defined by the release and runtime authorities (ADR-205), and every security statement in public documents cites its implementation and test (ADR-208; EI16).
- **Data lifecycle**: retention, deletion and export follow an eSec data policy and are tested at index and retrieval (register D10, S2-39, AO03).

Forbidden flows the eDB roles must deny (baseline flow matrix rows F28 to F34; each needs a negative test where eDB has a path):

| Flow | Forbidden path | What eDB must guarantee | Where it applies | Negative acceptance |
| --- | --- | --- | --- | --- |
| flow F28 | Z3 any to Z0 output or driver | Context served to Z3 carries no handle, command or route that reaches a HAL or actuator; eDB has no device path | `eos-contextd`, governed retrieval | Direct access negative test |
| flow F29 | Z3 any to Z1 key export or audit delete | No API that exports raw keys or deletes or rewrites audit entries is reachable from Z3 consumers | Audit store and any context API | No raw keys or audit deletion |
| flow F30 | Z2 ordinary or Z3 any to Z4 activation or slot write | eDB in Z2 holds no maintenance or activation role; data migration runs only under the separate maintenance role | `eos-eventd`, migration tooling (register HW19) | No maintenance access without separate role |
| flow F31 | Z5 coding agent or CI identity to Z5 production signing key | eDB CI jobs cannot self-sign or self-approve a release | `release.yml`, `ci.yml` | Attempt to self-sign or self-approve rejected |
| flow F32 | Z6 cloud or fleet to Z0 actuator | Desired state stored from Z6 (flow F22) is data, never a command forwarded to a device | `eos-eventd`, desired and reported state (register B06, I07) | Remote command bypass fails |
| flow F33 | Z3 model worker to arbitrary network or device node | A model call made on behalf of eDB uses an explicit, separate provider contract | eBot provider path, `eos-contextd` | Sandbox negative test |
| flow F34 | MQTT any topic to Z0 raw actuation | A stored or replayed broker message, retained message or acknowledgement never counts as permission | `eos-eventd`, outbox replay (register D06, I09) | Broker ACK or retained command is not permission |

## Current state

eDB provides application-level authentication, role-based authorization, input validation, rate limiting and a hash-chained audit log for its HTTP service, each with unit or integration tests listed above. Identity is local to eDB. Release integrity controls are defined in `release.yml` but have no successful run on record. No ADR-207 reference record exists. None of the forbidden-flow negative tests exists, because none of the target roles that would carry them is implemented.

## Target state (v10.2.1)

eDB runs in Z2 inside gateway units, with identity from eSec, authenticated and fresh runtime input, provenanced context for Z3 consumers, no control or maintenance authority, negative tests for flow F28 to flow F34 where it has a path, and releases signed under ADR-205 with ADR-208 evidence. The ADR-207 reference record (`decisions/RATIFY-ADR-207.md`) states these consequences for eDB.

## Gaps that are not security findings

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| Identity is implemented inside eDB instead of being delegated to eSec in profiles | `src/edb/auth/`; ADR-207 clause 8 | EI09 |
| No ADR-207 reference record | No `decisions/` directory at 7726eac | [eDB#434](https://github.com/embeddedos-org/eDB/issues/434) |
| Release integrity controls (SBOM, checksums, signatures) are defined but no release run has completed | `release.yml`; `release.yml` run list (19 runs, all `failure`) | [eDB#436](https://github.com/embeddedos-org/eDB/issues/436), EI27 |
| The HTTP service, container image, UI prototype and eBot assistant have no zone | end-to-end-flow.md numbered gap 28; architecture.md section 5.3 | EI30 |
| The relation between eDB's audit log and Z1 `eos-auditd` is not defined (register C12 "eSec + eDB audit sink", flow F17) | capability-register.md row C12; flow-matrix.csv row F17 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (see [DATA-FLOW.md](DATA-FLOW.md#gaps)) |
