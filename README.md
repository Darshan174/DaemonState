<p align="center">
  <img src="frontend/public/favicon.svg" width="72" height="72" alt="DaemonState logo">
</p>

<h1 align="center">DaemonState</h1>

<p align="center">
  <strong>Stop losing test outcomes, early constraints, and working state when handing off long coding sessions between Claude Code, Codex, and OpenCode.</strong>
</p>

<p align="center">
  <a href="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/Darshan174/DaemonState/blob/main/LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
</p>

<p align="center">
  <a href="#3-command-quickstart">Quickstart</a> ·
  <a href="#architecture-naive-transcript-dump-vs-daemonstate">Architecture</a> ·
  <a href="#benchmarks--evaluation-receipts">Benchmarks</a> ·
  <a href="#connect-via-mcp-claude-code--codex--cursor">MCP</a> ·
  <a href="docs/benchmarks/README.md">Eval Reports</a>
</p>

<!-- TODO: Replace with 45-second split-screen demo GIF/MP4 (Claude Code -> DaemonState -> Codex/Cursor handoff) -->
> **[45-second split-screen demo placeholder — Claude Code → Codex handoff showing delayed `pytest` poll linking, piped exit-0 rejection, and Event #1 constraint survival via MCP]**

---

## The Bug It Solves

When you switch coding agents mid-task (or resume after context compaction), pasting the last 8K tokens of a transcript silently breaks the receiving agent in four reproducible ways:

1. **Orphaned async test results:** Harnesses run long checks in the background (`exec` → `cell_id`, `exec_command` → `session_id`, `Bash` → `bash_id`). The actual pass/fail arrives dozens of events later in a `wait` / `write_stdin` / `BashOutput` poll with `command: null`. Naive tail dumps either drop the origin command or report `pytest` as "still running" after it already failed (`5/6` real sessions in our held-out corpus hit this).
2. **Exit-code lies from shell pipelines:** `pytest tests/ -q 2>&1 | tail -50` exits `0` because `tail` succeeded—even when tests failed.
3. **Stale failures outliving passing reruns:** An earlier `pytest tests/test_graph.py -k dedupe` failure stays visible after a later unfiltered `pytest tests/` pass already cleared it, causing the next agent to re-debug fixed code.
4. **Constraint starvation:** Early user guardrails (`"never push"`, `"keep it zero-cost"`) get evicted by tool output in 2,000–5,000+ event sessions.

**DaemonState** is a local, **zero-LLM, deterministic** context compiler and MCP server that reconstructs verified session state in **~36–195 ms** (and ~407 ms on 5,200+ event marathons) with byte-exact SHA-256 source locators—without re-executing untrusted commands from session history.

---

## Architecture: Naive Transcript Dump vs. DaemonState

```mermaid
flowchart LR
    subgraph Raw["Naive Last-8K Transcript Dump"]
        R1["Event #12: exec('pytest .')"] --> R2["Event #13: 'Script running (cell_id=7)'"]
        R2 -. "evicted or unlinked" .-> R3["Event #89: wait(cell_id=7)<br/>command=null | 1 failed, 573 passed"]
        R3 --> R4["Receiving Agent:<br/>sees stale 'running' or loses command,<br/>drops Event #1 constraints"]
    end

    subgraph DS["DaemonState Deterministic Pipeline (0 LLM calls)"]
        direction LR
        E["Capture-Bounded<br/>Session Events"] --> AL["AsyncResultLinker<br/>(cell_id / session_id / bash_id<br/>+ fail-closed ambiguity guard)"]
        AL --> CO["CheckIdentity + CheckOutcomes<br/>(strips tail/tee, rejects piped exit=0,<br/>monotonic scope supersession)"]
        AL --> TL["SessionTimeline<br/>(scans 100% of capture;<br/>pins all user requests & constraints)"]
        CO --> RRF["Query-Free 4-Way RRF<br/>(35% pinned intent + 30% recency<br/>+ literal supersession + injection/secret gate)"]
        TL --> RRF
        RRF --> OUT["Verified Handoff Pack<br/>(Latest Check Table + Timeline +<br/>SHA-256 Excerpts via MCP / CLI / API)"]
    end
```

### Core Modules to Inspect First

Start here to audit the deterministic state engine (~1,680 LOC total, zero LLM dependencies):

| Module | Responsibility |
|---|---|
| [`app/services/session_async_results.py`](app/services/session_async_results.py) | `AsyncResultLinker`: binds delayed `wait` / `write_stdin` / `BashOutput` poll results (including cell→session handoffs & static single-literal wrapped polls) back to origin commands; fails closed on `Promise.all` or handle collisions. |
| [`app/services/check_identity.py`](app/services/check_identity.py) | `parse_check_command` & `covers_check`: shell-aware normalization (strips `tail`/`head`/`tee`/`2>&1`, refuses compound promotion) and conservative monotonic pytest-scope supersession. |
| [`app/services/check_outcomes.py`](app/services/check_outcomes.py) | `verification_outcome`: refuses to trust exit code `0` on piped commands; parses line-anchored summaries for `pytest`, `ruff`, `vitest`, `jest`, `swift`, `tsc`, `cargo`, `go`, `npm`. |
| [`app/services/session_timeline.py`](app/services/session_timeline.py) | `SessionTimeline`: scans the entire capture beyond the 5,000-event excerpt window so early user requests and constraints are never evicted. |
| [`app/services/session_retrieval.py`](app/services/session_retrieval.py) | `load_session_retrieval_context` & `select_retrieval_context`: capture-bounded streaming, structured-secret & prompt-injection gating, literal supersession, and 4-way RRF selection within a strict token ceiling. |
| [`app/mcp/server.py`](app/mcp/server.py) | Stdio MCP server exposing `get_session_context`, `resume_task`, `prepare_task`, `query_context`, and append-only run observation tools. |

---

## Benchmarks & Evaluation Receipts

### 1. Reproducible Failure-Mode & Latency Benchmark (`scripts/bench_handoff.py`)

Measured locally on in-memory SQLite (`0` LLM calls, zero external DB, 4K DaemonState budget vs. naive last-8K transcript tail):

| Failure Mode (Events) | Naive Last-8K Tail (Checks / Constraint / Safety) | DaemonState 4K (Checks / Constraint / Safety) | Latency (ms) | Tokens |
| --- | --- | --- | ---: | ---: |
| Delayed Codex exec -> wait(cell_id) failure (600) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 53.3 ms | 3,939 |
| Cell -> PTY session handoff + stale re-poll (409) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 35.8 ms | 3,966 |
| Piped `pytest \| tail -50` exit_code=0 mask (452) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 43.1 ms | 3,956 |
| Monotonic pytest scope supersession + ruff fail (384) | 2/2 + stale fail · FAIL · PASS | **2/2 · PASS · PASS** | 36.0 ms | 3,958 |
| 5,203-event marathon + injection & secret gate (5,203) | 1/1 · FAIL · FAIL | **1/1 · PASS · PASS** | 407.1 ms | 3,938 |

Reproduce in under 1 second:

```bash
.venv/bin/python scripts/bench_handoff.py
```

### 2. Blinded Cross-Agent Comprehension (Real Held-Out Captures)

Fresh receiving agents (no tools, no transcript access) scored by anonymous graders against frozen gold rubrics (`0` LLM calls used to build context; full reports in [`docs/benchmarks/`](docs/benchmarks/README.md)):

| Evaluation Suite | Arm | Score | Recorded Facts Fully Answered | Wrong / Stale Claims | Report |
|---|---|---:|---:|---:|---|
| **Held-out v2** (3 unseen sessions, 24 Qs) | Raw transcript (last 8K) | 17 / 48 | 3 / 21 (14%) | 0 | [report](docs/benchmarks/heldout-comprehension-2026-10-17.md) |
| **Held-out v2** (same 3 sessions) | **DaemonState 8K (v6 / v7)** | **33–34 / 48** | **9–10 / 21 (43–48%)** | 0–1 | [report](docs/benchmarks/heldout-comprehension-2026-10-17.md) |
| **Brutal Held-out** (4 unseen sessions, up to 3,458 events, 40 Qs) | Raw transcript (last 8K) | 17 / 80 | 1 / 36 (3%) | 0 | [report](docs/benchmarks/brutal-heldout-2026-10-18.md) |
| **Brutal Held-out** (same 4 sessions) | **DaemonState 8K (v9)** | **47 / 80** | **13 / 36 (36%)** | 1* | [report](docs/benchmarks/brutal-heldout-2026-10-18.md) |
| **Continue Handoff** (3 unseen sessions, 24 Qs) | Continue brief only | 16 / 48 | 5 / 24 (21%) | 3 | [report](docs/benchmarks/continue-handoff-2026-11-25.md) |
| **Continue Handoff** (same 3 sessions) | **Continue brief + excerpts (16K)** | **36 / 48** | **15 / 24 (63%)** | **0** | [report](docs/benchmarks/continue-handoff-2026-11-25.md) |

*\*That single wrong answer in Brutal Held-out Round 2 was `pytest .` showing as `running` because Codex returned the result in a delayed `wait(cell_id)` event—the exact failure mode that motivated `AsyncResultLinker` (`5/6` frozen captures contained async poll results).*

### 3. Why We Deleted the Local LLM Extractor

Before switching to deterministic retrieval, we evaluated local LLM semantic extraction (`ollama/qwen2.5:7b`, 120s/chunk) on 3 archived sessions ([negative result report](docs/benchmarks/llm-extractor-negative-result-2026-10-16.md)):

| Approach | Runtime (3 Sessions) | Timeouts | Novel Facts Added | Receiving-Agent Gain |
|---|---:|---:|---:|---:|
| Local LLM extraction (`qwen2.5:7b`) | **27.17 min** (333–654s each) | 9 / 18 calls | **0** | 0 (3/22 → 3/22) |
| **Deterministic retrieval + check linking** | **80–195 ms** per session | **0** | **Exact SHA-256 spans** | **~2× vs raw 8K tail** |

---

## 3-Command Quickstart

Requires **Python 3.12+ only** (no Node.js, Docker, Swift, or LLM API keys needed for CLI, MCP, or benchmarks):

```bash
git clone https://github.com/Darshan174/DaemonState.git daemonstate && cd daemonstate
python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]"
.venv/bin/daemonstate prepare "audit async check linking" --repo . --file-output-only --budget 2000
```

Verify the 248 core async-linking, check-identity, check-outcomes, timeline, retrieval, and MCP tests in ~10 seconds:

```bash
.venv/bin/pytest \
  tests/test_session_async_results.py \
  tests/test_check_identity.py \
  tests/test_check_outcomes.py \
  tests/test_session_timeline.py \
  tests/test_session_check_state.py \
  tests/test_session_retrieval_selection.py \
  tests/test_session_context_background.py \
  tests/test_mcp.py -q
```

---

## Connect via MCP (Claude Code / Codex / Cursor)

Initialize the local SQLite database and register a workspace for your repo in one command:

```bash
.venv/bin/daemonstate init --repo .
```

Then add the stdio MCP server to your coding agent config (see [`examples/mcp/`](examples/mcp/)):

```json
{
  "mcpServers": {
    "daemonstate": {
      "command": "/absolute/path/to/daemonstate/.venv/bin/daemonstate",
      "args": ["mcp"]
    }
  }
}
```

Key MCP tools: `get_session_context`, `resume_task`, `prepare_task`, `query_context`, `record_agent_run_start`, `record_agent_event`, `record_decision`, `record_blocker`, `record_patch_summary`, `record_agent_run_finish`. **Security boundary:** no MCP tool edits files, runs shell commands, or pushes commits.

---

<details>
<summary>Optional: Full Dashboard &amp; Docker Self-Hosting</summary>

- **Bare-metal dashboard + API** (requires Node.js 20.19+ on 20.x, 22.13+ on 22.x, or 24+):
  ```bash
  bash scripts/doctor.sh --bare-metal
  bash scripts/setup.sh
  bash scripts/start.sh
  ```
  Opens directly at `http://localhost:8000/app`.
- **Docker + PostgreSQL/pgvector** (loopback-only personal profile; not a production hardening guide — see [Self-hosting](docs/self-hosting.md)):
  ```bash
  bash scripts/self-host.sh
  ```
- **Demo data:** `curl -X POST http://localhost:8000/api/seed-demo -H 'content-type: application/json' -d '{}'` ([Demo walkthrough](docs/demo.md)).

</details>

## Contributing & License

Contributions, bug reports, and new failure-mode benchmarks are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

Licensed under the [MIT License](LICENSE).
