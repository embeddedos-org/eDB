# eDB: Architecture document set

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

This directory is the architecture document set for eDB, written to the organisation [architecture template](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/architecture-template.md). The [adoption map](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/adoption-map.md) assigns eDB the **full set**: all eight files, each with every required heading. The adoption map names no section of `architecture.md` as a seed for eDB, so the set is written from the repository code and from the eDB rows of the organisation design (L6 layer row, repository ownership table, gateway unit table, contract index, end-to-end flow stages 9 and 10).

This set does not replace the existing single-file overview [`docs/architecture.md`](../architecture.md), which describes the storage engine connection model in more detail. Where the two disagree, the code at the recorded commit is the reference.

## Role in the ecosystem

eDB sits on runtime layer **L6 (context and data)**. The adoption map row reads "Host storage, event outbox, observations (L6)". The organisation architecture gives it this target responsibility:

| Field | Value (target, from `architecture.md` section 2, repository ownership table) |
| --- | --- |
| Authoritative responsibility | Host state, events, tasks, provenance and context storage |
| Explicitly not owned | Mandatory MCU database, duplicate artifact registry, its own identity or authorization authority (delegated to eSec) |
| Current state recorded by the design | Multi-model storage and a security audit log are owned today; events, outbox, tasks and provenance are planned; encryption at rest is not verified; library mode only in profiles until provenance, outbox and power-loss tests exist |

In the gateway profile (architecture.md section 5.1) eDB is the owner of the `eos-eventd` adapter (zone Z2, no implementation, EI19) and co-owner with eAI of the optional `eos-contextd` unit (Z2, library first, not started, EI09). The design states that eDB "can be a host library or a service; no logical function needs its own process".

```mermaid
flowchart LR
  dev["eos device (EC10, EC18 producer)"] -. "target" .-> evt["eos-eventd (eDB adapter, Z2)"]
  evt -. "target" .-> edb["eDB (L6 host storage)"]
  edb -. "target: governed context (EC14)" .-> ctx["eos-contextd / agents (Z2, Z3)"]
  esec["eSec (identity, Z1)"] -. "target: identity delegated" .-> edb
  stack["embeddedos-stack (composer)"] -->|"lists eDB in ecosystem.json"| edb
  apps["eApps desktop-apps/edb"] -->|"vendored copy today (EI21)"| edb
  user["Python caller, edb CLI, HTTP client"] --> edb
```

Caption: solid edges exist today; dotted edges are target state from the organisation design.

## Audited maturity

**Alpha** (Phase 1 audit, 2026-12-15, as printed in the adoption map). The adoption map prints no audit IDs for eDB. The repository declares the same level: `Development Status :: 3 - Alpha` in [`pyproject.toml`](../../pyproject.toml) and the "Status" section of [`README.md`](../../README.md).

## Document index

| File | Content |
| --- | --- |
| [SYSTEM-OVERVIEW.md](SYSTEM-OVERVIEW.md) | Purpose, scope, context, build and deployment targets |
| [COMPONENT-DESIGN.md](COMPONENT-DESIGN.md) | Engine, stores, query layer, API, auth, audit, eBot, UI prototype; first design record for the `eos-eventd` adapter |
| [DATA-FLOW.md](DATA-FLOW.md) | Data objects, internal tables, persistence, backup and evidence |
| [DEPENDENCY-GRAPH.md](DEPENDENCY-GRAPH.md) | Python and npm dependencies, organisation neighbours, licences |
| [EXECUTION-FLOW.md](EXECUTION-FLOW.md) | CLI, library and HTTP entry points; CI and release flow; end-to-end stages |
| [ERROR-HANDLING.md](ERROR-HANDLING.md) | Exceptions, HTTP codes, CLI exit codes, timeouts, rollback, pass and fail semantics |
| [SECURITY-ARCHITECTURE.md](SECURITY-ARCHITECTURE.md) | Assets, trust boundaries, controls present and controls required |

## Organisation ADRs

