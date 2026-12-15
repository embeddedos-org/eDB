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

## Trust boundaries and zones

**Today.** eDB has these boundaries:

1. **HTTP boundary**: between HTTP clients and the FastAPI service; every data route requires a bearer token and a role permission.
2. **Outbound provider boundary**: between the service and an OpenAI-compatible API, crossed only when `EDB_EBOT_PROVIDER=openai` is configured.
3. **File-system boundary**: the database file, its journal files and backups are protected by the host's file permissions; eDB does not manage them.
4. **Library boundary**: in library mode the calling process is trusted with the whole database; the HTTP controls do not apply.
5. **CI and release boundary**: GitHub Actions workflows with the tokens and identities they are granted.

**Target (ADR-207).** On the gateway, eDB runs in zone Z2 (restricted local services) as the `eos-eventd` adapter and, optionally, in `eos-contextd`. Identity and policy come from Z1 (eSec `eos-trustd`). Z3 agents and model workers receive context only through governed retrieval and can only propose. Z6 desired state enters only through `eos-eventd`. Z5 (engineering and CI) has no runtime authority.

```mermaid
flowchart LR
  subgraph today["Today"]
    cl["HTTP client"] -->|"bearer token"| svc["eDB service: auth, RBAC, audit"]
    svc --> db[("SQLite file")]
    lib["Library caller (trusted process)"] --> db
    svc -. "optional, outbound" .-> llm["OpenAI-compatible API"]
    ci["CI and release workflows (Z5)"] --> art["Release artifacts"]
  end
  subgraph target["Target (ADR-207), not implemented"]
    z1["Z1 eSec eos-trustd: identity and policy"] --> z2["Z2 eos-eventd and eos-contextd with eDB library"]
    z6["Z6 desired state"] --> z2
    z2 -->|"governed, provenanced context"| z3["Z3 agents and model workers: proposal only"]
  end
```

## Identities, keys and signing

**Present.**

- Local user identities with three roles, `admin`, `read_write` and `read_only`, and ten permissions ([`src/edb/auth/models.py`](../../src/edb/auth/models.py)).
- Access and refresh tokens signed with HS256 (PyJWT), each carrying a unique `jti` so it can be revoked ([`src/edb/auth/jwt_handler.py`](../../src/edb/auth/jwt_handler.py)); revocation per token and per user ([`src/edb/auth/token_blacklist.py`](../../src/edb/auth/token_blacklist.py)).
- Secrets are supplied through `EDB_*` settings read by [`src/edb/config.py`](../../src/edb/config.py).
- Release signing is defined as Sigstore cosign keyless signing in the `release` job of `release.yml`; PyPI publication is defined with OIDC trusted publishing. No successful `release.yml` run is on record, so no published signature is verified.

**Required by the design.**

- Identity and authorization in EoS profiles come from eSec; eDB keeps no repository-local identity authority there (ADR-207 clause 8; EI09).
- Build, release signing, maintenance, factory and runtime authorities are separate; a CI job does not hold field authority (ADR-205; EI10).
- Peer identity for runtime events is authenticated and replay-protected before eDB stores them (EI09; EC10).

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

## Controls present today

