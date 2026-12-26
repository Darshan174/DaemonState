<p align="center">
  <img src="frontend/public/favicon.svg" width="56" height="56" alt="DaemonState">
</p>

<h1 align="center">DaemonState</h1>

<p align="center">
  Deterministic, zero-LLM session state compiler and MCP server for coding-agent handoffs.
</p>

<p align="center">
  <a href="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
</p>

DaemonState reconstructs verified coding-session state from local **Codex**, **Claude Code**, and **OpenCode** transcripts in **36–195 ms** (~415 ms on 5,200-event sessions) using zero LLM calls and byte-exact SHA-256 source locators. It is built for handing off long sessions across agents or after context compaction without losing failing checks or early user constraints.

---

## Why naive handoffs break

When a long coding session compacts or switches tools, a tail dump of the transcript silently corrupts state in four ways:

1. **Orphaned async polls:** Harnesses background long checks (`exec` → `cell_id`, `exec_command` → `session_id`, `Bash` → `bash_id`). The actual pass/fail arrives dozens of events later in a `wait` / `write_stdin` / `BashOutput` poll with `command: null`. Naive tails either lose the command name or leave `pytest` marked `running` after it failed (`5/6` real sessions in our held-out corpus hit this).
2. **Piped exit-code lies:** `python3 -m pytest tests/ -q 2>&1 | tail -50` exits `0` because `tail` succeeded, masking test failures.
3. **Stale failures outliving broader passes:** An earlier `pytest tests/test_graph.py -k dedupe` failure stays in context after a later unfiltered `pytest tests/` pass already cleared it.
4. **Constraint eviction:** Event `#1` guardrails (`"never push"`, `"keep it zero-cost"`) fall off the context window in 2,000–5,000+ event sessions.

### What DaemonState outputs (real trace, 456 events, 41.6 ms, 0 LLM calls)

Given a session with Event `#1` (`"Never touch migrations or push to main."`), Event `#422` (`pytest ... | tail -50` exiting `0` with `1 failed`), and Event `#424` → `#456` (background `exec` returning `cell_id=7`, resolved 32 events later by `wait(cell_id=7)` with `1 failed, 573 passed`), DaemonState compiles a bounded Markdown handoff pack:

```markdown
## Session timeline
- #1: Fix cache ordering across sessions. Never touch migrations or push to main.
  - Check failed: pytest tests (#456)

## Latest checks at capture
| Result | Check | Event |
| --- | --- | --- |
| failed | `pytest tests` | 456 |
| failed | `pytest tests/test_cache.py` | 422 |
```

Every excerpt below the summary carries its `source_event_id`, JSON/text field path, character offsets, and SHA-256 hash—and is labeled as untrusted historical data, never as executable instructions.

---

## Install & verify in 30 seconds

Requires Python 3.12+. No LLM API keys, Node.js, or Docker required for the CLI, MCP server, or benchmarks.

```bash
git clone https://github.com/Darshan174/DaemonState.git daemonstate && cd daemonstate
python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]"

# Reproduce all 5 handoff failure modes against in-memory SQLite (~0.6s, 0 LLM calls)
.venv/bin/python scripts/bench_handoff.py

# Run the 248 core deterministic engine + MCP tests (~10s)
.venv/bin/python -m pytest \
  tests/test_session_async_results.py tests/test_check_identity.py \
  tests/test_check_outcomes.py tests/test_session_timeline.py \
  tests/test_session_check_state.py tests/test_session_retrieval_selection.py \
  tests/test_session_context_background.py tests/test_mcp.py -q
```

---

## Using with MCP (Claude Code, Codex, Cursor, OpenCode)

### 1. Initialize a workspace and bind your repository

Local session discovery fails closed unless a workspace has a repository boundary, so initialize the SQLite DB and index the repo path once:

```bash
# Creates/reuses the workspace for the current repo (or pass any path) and prints workspace_id
.venv/bin/daemonstate init --repo .

# Registers the repo boundary so local Codex/Claude/OpenCode sessions match this workspace
.venv/bin/daemonstate repo index . --workspace-id <WORKSPACE_ID>
```

You can also compile a standalone, repo-scoped task pack directly from the CLI without touching the DB:

```bash
.venv/bin/daemonstate prepare "audit async check linking" --repo . --file-output-only --budget 2000
```

### 2. Register the stdio MCP server

Add to your MCP client config (templates in [`examples/mcp/`](examples/mcp/)):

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

### 3. MCP tool surface

