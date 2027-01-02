# eDB: System overview

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Purpose and scope

eDB is an embedded multi-model database for host machines (gateways, servers, developer workstations). A Python engine built on the standard library `sqlite3` module exposes five data models behind one `Database` handle:

| Model | Attribute on `Database` | Module | Reachable over HTTP |
| --- | --- | --- | --- |
| Relational (SQL tables) | `db.sql` | [`src/edb/core/relational.py`](../../src/edb/core/relational.py) | `/sql` |
| Document (JSON collections) | `db.docs` | [`src/edb/core/document.py`](../../src/edb/core/document.py) | `/docs` |
| Key-value with optional TTL | `db.kv` | [`src/edb/core/keyvalue.py`](../../src/edb/core/keyvalue.py) | `/kv` |
| Graph (nodes, edges, traversal, shortest path) | `db.graph` | [`src/edb/core/graph.py`](../../src/edb/core/graph.py) | `/graph` |
| Full-text search (SQLite FTS5) | `db.fts` | [`src/edb/core/fts.py`](../../src/edb/core/fts.py) | No (library only) |

The handle is defined in [`src/edb/core/database.py`](../../src/edb/core/database.py). The same package provides three ways in:

- **Library**: `from edb.core.database import Database` ([`examples/quickstart.py`](../../examples/quickstart.py)).
- **CLI**: the `edb` console script (`[project.scripts]` in [`pyproject.toml`](../../pyproject.toml), implemented in [`src/edb/cli.py`](../../src/edb/cli.py)) with commands `serve`, `init`, `shell`, `backup`, `restore`, `check`, `admin create` and `version`.
- **HTTP service**: a FastAPI application ([`src/edb/api/app.py`](../../src/edb/api/app.py)) with route groups `/auth`, `/sql`, `/docs`, `/kv`, `/graph`, `/admin`, `/ebot` and `/health`, users, roles, token revocation and a hash-chained audit log.

The repository also holds a React/TypeScript database-manager UI prototype (`src/*.tsx`, [`index.html`](../../index.html)) and a single-file page ([`browser/edb.html`](../../browser/edb.html)). Both work on in-browser demo data, do not call the eDB HTTP API, and send eBot chat requests to `localhost:3001`, a route of eOffice's API server ([`src/hooks/useEBot.ts`](../../src/hooks/useEBot.ts); repository [`README.md`](../../README.md) "which this repo does not provide").

