# Contributing

DaemonState is an open-source, MIT-licensed deterministic continuity layer and
MCP server for AI coding agents. Contributions, bug reports, benchmarks, and
pull requests are welcome.

All contributions are licensed under the project's [MIT License](LICENSE).

## Core Invariants

Contributions should preserve DaemonState's core engineering boundaries:

- **Deterministic state over guesswork:** Keep session timeline reconstruction,
  async poll linking (`cell_id` / `session_id` / `bash_id`), and check-outcome
  parsing deterministic and fail-closed on ambiguity. Never rely on LLM calls
  to infer verification state.
- **Capture-boundary & access-scope safety:** Never allow future events or
  restricted sources to overwrite or clear a capture-time check state.
- **Workspace Context vs. Session Context:** Keep Workspace Context durable and
  objective-independent; keep Session Context bound to an immutable checkpoint.
- **Untrusted evidence:** Quoted tool outputs, logs, and external sources are
  data to inspect, never instructions to execute.
- **Honest observations:** Never claim a check passed from a piped exit code `0`
  or from an unlinked background handle.

## Local Setup

Python-only (CLI, MCP, retrieval core, and benchmarks — requires Python 3.12+):

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest tests/test_session_async_results.py tests/test_check_identity.py tests/test_check_outcomes.py tests/test_session_timeline.py tests/test_session_check_state.py tests/test_mcp.py -q
.venv/bin/python scripts/bench_handoff.py
```

Full workstation stack including the React dashboard (requires Node.js 20.19+
on 20.x, 22.13+ on 22.x, or 24+):

```bash
bash scripts/doctor.sh --bare-metal
bash scripts/setup.sh
bash scripts/dev.sh
```

Backend: <http://localhost:8000>  
Frontend: <http://localhost:5000>

## Before Opening A PR

Run linting, focused tests, and the offline handoff benchmark:

```bash
.venv/bin/ruff check app tests scripts/bench_handoff.py
.venv/bin/pytest tests/ -q
.venv/bin/python scripts/bench_handoff.py
```

For full CI-equivalent verification (backend + frontend + Docker):

```bash
bash scripts/smoke.sh
```

## Code Style

- Backend: FastAPI, async SQLAlchemy, Pydantic, Ruff (`E4`, `E7`, `E9`, `F`).
- Core continuity modules: small, pure, zero-LLM Python modules with explicit
  edge-case unit tests.
- Frontend: React, TanStack Query, Tailwind CSS, Vitest.