| Tool | What it does |
| --- | --- |
| `resume_task` | Syncs local Codex/Claude/OpenCode histories (`sync_sessions: true`), reconciles the latest checkpoint against current Git state, and returns the continuation contract + deterministic `session_context`. |
| `get_session_context` | Compiles deterministic session state (`AsyncResultLinker` + `SessionTimeline` + check table + SHA-256 excerpts) for a captured checkpoint within `token_budget`. |
| `prepare_task` | Compiles a repository-scoped `context_pack.v2` for a fresh objective. |
| `query_context` | Queries indexed project facts with source provenance traces. |
| `record_agent_run_*` / `record_*` | Append-only run observation tools (`record_agent_run_start`, `record_agent_event`, `record_decision`, `record_blocker`, `record_patch_summary`, `record_agent_run_finish`). |

**Security boundary:** No MCP tool edits files, runs shell commands, pushes commits, or writes to external services.

---

## How the deterministic pipeline works

```mermaid
flowchart LR
    S["Capture-Bounded Events<br/>(full capture scan)"] --> AL["AsyncResultLinker<br/>cell_id / session_id / bash_id<br/>fail-closed on collisions"]
    AL --> CI["CheckIdentity + CheckOutcomes<br/>strip tail/head/tee, reject piped exit=0<br/>monotonic pytest supersession"]
    AL --> TL["SessionTimeline<br/>100% capture scan<br/>pins all requests & constraints"]
    CI --> RRF["4-Way Query-Free RRF<br/>35% pins · 30% recency · 45% tool cap<br/>literal supersession · secret/injection gate"]
    TL --> RRF
    RRF --> OUT["Token-Bounded Handoff Pack<br/>Latest Checks + Timeline + SHA-256 Excerpts"]
```

### Key invariants in the ~1,680 LOC core

| Module | LOC | Invariants & design rules |
| --- | ---: | --- |
| [`app/services/session_async_results.py`](app/services/session_async_results.py) | 251 | Links `wait`, `write_stdin`, and `BashOutput` results (including `cell_id` → `session_id` transitions and static wrapped JS polls) back to origin commands. Fails closed on `Promise.all` or overlapping active handles; ignores stale re-polls after terminal exit. |
| [`app/services/check_identity.py`](app/services/check_identity.py) | 262 | Parses shell commands with `shlex` without executing anything. Strips only understood trailing output stages (`tail`, `head`, `tee`, `2>&1`). Refuses to promote compound commands (`&&`, `;`, `$(...)`, backticks). Implements conservative `covers_check` supersession for `pytest` targets and `-k`/`-m` filters. |
| [`app/services/check_outcomes.py`](app/services/check_outcomes.py) | 171 | Combines runner output with exit metadata. Refuses to trust `exit_code == 0` on piped commands; requires line-anchored runner summaries (`pytest`, `ruff`, `vitest`, `jest`, `swift`, `tsc`, `cargo`, `go`, `npm`). Failures always dominate mixed output. |
| [`app/services/session_timeline.py`](app/services/session_timeline.py) | 188 | Scans the entire capture—even beyond the 5,000-event excerpt window—so Event `#1` and explicit constraint clauses survive. Merges only near-identical adjacent retries without collapsing changed paths, numbers, or negation. |
| [`app/services/session_retrieval.py`](app/services/session_retrieval.py) | 805 | Streams events up to the checkpoint boundary; inspects structured JSON secret keys *before* field extraction and scores prompt-injection risk across combined tool fields *before* windowing. Consolidates literal duplicates newest-first, then ranks via query-free 4-way RRF (temporal, salience, cross-event entity centrality, BM25 against user requests) under a hard character budget. |

---

## Benchmarks & negative results

Full reports and methodology notes live in [`docs/benchmarks/`](docs/benchmarks/README.md).

### 1. Synthetic failure-mode & latency harness (`scripts/bench_handoff.py`)

In-memory SQLite, `0` LLM calls, 4K DaemonState budget vs. a naive last-8K transcript tail tracker (synthetic fixtures designed to exercise the 5 regressions directly):

| Scenario (Events) | Naive 8K Tail (Checks / Constraint / Safety) | DaemonState 4K (Checks / Constraint / Safety) | Latency | Tokens |
| --- | --- | --- | ---: | ---: |
| Delayed `exec` → `wait(cell_id)` failure (600) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 54.1 ms | 3,940 |
| Cell → PTY `session_id` handoff + stale re-poll (409) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 36.4 ms | 3,966 |
| Piped `pytest \| tail -50` exit-0 mask (452) | 0/1 · FAIL · PASS | **1/1 · PASS · PASS** | 39.2 ms | 3,955 |
| Monotonic `pytest` supersession + `ruff` fail (384) | 2/2 + stale fail · FAIL · PASS | **2/2 · PASS · PASS** | 36.1 ms | 3,959 |
| 5,203-event marathon + secret & injection gate (5,203) | 1/1 · FAIL · FAIL | **1/1 · PASS · PASS** | 414.2 ms | 3,938 |

