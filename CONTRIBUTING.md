# Contributing to DaemonState v2

DaemonState v2 is MIT-licensed, intentionally tiny, and strictly guarded against bloat.

## Engineering Guardrails

1. **Zero LLM calls in core compilation:** State reconstruction, async poll linking, check verification, and span ranking must stay 100% deterministic and offline.
2. **Hard size ratchet:** No source file in `src/daemonstate/` may exceed **400 lines**, and total source LOC must stay under **4,000 lines** (enforced in CI by `scripts/check_max_lines.py`).
3. **Fail closed on ambiguity:** Never promote a check to `passed` from a piped exit code `0`, an unlinked background handle, or a `Promise.all` batch.
4. **Read-only MCP boundary:** MCP tools must never edit files, run shell commands, or push Git commits.

## Local Verification

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check src tests scripts
.venv/bin/python scripts/check_max_lines.py
.venv/bin/pytest -q
.venv/bin/python scripts/bench_handoff.py
```
