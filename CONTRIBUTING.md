# Contributing to DaemonState

DaemonState is MIT-licensed, intentionally small, and strictly guarded against bloat. Small, focused, well-tested pull requests are the fastest to review and merge.

## Engineering Guardrails

Every change to `src/daemonstate/` must preserve these invariants:

1. **Zero LLM calls in core compilation:** Transcript parsing, async poll linking, check verification, constraint resolution, search, and span ranking must stay 100% deterministic, offline, and free of model calls or network requests.
2. **Single runtime dependency:** Keep runtime dependencies in `pyproject.toml` strictly limited to `mcp`. Use the Python 3.12 standard library for everything else.
3. **Hard source-size ratchet:** No file in `src/daemonstate/` may exceed **400 lines**, and total `src/daemonstate/` LOC must stay at or under **7,500 lines** (enforced in CI by [`scripts/check_max_lines.py`](scripts/check_max_lines.py)).
4. **Fail closed on ambiguity:** Never promote a check to `passed` from a piped exit code `0`, an unlinked background handle, a `Promise.all` batch, or an ambiguous runner output.
5. **Read-only MCP boundary:** MCP tools in [`src/daemonstate/mcp_server.py`](src/daemonstate/mcp_server.py) must never edit files, run shell commands, or push Git commits.
6. **Clean Git working tree:** Operational checkpoints belong in hidden Git refs (`refs/daemonstate/checkpoints/*`), pause and recall-dedupe state belong in `.git/` (`.git/daemonstate-paused`, `.git/daemonstate-recall.json`), and machine-local configs (`/.mcp.json`, `/.agents/hooks.json`, `/.claude/settings.json`, `/.cursor/hooks.json`, `/.cursor/mcp.json`) must never be committed.

## Local Development Setup

Requires **Python 3.12+** and **Git**:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Run the full verification suite before opening a PR:

```bash
.venv/bin/ruff check src tests scripts
.venv/bin/python scripts/check_max_lines.py
.venv/bin/python -m pytest -q
.venv/bin/python scripts/bench_handoff.py
```

If you touch `frontend/` (which powers `www.daemonstate.com` independently of the Python engine), also verify:

```bash
cd frontend && npm ci && npm test && npm run build
```

## Common Contribution Paths

### Adding a new harness transcript parser

1. Create `src/daemonstate/parsers/<harness>.py` returning `SessionTranscript` with normalized `SessionEvent` records (guard all filesystem probes against `OSError` / `PermissionError` for sandboxed environments).
2. Register the provider in `ALL_PROVIDERS` and `discover_sessions()` inside [`src/daemonstate/parsers/__init__.py`](src/daemonstate/parsers/__init__.py).
3. Add fixture-based unit tests in `tests/` covering normal turns, async tool calls, and missing/unreadable directories.

### Adding a new test runner or check identity

1. Add conservative command parsing and monotonic `covers_check()` rules in [`src/daemonstate/check_identity.py`](src/daemonstate/check_identity.py).
2. Add line-anchored pass/fail summary parsing in [`src/daemonstate/check_outcomes.py`](src/daemonstate/check_outcomes.py) — never trust raw piped `exit_code == 0`.
3. Add regression tests covering both passing supersession and non-superseding narrower runs.

### Updating plugin bundles

Plugin bundles live under [`plugins/claude/`](plugins/claude/), [`plugins/antigravity/`](plugins/antigravity/), and [`plugins/cursor/`](plugins/cursor/), along with root marketplace manifests (`.claude-plugin/marketplace.json`, `.cursor-plugin/marketplace.json`). Every bundle is validated by [`tests/test_plugins_and_ux.py`](tests/test_plugins_and_ux.py) — keep plugin manifests, MCP configs, hooks, and skills in sync across harnesses.

## Pull Request Checklist

- [ ] `ruff check src tests scripts` passes with zero warnings
- [ ] `python scripts/check_max_lines.py` passes (`<= 400` lines/file, `<= 7,500` total LOC)
- [ ] `pytest -q` passes and includes targeted regression tests for your change
- [ ] `python scripts/bench_handoff.py` passes `5/5` without latency regression
- [ ] No machine-local paths or personal transcripts committed
