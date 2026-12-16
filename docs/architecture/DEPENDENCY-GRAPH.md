# eDB: Dependency graph

- Status: Proposed
- Last verified against: master at 7726eac
- Organisation design: EoS v10.2.1 (`.github/docs/ecosystem/`)

## Build and runtime dependencies

### Python package (`edb`)

Declared in [`pyproject.toml`](../../pyproject.toml). All Python requirements are minimum versions (`>=`); there is no Python lock file or requirements file in the repository, so the installed versions depend on the resolver at install time.

| Dependency | Declared constraint | Where declared | Used by | Scope |
| --- | --- | --- | --- | --- |
| Python | `>=3.11` | `requires-python` | Everything; `sqlite3` from the standard library | Runtime |
| SQLite (through `sqlite3`) | Not declared; 3.36 or newer needed for `:memory:` (`RuntimeError` in `src/edb/core/engine.py`); FTS5 needed for `fts.py` | Comes with the Python build | Storage core | Runtime |
| fastapi | `>=0.115.0` | `[project] dependencies` | `src/edb/api/` | Runtime |
| uvicorn[standard] | `>=0.27.0` | `[project] dependencies` | `edb serve` | Runtime |
| pydantic | `>=2.13.5` | `[project] dependencies` | API, query and eBot models | Runtime |
| pydantic-settings | `>=2.1.0` | `[project] dependencies` | `src/edb/config.py` | Runtime |
| PyJWT | `>=2.8.0` | `[project] dependencies` | `src/edb/auth/jwt_handler.py` | Runtime |
| bcrypt | `>=4.1.0` | `[project] dependencies` | `src/edb/auth/users.py` | Runtime |
| cryptography | `>=50.0.1` | `[project] dependencies` | `src/edb/security/encryption.py` | Runtime |
| python-multipart | `>=0.0.9` | `[project] dependencies` | FastAPI form parsing | Runtime |
| openai | `>=1.12.0` | extra `ebot` | `src/edb/ebot/llm_translator.py` | Optional runtime |
| pytest `>=9.1.1`, pytest-cov `>=4.1.0`, pytest-asyncio `>=0.23.0`, httpx `>=0.27.0`, ruff `>=0.16.5`, mypy `>=2.3.1` | Minimums | extra `dev` | Tests, lint, type check | Development |
| setuptools `>=68.0`, wheel | Minimums | `[build-system]` | Build backend | Build |

The storage core (`src/edb/core/`) imports only the standard library, so `examples/quickstart.py` runs with `PYTHONPATH=src` and no installed dependencies ([`README.md`](../../README.md), "Library use").

### UI prototype (npm)

Declared in [`package.json`](../../package.json) with caret or tilde ranges; exact versions are pinned in [`package-lock.json`](../../package-lock.json) (lockfile version 3).

| Package | Declared | Locked at 7726eac | Scope |
| --- | --- | --- | --- |
| react | `^19.1.0` | 19.2.8 | Runtime |
| react-dom | `^19.2.8` | 19.2.8 | Runtime |
| typescript | `~5.7.2` | 5.7.3 | Development |
| vite | `^6.3.1` | 6.4.2 | Development |
| @vitejs/plugin-react | `^4.4.1` | 4.7.0 | Development |
| vitest | `^2.0.0` | 2.1.9 | Development |
| @testing-library/react | `^16.0.0` | 16.3.3 | Development |
| @testing-library/jest-dom | `^6.5.0` | 6.9.1 | Development |
| jsdom | `^25.0.0` | 25.0.1 | Development |
| @types/react, @types/react-dom | `^19.1.0`, `^19.2.5` | 19.2.18, 19.2.5 | Development |

### Container

[`Dockerfile`](../../Dockerfile) builds from `python:3.12-slim` (tag, not digest) and installs the package with `pip install --no-cache-dir .`; [`docker-compose.yml`](../../docker-compose.yml) runs that image.

### CI tooling

