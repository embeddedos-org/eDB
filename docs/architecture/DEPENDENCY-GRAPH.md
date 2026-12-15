# eDB: Dependency graph

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Build and runtime dependencies

### Python package (`edb`)

Declared in [`pyproject.toml`](../../pyproject.toml). All Python requirements are minimum versions (`>=`); there is no Python lock file or requirements file in the repository, so the installed versions depend on the resolver at install time.

| Dependency | Declared constraint | Used for | Scope |
| --- | --- | --- | --- |
| Python | `>=3.11` (`requires-python`) | Interpreter; `sqlite3` from the standard library | Runtime |
| SQLite (through `sqlite3`) | Not declared; README says `:memory:` needs 3.36 or newer | Storage engine, WAL, FTS5, `memdb` VFS | Runtime; version comes from the Python build |
| fastapi | `>=0.115.0` | HTTP service | Runtime |
| uvicorn[standard] | `>=0.27.0` | ASGI server for `edb serve` | Runtime |
| pydantic | `>=2.13.5` | Models and validation | Runtime |
| pydantic-settings | `>=2.1.0` | `EDB_*` configuration | Runtime |
| PyJWT | `>=2.8.0` | Access and refresh tokens | Runtime |
| bcrypt | `>=4.1.0` | Password hashing | Runtime |
| cryptography | `>=50.0.1` | AES-GCM helper, PBKDF2 | Runtime |
| python-multipart | `>=0.0.9` | Form parsing for FastAPI | Runtime |
| openai | `>=1.12.0` (extra `ebot`) | Optional eBot LLM provider | Optional runtime |
| pytest, pytest-cov, pytest-asyncio, httpx, ruff, mypy | `>=` minimums (extra `dev`) | Tests, lint, type check | Development |
| setuptools, wheel | `setuptools>=68.0` (`[build-system]`) | Build backend | Build |

The core engine (`src/edb/core/`) imports only the standard library, so `examples/quickstart.py` runs with `PYTHONPATH=src` and no installed dependencies ([`README.md`](../../README.md), "Library use").

### UI prototype (npm)

Declared in [`package.json`](../../package.json) with caret or tilde ranges; exact versions are pinned in [`package-lock.json`](../../package-lock.json). Locked versions at 7726eac include react 19.2.8, react-dom 19.2.8, vite 6.4.2, vitest 2.1.9 and typescript 5.7.3.

### Container

[`Dockerfile`](../../Dockerfile) builds from `python:3.12-slim` (tag, not digest) and installs the package with `pip install .`.

### CI tooling

GitHub Actions used by [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) are referenced by major-version tag (`actions/checkout@v7`, `actions/setup-python@v7`, `codecov/codecov-action@v7`, `actions/upload-artifact@v4`, `softprops/action-gh-release@v2`). The reusable organisation workflow in [`.github/workflows/linked-issue.yml`](../../.github/workflows/linked-issue.yml) is referenced by commit SHA. Release tooling in `release.yml` adds Docker Buildx and QEMU actions, `pypa/gh-action-pypi-publish`, `anchore/sbom-action` and `sigstore/cosign-installer`.

## Organisation repositories consumed and consuming