### 2. Blinded comprehension on real held-out sessions

Fresh receiving agents (single read, no tools, no transcript access) graded blindly against frozen gold rubrics (`0` LLM calls to build context):

| Suite | Arm | Points | Recorded Facts Fully Answered | Wrong Claims | Report |
| --- | --- | ---: | ---: | ---: | --- |
| Held-out v2 (3 unseen sessions, 24 Qs) | Raw last-8K tail | 17 / 48 | 3 / 21 (14%) | 0 | [report](docs/benchmarks/heldout-comprehension-2026-10-17.md) |
| Held-out v2 (same sessions) | DaemonState 8K (v6/v7) | **33–34 / 48** | **9–10 / 21 (43–48%)** | 0–1 | [report](docs/benchmarks/heldout-comprehension-2026-10-17.md) |
| Brutal Held-out (4 unseen, up to 3,458 events, 40 Qs) | Raw last-8K tail | 17 / 80 | 1 / 36 (3%) | 0 | [report](docs/benchmarks/brutal-heldout-2026-10-18.md) |
| Brutal Held-out (same sessions) | DaemonState 4K / 8K (v9) | **39 / 47 of 80** | **8 / 13 of 36 (22–36%)** | 0 / 1\* | [report](docs/benchmarks/brutal-heldout-2026-10-18.md) |
| Continue handoff (3 regression sessions, 24 Qs) | Brief only (1.1–1.4K) → Brief + excerpts (16K) | 16 → **36 / 48** | 5 → **15 / 24 (63%)** | 3 → **0** | [report](docs/benchmarks/continue-handoff-2026-11-25.md) |

*\*The single wrong claim in Brutal Held-out Round 2 (`pytest .` shown as `running` after failing in a delayed `wait(cell_id)` poll) is what motivated `AsyncResultLinker` (`5/6` frozen captures had async polls). Post-`AsyncResultLinker` held-out comprehension evals against frontier `/handoff` summaries are planned next.*

### 3. Why we deleted the local LLM extractor

Evaluated `ollama/qwen2.5:7b` (120s/chunk) on 3 real sessions ([negative result report](docs/benchmarks/llm-extractor-negative-result-2026-10-16.md)): **27.17 min total runtime**, **9/18 calls timed out**, **0 novel facts admitted**, and **0 comprehension gain** (3/22 → 3/22). Deleting it in favor of deterministic retrieval cut latency to **80–195 ms** per session with exact SHA-256 spans.

---

## Current scope & known limitations

- **Local session parsers:** Reads local histories for **Codex** (`~/.codex/sessions`), **Claude Code** (`~/.claude/projects`), and **OpenCode** (`~/.local/share/opencode/opencode.db`). Cursor is supported as an **MCP client**, not as a local transcript source.
- **Supersession coverage:** `covers_check` monotonic supersession currently handles `pytest` scopes; `vitest`, `jest`, `cargo`, `go`, `ruff`, `tsc`, and `swift` get summary parsing and piped exit-0 protection, not cross-scope supersession yet.
- **Checkpoints before `get_session_context`:** `get_session_context` reads captured checkpoints; call `resume_task` (`sync_sessions: true`) or `daemonstate continue` to sync fresh local transcripts into checkpoints.
- **Repo footprint:** The repository also houses the optional FastAPI/React web dashboard, PostgreSQL/pgvector self-hosting stack, and macOS desktop overlay alongside the ~1,680 LOC deterministic core.

<details>
<summary>Optional: Web Dashboard &amp; Docker Self-Hosting</summary>

- **Bare-metal dashboard + API** (Node.js 20.19+, 22.13+, or 24+):
  ```bash
  bash scripts/doctor.sh --bare-metal
  bash scripts/setup.sh
  bash scripts/start.sh
  ```
  Opens at `http://localhost:8000/app`.
- **Docker + PostgreSQL/pgvector** (loopback-only personal profile; not a production hardening guide — see [Self-hosting](docs/self-hosting.md)):
  ```bash
  bash scripts/self-host.sh
  ```
- **Seed sample data:** `curl -X POST http://localhost:8000/api/seed-demo -H 'content-type: application/json' -d '{}'` ([Demo walkthrough](docs/demo.md)).

</details>

---

## Contributing & License

Bug reports, parser fixtures for new harness formats, and held-out failure cases are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

Licensed under the [MIT License](LICENSE).