| Tool | Version reference | Where |
| --- | --- | --- |
| `actions/checkout`, `actions/setup-python` | `@v7` (tag) | All workflows |
| `actions/upload-artifact`, `actions/download-artifact` | `@v4` | `ci.yml`, `book-build.yml`, `video-build.yml` |
| `actions/setup-node` | `@v4`; Node `20.x` in `release.yml`, `22.x` in `nightly.yml` and `weekly.yml` | `release.yml`, `nightly.yml`, `weekly.yml` |
| `codecov/codecov-action` | `@v7` | `ci.yml` |
| `softprops/action-gh-release` | `@v2` | `ci.yml`, `release.yml`, `book-build.yml`, `video-build.yml` |
| `github/codeql-action/*` | `@v3` | `codeql.yml`, `scorecard.yml` |
| `ossf/scorecard-action` | `@v2.4.4` | `scorecard.yml` |
| `docker/setup-qemu-action`, `docker/setup-buildx-action`, `docker/login-action` | `@v3` | `release.yml` |
| `docker/build-push-action` | `@v6` | `release.yml` |
| `pypa/gh-action-pypi-publish` | `@release/v1` (branch) | `release.yml` |
| `anchore/sbom-action` | `@v0` | `release.yml` |
| `sigstore/cosign-installer` | `@v3` | `release.yml` |
| `actions/configure-pages`, `actions/upload-pages-artifact`, `actions/deploy-pages` | `@v4`, `@v3`, `@v4` | `deploy-pages.yml` |
| `toshimaru/auto-author-assign` | `@v2.1.1` | `auto-assign.yml` |
| `embeddedos-org/.github/.github/workflows/linked-issue-policy.yml` | Commit `9c70a2440f2cfca5551523fc0a18d7e77bf31ab3` | `linked-issue.yml` |
| `pytest-benchmark`, `build`, `twine` | Unpinned `pip install` | `ci.yml`, `release.yml` |
| `manim==0.18.1`, `edge-tts`, `mutagen` | One exact pin, two unpinned | `video-build.yml` |
| Eisvogel LaTeX template | 2.4.0 (download) | `book-build.yml` |
| `detect-secrets`, `pip-audit`, `safety`, `bandit` | Unpinned `pip install` | `nightly.yml`, `weekly.yml` |

### Vendored and generated components

None are tracked: no third-party source, `node_modules`, build output or generated code is committed (`git ls-files` at 7726eac). Copies of eDB exist downstream, in other repositories (next section).

## Organisation repositories consumed and consuming