In the organisation design, eDB is the L6 (context and data) owner of host state, events, tasks, provenance and context storage ([README.md](README.md#role-in-the-ecosystem)), and the implementation home of the catalog clusters "Events and state" and "Context fabric" ([README.md](README.md#design-flow-traceability)).

## Out of scope

From the organisation ownership table and ADR-207, eDB does **not** own:

- a database on MCU images ("Mandatory MCU database" is explicitly not owned; [`README.md`](../../README.md) also says eDB is "not MCU images"). Three in-repository texts say otherwise: [`docs/manifest.json`](../manifest.json) describes a C/C++ engine for ARM Cortex-M and ESP32 that "fits in 64KB RAM", [`llms.txt`](../../llms.txt) calls eDB "an embedded database engine sized for MCU-class targets", and [`docs/site/index.html`](../site/index.html) says it "runs anywhere from MCUs to servers" (gap below);
- an artifact registry (that would duplicate the composer and release records);
- identity or authorization authority in an EoS profile (delegated to eSec, ADR-207 clause 8);
- model admission or text generation (eAI and eLLM, ADR-207 clause 3);
- device control: eDB has no path to a HAL or actuator, and the design forbids one (ADR-207 clause 2; flow F28, flow F32, flow F34);
- maintenance or update activation (Z4; flow F30).

## Context diagram

```mermaid
flowchart TB
  subgraph host["Host (gateway, server or workstation)"]
    caller["Python application (library mode)"]
    cli["edb CLI"]
    api["FastAPI service: edb serve"]
    core["eDB engine and stores"]
    file[("SQLite file (WAL)")]
    caller --> core
    cli --> core
    cli --> api
    api --> core
    core --> file
  end
  client["HTTP client"] --> api
  llm["OpenAI-compatible API (optional eBot provider)"]
  api -. "only if EDB_EBOT_PROVIDER=openai" .-> llm
  ui["UI prototype and browser/edb.html (demo data)"]
  eoff["eOffice API server :3001/api/ebot"]
  ui -. "eBot chat" .-> eoff
  stack["embeddedos-stack ecosystem.json"] -->|"lists eDB"| core
  eapps["eApps desktop-apps/edb (vendored copy)"]
  eapps -. "copy, not a pinned ref" .-> core
  subgraph target["Target (v10.2.1), not implemented"]
    eventd["eos-eventd adapter (Z2)"]
    esec["eSec eos-trustd identity (Z1)"]
    contextd["eos-contextd (optional, Z2)"]
    auditd["eSec eos-auditd (Z1)"]
  end
  eventd -.-> core
  esec -.-> api
  core -.-> contextd
  core -.-> auditd
```

## Deployment or build targets

| Target | Defined in | Notes |
| --- | --- | --- |
| Python wheel and sdist (`edb` 3.0.1, Python 3.11+) | [`pyproject.toml`](../../pyproject.toml); built by the `build` job in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | Setuptools build; package found under `src/` |
| Container image (Python 3.12 slim, runs `edb serve` on port 8000) | [`Dockerfile`](../../Dockerfile), [`docker-compose.yml`](../../docker-compose.yml) | `release.yml` defines a multi-arch push to GHCR; no successful `release.yml` run is on record (see [EXECUTION-FLOW.md](EXECUTION-FLOW.md)) |
| PyPI package | `pypi` job in [`.github/workflows/release.yml`](../../.github/workflows/release.yml) | Publication not verified |
| npm package for the UI prototype | `npm` job in [`.github/workflows/release.yml`](../../.github/workflows/release.yml) | Runs only when an npm token is configured; publication not verified. `package.json` is marked `"private": true` |
| Book PDF | [`.github/workflows/book-build.yml`](../../.github/workflows/book-build.yml) from [`docs/book/book.md`](../book/book.md) | Attached to releases and to the `dev-latest` prerelease |
| Promotional video | [`.github/workflows/video-build.yml`](../../.github/workflows/video-build.yml) from [`promo/`](../../promo/promo_scene.py) | Attached to published releases |
| Static product page | [`docs/site/`](../site/index.html), deployed by [`.github/workflows/deploy-pages.yml`](../../.github/workflows/deploy-pages.yml) | Documentation only |
| Gateway G profile unit (target) | architecture.md section 5.1; stage 9 | `eos-eventd` adapter and optional `eos-contextd`, eDB in library mode; not implemented (EI19, EI09) |

Python support declared: 3.11 and 3.12 classifiers in `pyproject.toml`; the CI test matrix runs 3.11, 3.12 and 3.13 on Ubuntu 22.04, macOS and Windows 2022 (`ci.yml`, job `test`).

## Current state

- A working host library, CLI and HTTP service exist and carry the unit and integration suites under [`tests/unit/`](../../tests/unit) and [`tests/integration/`](../../tests/integration). The latest `ci.yml` run on master at 7726eac concluded `success` (GitHub Actions run list, 2026-12-12); this is evidence that the CI jobs passed, not a coverage or qualification claim.
- [`README.md`](../../README.md) states that eDB "has not been qualified as a durable store for EoS gateways" and that "crash consistency and outbox semantics are still to be established".
- None of the design's runtime roles for eDB (event outbox, observations, tasks, provenance, `eos-eventd`, governed context) is implemented: a search of `src/edb/` for `outbox`, `observation`, `provenance` or `epoch` finds nothing. Of the 37 capability-register entries that name eDB, none is fully implemented; five are partial through `edb backup` and `edb restore` (D05, S2-14, S2-51) and the local audit log (C12, S2-36) ([README.md](README.md#design-flow-traceability)).
- A copy of eDB is vendored in eApps (`desktop-apps/edb`), eOffice has its own `@eoffice/edb` UI, and embeddedos-stack lists eDB in its `ecosystem.json` with a build command that names files eDB does not contain (see [DEPENDENCY-GRAPH.md](DEPENDENCY-GRAPH.md)).

## Target state (v10.2.1)

- **Role**: L6 host state, events, tasks, provenance and context storage; owner of the `eos-eventd` adapter (Z2) and co-owner of `eos-contextd` (architecture.md section 5.1; EI19, EI09).
- **Mode in profiles**: library mode only until provenance, outbox and power-loss tests exist (EI09).
- **Identity**: delegated to eSec; no repository-local identity authority in an EoS profile (ADR-207 clause 8; EI09).
- **Claims with evidence**: any statement about data protection, durability or readiness cites the implementation and the test that exercises it (ADR-208; EI16).
- **Operate stage**: "eDB manages host state, migration and backup" (architecture.md section 10).
- **Gate**: G3 connectivity and trust lists eDB with EI08, EI09, EI19, EI20, EI21 and EI30; G5 lists eDB for the AI profile only (architecture.md section 12.1).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| No event outbox, observation store, task store or provenance records | No match for `outbox`, `observation`, `provenance` in `src/edb/`; [`README.md`](../../README.md) "Status" | EI09 |
| `eos-eventd` adapter has no implementation | No adapter module in `src/edb/`; architecture.md section 5.1 table | EI19 |
| The design gives no zone or role to the HTTP service, container image, npm UI prototype and eBot assistant | [`src/edb/api/app.py`](../../src/edb/api/app.py), [`Dockerfile`](../../Dockerfile), `npm` job in `release.yml`, [`src/edb/ebot/`](../../src/edb/ebot/translator.py) | EI30, [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Schema migration is part of the design's Operate stage, but eDB has no schema version or migration mechanism | architecture.md section 10; [DATA-FLOW.md](DATA-FLOW.md#internal-tables) | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| Public descriptions in the repository place eDB on MCUs, contrary to the design and to the code | `docs/manifest.json` eDB entry (languages C and C++, platforms ARM Cortex-M and ESP32, "SQL database that fits in 64KB RAM", dependency on eos, v1.2.0 release files for Cortex-M); `llms.txt`; `docs/site/index.html`; architecture.md ownership row ("Mandatory MCU database" not owned) | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