| Control | Where | Test evidence |
| --- | --- | --- |
| Password hashing with bcrypt and a password-strength rule | `src/edb/auth/users.py` | [`tests/unit/test_unit_users.py`](../../tests/unit/test_unit_users.py) |
| Token verification, revocation and logout | `src/edb/auth/jwt_handler.py`, `src/edb/auth/token_blacklist.py`, `src/edb/api/dependencies.py` | [`tests/integration/test_api_token_revocation.py`](../../tests/integration/test_api_token_revocation.py), [`tests/unit/test_unit_token_blacklist.py`](../../tests/unit/test_unit_token_blacklist.py) |
| Per-route permission checks (`require_permission`) | [`src/edb/api/dependencies.py`](../../src/edb/api/dependencies.py), `src/edb/api/routes/*.py` | [`tests/unit/test_unit_rbac.py`](../../tests/unit/test_unit_rbac.py), [`tests/integration/test_api_sql_admin_auth.py`](../../tests/integration/test_api_sql_admin_auth.py) |
| Raw SQL restricted to the `db:raw_sql` permission, which only `admin` holds | `src/edb/api/routes/sql.py`, `src/edb/auth/models.py` | `tests/integration/test_api_sql_admin_auth.py` |
| Last-admin protection | `src/edb/auth/users.py` | [`tests/unit/test_unit_users.py`](../../tests/unit/test_unit_users.py) |
| Request validation: pydantic models, JSON depth and non-finite limits, paging bounds, identifier rules | [`src/edb/api/validation.py`](../../src/edb/api/validation.py), [`src/edb/core/json_limits.py`](../../src/edb/core/json_limits.py), [`src/edb/core/paging.py`](../../src/edb/core/paging.py), [`src/edb/security/input_validation.py`](../../src/edb/security/input_validation.py) | [`tests/integration/test_api_json_depth_limit.py`](../../tests/integration/test_api_json_depth_limit.py), [`tests/unit/test_unit_input_validation.py`](../../tests/unit/test_unit_input_validation.py) |
| Rate limiting per client address and a configured CORS origin list | [`src/edb/api/middleware.py`](../../src/edb/api/middleware.py), [`src/edb/api/app.py`](../../src/edb/api/app.py) | [`tests/integration/test_api_rate_limit_cors.py`](../../tests/integration/test_api_rate_limit_cors.py) |
| Service binds to `127.0.0.1` unless configured otherwise | `api_host` default in `src/edb/config.py` | [`tests/unit/test_unit_cli.py`](../../tests/unit/test_unit_cli.py) (`edb serve` default host) |
| Hash-chained audit log, HMAC-keyed when an audit key is set, with chain and checkpoint verification | `src/edb/security/audit.py`; `GET /admin/audit/verify` in [`src/edb/api/routes/admin.py`](../../src/edb/api/routes/admin.py) | [`tests/unit/test_unit_audit.py`](../../tests/unit/test_unit_audit.py) |
| Report of views and triggers that reach internal tables (`edb check`, startup warning) | [`src/edb/core/schema_check.py`](../../src/edb/core/schema_check.py) | [`tests/unit/test_unit_schema_check.py`](../../tests/unit/test_unit_schema_check.py) |
| eBot input sanitizer and translation check | [`src/edb/ebot/sanitizer.py`](../../src/edb/ebot/sanitizer.py) | [`tests/unit/test_unit_ebot.py`](../../tests/unit/test_unit_ebot.py) |
| Container runs as a non-root user | [`Dockerfile`](../../Dockerfile) (`USER edb`) | not verified by a test |

## Controls the design requires

- **Identity delegation**: no repository-local identity authority in an EoS profile; identity and authorization from eSec (ADR-207 clause 8; EI09).
- **Authenticated, fresh runtime input**: observations and requests are accepted only with authenticated identity, epoch, sequence and freshness, and stale, duplicate and replayed inputs are rejected (EC10, EC18; EI09).
- **Governed context**: retrieval inherits permissions, carries provenance and rejects or labels stale or conflicting inputs; agents receive context, never authority (architecture.md section 5.4; EC14; ADR-207).
- **No control authority**: eDB has no path to a HAL or actuator; a stored request or a restart never authorizes command replay (ADR-207 clauses 1 and 2; architecture.md section 5.1).
- **Separated authorities and signed artifacts**: releases are signed by the release authority defined in ADR-205, with typed evidence per exact artifact (ADR-208).
- **Admission rule**: a component with open private security findings cannot enter a profile until they are fixed or owner-accepted (ADR-207 clause 9; EI15).
- **Isolation evidence**: isolation claims need enforcement plus tests; names and process boundaries alone are not evidence (ADR-207 clause 10).
- **Secrets and data protection with evidence**: deployment secrets come from the key and secret handling defined by the release and runtime authorities (ADR-205), and any statement about protection of stored data cites the implementation and the test that exercises it (ADR-208).

## Current state

eDB provides application-level authentication, role-based authorization, input validation, rate limiting and a hash-chained audit log for its HTTP service, each with unit or integration tests listed above. Identity is local to eDB. Release integrity controls are defined in `release.yml` but have no successful run on record. No ADR-207 reference record exists.

## Target state (v10.2.1)

eDB runs in Z2 inside gateway units, with identity from eSec, authenticated and fresh runtime input, provenanced context for Z3 consumers, no control authority, and releases signed under ADR-205 with ADR-208 evidence. The ADR-207 reference record (`decisions/RATIFY-ADR-207.md`) states these consequences for eDB.

## Gaps that are not security findings

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| Identity is implemented inside eDB instead of being delegated to eSec in profiles | `src/edb/auth/`; ADR-207 clause 8 | EI09 |
| No ADR-207 reference record | No `decisions/` directory at 7726eac | [eDB#434](https://github.com/embeddedos-org/eDB/issues/434) |
| Release integrity controls (SBOM, checksums, signatures) are defined but no release run has completed | `release.yml`; `release.yml` run list (19 runs, all `failure`) | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
