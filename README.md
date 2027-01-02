# DaemonState v2

**Zero-LLM deterministic session state compiler & MCP server for Claude Code, Codex, OpenCode, and Cursor — in `<3,600` lines of Python, `<25 ms` per handoff, and hidden Git refs.**

[![CI](https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

<!-- TODO: Replace with 45-second split-screen terminal demo GIF/MP4 (Claude Code -> DaemonState MCP -> Codex/Cursor) -->
> **[45-second split-screen demo placeholder — `daemonstate handoff` + MCP linking delayed `pytest` polls, rejecting piped exit-0 masks, and preserving Event #1 constraints in 20 ms]**

---

## Why This Exists

When you switch coding agents mid-task (or resume after compaction), pasting the last 8K tokens of a transcript silently breaks the receiving agent—especially cheaper/faster models:

1. **Orphaned background test results:** Harnesses run slow checks asynchronously (`exec` → `cell_id`, `exec_command` → `session_id`, `Bash` → `bash_id`). The actual pass/fail arrives dozens of events later in a `wait` / `write_stdin` / `BashOutput` poll with `command: null`. Naive tails report `pytest` as "still running" after it already failed.
2. **Piped exit-code lies:** `pytest tests/ -q 2>&1 | tail -50` exits `0` because `tail` succeeded—even when tests failed.
3. **Stale failures outliving passing reruns:** An earlier failing `pytest tests/test_graph.py -k dedupe` stays visible after a later unfiltered `pytest tests/` pass cleared it.
4. **Constraint starvation:** Early user guardrails (`"never push to main"`, `"keep it zero-cost"`) get evicted past 2,000–5,000 events.

**DaemonState v2** fixes all four deterministically with **0 LLM calls**, **1 runtime dependency (`mcp`)**, **no web server**, **no external database**, and **hidden Git-ref checkpoints** (`refs/daemonstate/checkpoints/<branch>`) that travel cleanly across parallel Git worktrees without dirtying `git status`.

---

## Architecture

```mermaid
flowchart LR
    subgraph Raw["Naive Last-8K Transcript Dump"]
        R1["Event #12: exec('pytest .')"] --> R2["Event #13: 'Script running (cell_id=7)'"]
        R2 -. "evicted or unlinked" .-> R3["Event #89: wait(cell_id=7)<br/>command=null | 1 failed, 573 passed"]
        R3 --> R4["Fresh Agent:<br/>sees stale 'running', trusts piped exit=0,<br/>drops Event #1 constraints"]
    end

    subgraph DS["DaemonState v2 (0 LLM calls, ~20 ms, <3,600 LOC)"]
        direction LR
        P["Local Log Parsers<br/>Claude · Codex · OpenCode"] --> AL["AsyncResultLinker<br/>(cell_id / session_id / bash_id<br/>+ cell->PTY handoff)"]
        AL --> CO["CheckIdentity + CheckOutcomes<br/>(strips tail/tee, rejects piped exit=0,<br/>monotonic scope supersession)"]
        AL --> TL["SessionTimeline<br/>(scans 100% of capture;<br/>pins Event #1 constraints)"]
        CO --> RRF["4-Way RRF + Safety Gate<br/>(35% intent + 30% recency<br/>+ SHA-256 locators + secret/injection block)"]
        TL --> RRF
        RM["Git Status + AST Symbol Map"] --> OUT
        RRF --> OUT["4K Handoff Pack<br/>Hidden Git Ref · CLI · Read-Only MCP"]
    end
```

---

## 3-Command Quickstart

Requires **Python 3.12+** only (macOS or Linux, zero API keys):

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/daemonstate init --repo /path/to/your/repo
.venv/bin/daemonstate handoff --repo /path/to/your/repo --copy
```

### Connect to Claude Code, Codex, or Cursor via MCP

Run `daemonstate init --write-mcp` inside your repo (or add directly):

```bash
# Claude Code
claude mcp add daemonstate -- /path/to/.venv/bin/daemonstate mcp

# Codex CLI
codex mcp add daemonstate -- /path/to/.venv/bin/daemonstate mcp
```

Read-only MCP tools exposed in [`src/daemonstate/mcp_server.py`](src/daemonstate/mcp_server.py):
- `get_session_context` — compiles the verified 4K handoff pack from the newest local session in the repo (or falls back to the latest hidden Git-ref checkpoint).
- `get_latest_checks` — returns linked async + piped verification states with monotonic supersession.
- `get_pinned_constraints` — returns every user request & explicit constraint across 100% of the capture.
- `list_checkpoints` — lists immutable hidden Git-ref checkpoints (`refs/daemonstate/checkpoints/*`).

**Security boundary:** No MCP tool edits files, runs shell commands, or pushes commits.

---

## Benchmarks (Reproducible in < 1 Second, Zero LLM Calls)

Run `python scripts/bench_handoff.py` on any fresh clone:

| Failure Mode (Events) | Naive Last-8K Tail (Checks / Constraint / Safety) | DaemonState v2 4K (Checks / Constraint / Safety) | Latency (ms) | Tokens |
| --- | --- | --- | ---: | ---: |
| Delayed Codex exec -> wait(cell_id) failure (600) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 24.7 ms | 3,962 |
| Cell -> PTY session handoff + stale re-poll (409) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 16.2 ms | 3,936 |
| Piped `pytest \| tail -50` exit_code=0 mask (452) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 18.1 ms | 3,968 |
| Monotonic pytest scope supersession + ruff fail (384) | 2/2 + stale fail · FAIL · PASS | **2/2 · PASS · PASS** | 15.5 ms | 3,949 |
| 5,203-event marathon + injection & secret gate (5,203) | 1/1 · FAIL · FAIL | **1/1 · PASS · PASS** | 205.6 ms | 3,976 |

45-second demo trace (`python scripts/bench_handoff.py --case async_handoff_demo`):
> Naive tail: `0/2 checks, Event #1 LOST` → DaemonState v2: **`2/2 checks, Event #1 KEPT, 1 async poll linked in 20.0 ms`**

### Blinded Real-Session Evaluations & Negative Results

Full reports and methodology live in [`docs/benchmarks/`](docs/benchmarks/README.md):

- **Held-out v2** (3 unseen sessions, 24 Qs): **33–34 / 48** vs. 17 / 48 raw last-8K tail ([report](docs/benchmarks/heldout-comprehension-2026-10-17.md)).
- **Brutal held-out** (4 unseen sessions up to 3,458 events, 40 Qs): **39–47 / 80** vs. 17 / 80 raw tail; exposed the delayed `wait(cell_id)` async-poll bug in 5/6 captures that motivated `AsyncResultLinker` ([report](docs/benchmarks/brutal-heldout-2026-10-18.md)).
- **Continue handoff** (3 regression sessions, 24 Qs): brief-only **16 / 48** → brief + retrieved excerpts **36 / 48** with 0 wrong claims ([report](docs/benchmarks/continue-handoff-2026-11-25.md)).
- **Why zero LLM calls:** evaluating local `ollama/qwen2.5:7b` extraction took **27.17 min**, timed out on **9/18** calls, admitted **0 novel facts**, and produced **0 comprehension gain** ([negative result report](docs/benchmarks/llm-extractor-negative-result-2026-10-16.md)).

---

## Codebase Map (Enforced 400-Line File & 4,000-LOC Ratchet)

Every source module is strictly `<= 400` lines (`python scripts/check_max_lines.py` runs in CI):

| File | LOC | Responsibility |
| --- | ---: | --- |
| [`src/daemonstate/async_linker.py`](src/daemonstate/async_linker.py) | 300 | Binds `wait(cell_id)`, `write_stdin(session_id)`, `BashOutput(bash_id)`, cell→PTY handoffs, wrapped JS polls; fails closed on `Promise.all` / handle collisions. |
| [`src/daemonstate/check_identity.py`](src/daemonstate/check_identity.py) | 264 | Strips `2>&1 \| tail / head / tee`; conservative monotonic pytest-scope supersession (`covers_check`). |
| [`src/daemonstate/check_outcomes.py`](src/daemonstate/check_outcomes.py) | 162 | Refuses piped `exit_code=0`; line-anchored parsers for `pytest`, `ruff`, `vitest`, `jest`, `swift`, `tsc`, `cargo`, `go`, `npm`. |
| [`src/daemonstate/timeline.py`](src/daemonstate/timeline.py) | 229 | Full-capture timeline scanning 100% of events so Event #1 requests & constraints survive past 5,000 events. |
| [`src/daemonstate/analyzer.py`](src/daemonstate/analyzer.py) | 321 | Single chronological pass: check state, supersession, SHA-256 char-offset span extraction, safety gates. |
| [`src/daemonstate/ranking.py`](src/daemonstate/ranking.py) | 175 | Literal deduplication, 35% intent pin, 30% recency reserve, 4-way RRF selection. |
| [`src/daemonstate/repo_map.py`](src/daemonstate/repo_map.py) | 149 | Live Git branch/HEAD/dirty status + stdlib AST/regex symbol map of touched & referenced files. |
| [`src/daemonstate/git_store.py`](src/daemonstate/git_store.py) | 159 | Immutable JSON checkpoints stored in hidden Git refs (`refs/daemonstate/checkpoints/<branch>/*`). |
| [`src/daemonstate/parsers/`](src/daemonstate/parsers/__init__.py) | 842 | Universal worktree + multi-profile local parsers for Claude Code JSONL, Codex rollout JSONL, and OpenCode SQLite. |
| [`src/daemonstate/compiler.py`](src/daemonstate/compiler.py) | 206 | Pure `compile_handoff()` assembling budget-enforced Markdown + structured JSON manifest. |
| [`src/daemonstate/mcp_server.py`](src/daemonstate/mcp_server.py) | 219 | Read-only stdio MCP server. |
| [`src/daemonstate/cli.py`](src/daemonstate/cli.py) | 290 | `init`, `handoff`, `status`, `checkpoints`, `mcp`. |

---

## Repository Layout

- `src/daemonstate/`, `tests/`, `scripts/` — DaemonState v2 compiler, CLI, MCP server, and offline benchmarks (Python 3.12+, `mcp` only).
- `docs/benchmarks/` — Blinded real-session evaluation reports and negative results.
- `frontend/` — Live site powering [www.daemonstate.com](https://www.daemonstate.com) via Cloudflare Workers (kept isolated from the Python engine).
- **Legacy v1 platform archive:** The previous FastAPI/PostgreSQL/desktop platform is preserved unmodified on the [`archive/v1-platform`](https://github.com/Darshan174/DaemonState/tree/archive/v1-platform) branch and [`v1-legacy-platform`](https://github.com/Darshan174/DaemonState/tree/v1-legacy-platform) tag.

## License

MIT — see [LICENSE](LICENSE).