| Repository | Direction | Relationship today | Target (v10.2.1) |
| --- | --- | --- | --- |
| `.github` | eDB consumes | Reusable `linked-issue-policy.yml` (pinned SHA) in `linked-issue.yml`; organisation security policy linked from [`SECURITY.md`](../../SECURITY.md) | Workflow guard and approval gate called from `ci.yml`; files reduced to the allowlist (EI18, [eDB#431](https://github.com/embeddedos-org/eDB/issues/431)) |
| embeddedos-stack | Consumes eDB | Lists eDB in `ecosystem.json` (path `backend/eDB`, type backend, release targets binary and docker) | Component lock and profile entry in library mode (EI09) |
| eApps | Consumes eDB | Vendors a copy in `desktop-apps/edb` | Pinned reference instead of a copy (EI21) |
| eOffice | Will consume eDB | None in eDB | Generic storage moves to eDB (EI21) |
| eSec | eDB will consume | None | Identity and authorization delegated to eSec (ADR-207 clause 8, EI09) |
| eos, eIPC | eDB will consume | None | EC10 observations and EC18 time fields through `eos-eventd` (EI19, EI09) |
| eAI, eFlow, eVera | Will consume eDB context | None | EC14 context; `eos-contextd` co-owned with eAI (EI09) |

eDB imports no code from any organisation repository at 7726eac.

## Dependency diagram

```mermaid
flowchart TB
  subgraph runtime["Runtime (pyproject.toml)"]
    py["Python 3.11+ and sqlite3"]
    fastapi["fastapi, uvicorn, pydantic, pydantic-settings"]
    authlibs["PyJWT, bcrypt, cryptography"]
    openai["openai (extra ebot, optional)"]
  end
  subgraph ui["UI prototype (package-lock.json)"]
    react["react, react-dom"]
    vite["vite, vitest, typescript"]
  end
  edb["eDB 3.0.1"] --> py
  edb --> fastapi
  edb --> authlibs
  edb -. "optional" .-> openai
  edbui["eDB UI prototype"] --> react
  edbui --> vite
  stack["embeddedos-stack ecosystem.json"] --> edb
  eapps["eApps desktop-apps/edb (copy)"] -. "vendored" .-> edb
  gh[".github linked-issue-policy.yml"] --> ci["eDB CI"]
  edb -. "target" .-> esec["eSec identity"]
  edb -. "target" .-> eventd["eos-eventd: EC10, EC18 from eos and eIPC"]
```

## Licence notes

- eDB is MIT licensed ([`LICENSE`](../../LICENSE), [`NOTICE`](../../NOTICE); `license = {text = "MIT"}` in `pyproject.toml`).
- Upstream licences are as published by each dependency; the repository holds no licence inventory. `release.yml` defines CycloneDX and SPDX SBOM generation, which would list them; no successful `release.yml` run is on record, so no published SBOM is verified.
- The optional `openai` extra connects to a third-party service; its terms apply to deployments that enable it.

## Current state

- Runtime dependencies are declared with lower bounds only; the npm prototype is locked by `package-lock.json`.
- No organisation code is imported. The relationships to embeddedos-stack and eApps are a listing and a copy, not pinned references.
- embeddedos-stack `ecosystem.json` (at stack commit bf799e0) gives eDB the build command `pip install -r requirements.txt && pyinstaller edb.spec` and the install command `pip install -r requirements.txt`. Neither `requirements.txt` nor `edb.spec` exists in eDB at 7726eac; the repository builds with `python -m build` (`ci.yml`, job `build`).

## Target state (v10.2.1)

- eDB is composed by embeddedos-stack through a component lock and enters profiles in library mode only (ADR-203 composer role; EI09).
- eApps replaces its copy with a pinned reference (EI21); eOffice storage moves to eDB (EI21).
- Identity comes from eSec (ADR-207 clause 8).
- Build inputs for each released artifact are identified exactly, so that evidence binds to an exact artifact (ADR-208).
- Workflow files are reduced to the organisation allowlist with the guard and approval gate (EI18).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| embeddedos-stack's build and install commands for eDB name files that do not exist in eDB | embeddedos-stack `ecosystem.json` eDB entry; no `requirements.txt` or `edb.spec` in eDB at 7726eac | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| eApps vendors a copy of eDB instead of a pinned reference | eApps `desktop-apps/edb`; architecture.md ownership row for eApps | EI21 |
| Python build inputs are not locked, so a release cannot name the exact dependency set its evidence applies to | `pyproject.toml` (`>=` constraints only); no lock or requirements file | EB:B13 (hashed lock files in all repositories, architecture.md section 6.1) |
| Workflow files outside the organisation allowlist; no workflow guard or approval gate in `ci.yml` | 12 files in `.github/workflows/`, of which `auto-assign.yml`, `book-build.yml`, `deploy-pages.yml`, `linked-issue.yml`, `nightly.yml`, `sync-release-branch.yml`, `video-build.yml` and `weekly.yml` are not allowlisted names | [eDB#431](https://github.com/embeddedos-org/eDB/issues/431), EI18 |