| Repository | Direction | Relationship today | Target (v10.2.1) |
| --- | --- | --- | --- |
| `.github` | eDB consumes | Reusable `linked-issue-policy.yml` (pinned SHA) in `linked-issue.yml`; organisation security policy linked from [`SECURITY.md`](../../SECURITY.md) | Workflow guard and approval gate called from `ci.yml`; files reduced to the allowlist (EI18, [eDB#431](https://github.com/embeddedos-org/eDB/issues/431)) |
| embeddedos-stack | Consumes eDB | Lists eDB in `ecosystem.json` (path `backend/eDB`, type backend, release targets binary and docker) | Component lock and profile entry in library mode (EI09); `gateway.units[]` lists `eos-eventd` (EI19) |
| eApps | Consumes eDB | Vendors a copy in `desktop-apps/edb` (Python package, tests and docs; eApps checkout at 2aa67a8) | Pinned reference instead of a copy (EI21) |
| eOffice | Two-way | eDB's UI prototype calls eOffice's API server route `/api/ebot` on port 3001 (`src/hooks/useEBot.ts`; eOffice `README.md`); eOffice carries its own `@eoffice/edb` app in `apps/edb` (eOffice checkout at c5e985a) | Generic eOffice storage moves to eDB (EI21); the UI interface has no contract row (gap) |
| eSec | eDB will consume | None | Identity and authorization delegated to eSec (ADR-207 clause 8, EI09); data policy for retention and deletion (register D10, S2-39); audit with `eos-auditd` (register C12) |
| eos, eIPC | eDB will consume | None | EC10 observations and EC18 time fields through `eos-eventd` (EI19, EI09) |
| eAI, eFlow, eVera | Will consume eDB context | None | EC14 context; `eos-contextd` co-owned with eAI (EI09); task storage with the durable workflow owner (OD-9) |
| EoSim | Will combine with eDB | None | Register I13 ("eDB typed state + EoSim models + eFleet") |

eDB imports no code from any organisation repository at 7726eac.

## Dependency diagram

```mermaid
flowchart TB
  subgraph runtime["Runtime: pyproject.toml, lower bounds only"]
    py["Python 3.11+ and sqlite3"]
    fastapi["fastapi, uvicorn, pydantic, pydantic-settings"]
    authlibs["PyJWT, bcrypt, cryptography"]
    openai["openai, extra ebot, optional"]
  end
  subgraph ui["UI prototype: package-lock.json, exact"]
    react["react 19.2.8, react-dom 19.2.8"]
    vite["vite 6.4.2, vitest 2.1.9, typescript 5.7.3"]
  end
  core["edb.core"] --> py
  edb["eDB 3.0.1 service and CLI"] --> core
  edb --> fastapi
  edb --> authlibs
  edb -. "optional" .-> openai
  edbui["eDB UI prototype"] --> react
  edbui --> vite
  edbui -. "HTTP :3001/api/ebot" .-> eoff["eOffice API server"]
  stack["embeddedos-stack ecosystem.json"] --> edb
  eapps["eApps desktop-apps/edb copy"] -. "vendored" .-> edb
  eoffapp["eOffice apps/edb, separate UI"] -. "same name, different code" .-> edbui
  gh[".github linked-issue-policy.yml at pinned SHA"] --> ci["eDB CI"]
  edb -. "target" .-> esec["eSec identity and data policy"]
  edb -. "target" .-> eventd["eos-eventd: EC10, EC18 from eos and eIPC"]
```

## Licence notes

- eDB is MIT licensed ([`LICENSE`](../../LICENSE), [`NOTICE`](../../NOTICE); `license = {text = "MIT"}` in `pyproject.toml`).
- [`docs/manifest.json`](../manifest.json) declares `"license": "Apache-2.0"` at its top level; it is an organisation build-chain manifest copied into this repository, and its eDB entry does not match the package (see [README.md](README.md#in-repository-design-documents)).
- Upstream licences are as published by each dependency; the repository holds no licence inventory. `release.yml` defines CycloneDX and SPDX SBOM generation, which would list them; no successful `release.yml` run is on record, so no published SBOM is verified.
- The optional `openai` extra connects to a third-party service; its terms apply to deployments that enable it.

## Current state

- Runtime dependencies are declared with lower bounds only; the npm prototype is locked by `package-lock.json`; most CI actions are referenced by tag, one reusable workflow by commit SHA.
- No organisation code is imported. The relationships to embeddedos-stack and eApps are a listing and a copy, not pinned references; the UI prototype depends at runtime on an eOffice service.
- embeddedos-stack `ecosystem.json` (at stack commit bf799e0) gives eDB the build command `pip install -r requirements.txt && pyinstaller edb.spec` and the install command `pip install -r requirements.txt`. Neither `requirements.txt` nor `edb.spec` exists in eDB at 7726eac; the repository builds with `python -m build` (`ci.yml`, job `build`).
- Version strings: 3.0.1 in `pyproject.toml`, `src/edb/__init__.py` and `package.json`; 3.0.0 in `CITATION.cff`; 1.2.0 in the `docs/manifest.json` eDB entry.

## Target state (v10.2.1)

- eDB is composed by embeddedos-stack through a component lock and enters profiles in library mode only (ADR-203 composer role; EI09).
- eApps replaces its copy with a pinned reference (EI21); eOffice storage moves to eDB (EI21).
- Identity comes from eSec (ADR-207 clause 8).
- Build inputs for each released artifact are identified exactly (hashed lock files, EB:B13), so that evidence binds to an exact artifact (ADR-208); one version source (EI27, EC07).
- Workflow files are reduced to the organisation allowlist with the guard and approval gate (EI18).

## Gaps

| Gap | Evidence | Tracked by |
| --- | --- | --- |
| embeddedos-stack's build and install commands for eDB name files that do not exist in eDB | embeddedos-stack `ecosystem.json` eDB entry; no `requirements.txt` or `edb.spec` in eDB at 7726eac | [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) |
| eApps vendors a copy of eDB instead of a pinned reference | eApps `desktop-apps/edb`; architecture.md ownership row for eApps | EI21 |
| Python build inputs are not locked, so a release cannot name the exact dependency set its evidence applies to | `pyproject.toml` (`>=` constraints only); no lock or requirements file | EB:B13 |
| Version strings disagree (3.0.1, 3.0.0, 1.2.0) | `pyproject.toml`, `CITATION.cff`, `docs/manifest.json` | EI27 (single version source) |
| Workflow files outside the organisation allowlist; no workflow guard or approval gate in `ci.yml` | 12 files in `.github/workflows/`, of which `auto-assign.yml`, `book-build.yml`, `deploy-pages.yml`, `linked-issue.yml`, `nightly.yml`, `sync-release-branch.yml`, `video-build.yml` and `weekly.yml` are not allowlisted names | [eDB#431](https://github.com/embeddedos-org/eDB/issues/431), EI18 |
| The UI prototype's runtime dependency on eOffice's `/api/ebot` route has no contract row | `src/hooks/useEBot.ts`; contract-index.csv; EI29 | tracked in [eDB#437](https://github.com/embeddedos-org/eDB/issues/437) (see [DATA-FLOW.md](DATA-FLOW.md#gaps)) |