| ADR | Relation | Ratification status in this repository |
| --- | --- | --- |
| [ADR-207](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-207-runtime-domains-trust-zones-and-local-control-authority.md) Runtime domains, trust zones and local control authority | Reference (ref), per the adoption map | Not started: there is no `decisions/` directory at 7726eac, so `decisions/RATIFY-ADR-207.md` does not exist. ADR-207 records the eDB consequence as "identity delegated to eSec" |
| [ADR-205](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-205-separate-draft-evidence-generation-signing-and-field-authority.md) Separate drafting, evidence, generation, signing and field authority | Cited by this set (template sections on provenance and signing); no record required by the adoption map | Not applicable |
| [ADR-208](https://github.com/embeddedos-org/.github/blob/master/decisions/ADR-208-typed-evidence-per-target-operation-and-artifact.md) Typed evidence per target, operation and artifact | Cited by this set (pass, fail and not-run semantics; evidence records); no record required by the adoption map | Not applicable |

## Contracts

From the [contract index](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/contracts/contract-index.csv):

| Contract | eDB role | Schema reference in the index | Current state in eDB |
| --- | --- | --- | --- |
| EC10 Observation / request / result | Consumer | eIPC `protocol/*.go`; baseline drafts | Not implemented: no source file under `src/edb/` handles observations, requests or results |
| EC14 Agent and context | Producer (with eFlow, eVera) | none | Not implemented; the index holds no schema yet |
| EC18 Time/counter | Consumer | none | Not implemented: no epoch or monotonic-counter field exists in eDB tables |
| EC17 Status/error | Producer (the index names "all runtime components") | none | eDB reports errors as Python exceptions and HTTP status codes ([ERROR-HANDLING.md](ERROR-HANDLING.md)); no namespaced EC17 codes |
| EC06 Test receipt | Indirect, through the EI18 evidence store | none | No test receipts produced |

## Backlog items owned

| Item | Title | eDB share (from the acceptance criteria) | GitHub issue |
| --- | --- | --- | --- |
| EI09 | Authenticated runtime events, model admission, context | "eDB stays library-mode until provenance, outbox and power-loss tests exist; identity and authorization are delegated to eSec" | [embeddedos-org/eSec#21](https://github.com/embeddedos-org/eSec/issues/21) |
| EI18 | Evidence store and CI hygiene | Remove committed large media (eDB about 22 MB); no `continue-on-error` or `\|\| true` in required jobs; stay inside the allowlisted workflow files | [embeddedos-org/.github#58](https://github.com/embeddedos-org/.github/issues/58) |
| EI19 | Gateway base units | `eos-eventd` (eDB adapter, Z2) gets an owner, a backup, a zone and a first design record in `docs/architecture` | [embeddedos-org/eos#629](https://github.com/embeddedos-org/eos/issues/629) |

Related repository issue: [eDB#431](https://github.com/embeddedos-org/eDB/issues/431) (consolidate workflows onto the allowlist and gate PR CI/CD on approval).

## Repository-local ADRs

None. The repository has neither `decisions/` nor `docs/adr/` at 7726eac. Design notes live in [`docs/architecture.md`](../architecture.md), in issue-numbered comments in the source (for example `src/edb/core/database.py`) and in [`CHANGELOG.md`](../../CHANGELOG.md).

## Current state

- Code: a Python package `edb` (version 3.0.1 in [`pyproject.toml`](../../pyproject.toml) and [`src/edb/__init__.py`](../../src/edb/__init__.py)) with a SQLite engine, five data models, a CLI, a FastAPI service and an optional query assistant; plus a React UI prototype ([`package.json`](../../package.json)).
- Architecture documentation before this set: [`docs/architecture.md`](../architecture.md) (single file), [`docs/api-reference.md`](../api-reference.md), [`docs/book/book.md`](../book/book.md).
- No ratification or reference records.

## Target state (v10.2.1)

- `decisions/RATIFY-ADR-207.md` merged as a reference record (adoption issue [eDB#434](https://github.com/embeddedos-org/eDB/issues/434)).
- This set kept current, with the `eos-eventd` first design record (EI19) moved from Proposed to Accepted by the eDB and eos maintainers.
- EI09, EI18 and EI19 acceptance criteria met for the eDB share.

## How to keep the set current

1. When a pull request changes a path cited here, update the citing file in the same pull request.
2. After each release tag, re-verify every "Current state" section and update "Last verified against" in all eight files.
3. When an EI item or the adoption map changes, update the "Target state (v10.2.1)" sections and the gaps tables.
4. Run `npx -y markdownlint-cli2 "docs/architecture/*.md"` before merging.

## Organisation design

- Package: <https://github.com/embeddedos-org/.github/tree/master/docs/ecosystem>
- End-to-end flow: <https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/end-to-end-flow.md>
- Adoption issue: <https://github.com/embeddedos-org/eDB/issues/434>
- Backlog issues: [EI09](https://github.com/embeddedos-org/eSec/issues/21), [EI18](https://github.com/embeddedos-org/.github/issues/58), [EI19](https://github.com/embeddedos-org/eos/issues/629)

## Gap tracking

The gaps in this set that no existing backlog item covered are tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (one checklist; P1 gaps have their own linked issues). Organisation-level gaps found in the same pass became backlog items EI27 to EI35 in the [ecosystem backlog](https://github.com/embeddedos-org/.github/blob/master/docs/ecosystem/backlog/ecosystem-backlog.yaml).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No ADR directory and no ADR-207 reference record | No `decisions/` or `docs/adr/` at 7726eac | [eDB#434](https://github.com/embeddedos-org/eDB/issues/434) |
| EC10, EC14, EC17 and EC18 are not implemented in eDB | `rg -i "outbox\|observation\|epoch" src/` finds nothing; see [DATA-FLOW.md](DATA-FLOW.md) | EI09 |
| Repository README places eDB in "the EoS services tier", while the design places it on layer L6 | [`README.md`](../../README.md), section "Where it fits in EoS"; architecture.md section 1.2 | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
