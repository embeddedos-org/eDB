# eDB — Embedded Multi-Model Database

[![CI](https://github.com/embeddedos-org/eDB/actions/workflows/ci.yml/badge.svg)](https://github.com/embeddedos-org/eDB/actions/workflows/ci.yml)
[![CodeQL](https://github.com/embeddedos-org/eDB/actions/workflows/codeql.yml/badge.svg)](https://github.com/embeddedos-org/eDB/actions/workflows/codeql.yml)
[![Scorecard](https://github.com/embeddedos-org/eDB/actions/workflows/scorecard.yml/badge.svg)](https://github.com/embeddedos-org/eDB/actions/workflows/scorecard.yml)
[![Release](https://github.com/embeddedos-org/eDB/actions/workflows/release.yml/badge.svg)](https://github.com/embeddedos-org/eDB/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

eDB is an embedded multi-model database. A Python engine (built on SQLite)
exposes relational (SQL), document, key-value, graph, and full-text-search
interfaces behind one handle. You can use it as a Python library, from the
`edb` CLI, or through a FastAPI HTTP API. The repo also contains a
React/TypeScript database-manager UI prototype. It is part of the
[EmbeddedOS (EoS)](https://github.com/embeddedos-org) ecosystem.

## Status

**Alpha** (`Development Status :: 3 - Alpha` in `pyproject.toml`; package
version 3.0.1).

- The Python engine, CLI, and HTTP API are the working parts of this repo and
  carry the test suite under `tests/`.
- The React web UI is a front-end prototype. It runs on built-in demo data in
  the browser and is not yet connected to the eDB HTTP API (see [Web UI](#web-ui)).
- eDB has not been qualified as a durable store for EoS gateways. Crash
  consistency and outbox semantics are still to be established.

## Where it fits in EoS

eDB belongs to the EoS services tier: a Python/SQLite data service meant for
gateway and server hosts, not MCU images. Its intended role is the gateway state
store (events, task state, configuration, audit references, backup and export).

## Features

Observed in the source tree (`src/edb/`):

- **Multi-model core** — relational, document, key-value, graph, and full-text
  search engines (`core/relational.py`, `core/document.py`, `core/keyvalue.py`,
  `core/graph.py`, `core/fts.py`). The engine is backed by SQLite
  (WAL journaling for file databases; FTS5 for full-text search).
- **Transactions** — a `db.transaction()` context manager using SQLite
  savepoints, with `commit`/`rollback` (`core/engine.py`, `core/database.py`).
- **HTTP API** — a FastAPI/uvicorn server (`api/app.py`) launched via
  `edb serve`.
- **Auth & security** — JWT handling, RBAC, users, and a token blacklist
  (`auth/`), plus encryption, audit logging, and input validation
  (`security/`).
- **eBot query assistant** — natural-language-to-query translation
  (`ebot/`). The default provider is rule-based; an LLM backend is optional and
  requires the `ebot` extra (`openai`).
- **HTTP API routes** — `/auth`, `/sql`, `/docs`, `/kv`, `/graph`, `/admin`,
  and `/ebot` (when eBot is enabled) in `api/routes/`.
- **Web UI (prototype)** — a React 19 / TypeScript front-end (`src/`,
  `index.html`) with a table browser, a demo SQL editor, and an eBot sidebar,
  built with Vite and smoke-tested with Vitest.

## What's inside

| Path | Contents |
|------|----------|
| `src/edb/` | Python engine: `core/`, `query/`, `api/`, `auth/`, `security/`, `ebot/`, `cli.py` |
| `src/` (`.tsx`) | React/TypeScript UI: `components/`, `hooks/`, `App.tsx` |
| `src/__tests__/` | Vitest smoke tests for the UI |
| `browser/` | Standalone single-file `edb.html` browser view |
| `examples/` | `quickstart.py` demonstrating the relational, document, and key-value models |
| `docs/` | Getting started, architecture, API reference, wiki pages, product page (`docs/site/`) |
| `tests/` | Python tests: `unit/`, `functional/`, `integration/`, `performance/`, `simulation/` |
| `tests_backup/` | Older standalone test files (not in `testpaths`) |
| `Dockerfile`, `docker-compose.yml` | Container image that runs `edb serve` on port 8000 |

## Install & run (Python engine)

Requires Python 3.11+. `:memory:` databases need SQLite 3.36 or newer, and `requires-python = ">=3.11"` does not imply it; with an older SQLite, opening `:memory:` raises `RuntimeError` naming the requirement and the version found. Which SQLite applies depends on the Python distribution — some build against the host library, while python.org and conda installers bundle their own — so check the one your interpreter actually uses:

```bash
python -c "import sqlite3; print(sqlite3.sqlite_version)"
```

```bash
pip install -e ".[dev]"      # add ",ebot" for the optional LLM backend

edb init                     # initialize a database file (default edb_data.db)
edb serve                    # start the FastAPI server (default 127.0.0.1:8000)
edb shell                    # interactive SQL shell
```

Other CLI commands: `backup`, `restore`, `check`, `admin create`, `version`
(run `edb --help`). `edb check --db PATH` reports views and triggers that reach eDB's
internal tables. It opens the file read-only, and exits 0 if there are none, 1 if
there are any (or one cannot be checked), and 2 if the file is missing or cannot
be opened.

### Library use

```python
from edb.core.database import Database
from edb.core.models import ColumnDefinition, ColumnType, TableSchema

db = Database(":memory:")                       # or a file path
db.sql.create_table(TableSchema(
    name="employees",
    columns=[
        ColumnDefinition(name="id", col_type=ColumnType.INTEGER, primary_key=True),
        ColumnDefinition(name="name", col_type=ColumnType.TEXT, nullable=False),
    ],
))
db.sql.insert("employees", {"id": 1, "name": "Alice"})
db.docs.insert("projects", {"name": "eDB", "status": "active"})
db.kv.set("config:version", "3.0.1")
print(db.sql.select("employees", where={"name": "Alice"}).rows)
```

See `examples/quickstart.py` for relational, document, key-value, and
cross-model transaction usage. The engine itself uses only the standard
library's `sqlite3`, so the example runs from a checkout without installing
the API dependencies:

```bash
PYTHONPATH=src python3 examples/quickstart.py
```

`Database` also exposes `db.graph` and `db.fts` for the graph and full-text
search models.

### Configuration

The server reads `EDB_*` environment variables (or a `.env` file); see
`.env.example` for the full list. Set `EDB_JWT_SECRET` and
`EDB_ENCRYPTION_KEY` for any persistent deployment. If they are unset, a
random secret is generated for each run, so tokens and encrypted data from an
earlier run stop working after a restart. eBot uses the rule-based provider by
default; to use the LLM backend, install the `ebot` extra and set
`EDB_EBOT_PROVIDER=openai` together with `EDB_EBOT_OPENAI_API_KEY`. Without the
key or the `openai` package, the server refuses to start.

### Docker

`docker-compose.yml` has no default for `EDB_JWT_SECRET` or
`EDB_ENCRYPTION_KEY`, and Compose refuses to start until both are set. Generate
them once and keep them, for example in a `.env` file next to
`docker-compose.yml`:

```bash
python3 -c "import secrets; print('EDB_JWT_SECRET=' + secrets.token_urlsafe(48)); print('EDB_ENCRYPTION_KEY=' + secrets.token_urlsafe(48))" >> .env
docker compose up --build    # serves the API on port 8000, data in the edb_data volume
```

## Web UI

Requires Node.js.

The UI is a prototype and does not call the eDB HTTP API yet:

- Tables and rows live in browser state, seeded with demo data
  (`src/hooks/useDatabase.ts`).
- The query editor only runs simple `SELECT * FROM <table>` lookups against
  that demo data.
- The eBot sidebar expects a chat service at `http://localhost:3001/api/ebot`
  (`src/hooks/useEBot.ts`), which this repo does not provide. It shows an
  offline notice when that service is not running.

```bash
npm install
npm run dev        # Vite dev server on port 5178
npm run build      # tsc && vite build
npm run preview
```

## Test

```bash
pytest                    # Python tests (testpaths = tests); needs the dev extra
python run_all_tests.py   # unit, functional, performance, simulation (skips integration)
npm test                  # UI smoke tests (vitest run)
```

Lint and type checks used by contributors (see `CONTRIBUTING.md`):

```bash
ruff check src/ tests/
mypy src/edb/
```

## Documentation

- [Getting started](docs/getting-started.md)
- [Architecture](docs/architecture.md)
- [API reference](docs/api-reference.md)
- [Wiki pages](docs/wiki/Home.md)
- [Changelog](CHANGELOG.md)
- [Security policy](SECURITY.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md).

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2024-2026 EmbeddedOS (EoS)
Research Foundation.

Part of [embeddedos-org](https://github.com/embeddedos-org).
