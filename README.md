<p align="center">
  <a href="https://www.daemonstate.com">
    <img src="frontend/public/favicon.svg" width="60" height="60" alt="DaemonState">
  </a>
</p>

<h1 align="center">DaemonState</h1>

<p align="center">
  <strong>Zero-LLM deterministic session continuity for AI coding agents.</strong><br/>
  Compile verified 4K handoffs in &lt;20 ms across Antigravity, Claude Code, Cursor, Codex, and OpenCode — via native plugins, a read-only MCP server, or CLI, backed by hidden Git refs.
</p>

<p align="center">
  <a href="./docs/quickstart.md"><strong>Quickstart</strong></a> &nbsp;&middot;&nbsp;
  <a href="./docs/README.md">Docs</a> &nbsp;&middot;&nbsp;
  <a href="./docs/mcp-and-plugins.md">MCP &amp; Plugins</a> &nbsp;&middot;&nbsp;
  <a href="./docs/cli.md">CLI</a> &nbsp;&middot;&nbsp;
  <a href="./docs/architecture.md">Architecture</a> &nbsp;&middot;&nbsp;
  <a href="./docs/benchmarks/README.md">Benchmarks</a>
</p>

<p align="center">
  <a href="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Darshan174/DaemonState/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2ea043.svg"></a>
  <a href="pyproject.toml"><img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB.svg"></a>
  <img alt="Zero LLM Calls" src="https://img.shields.io/badge/LLM_calls-0-111827.svg">
  <img alt="1 Runtime Dependency" src="https://img.shields.io/badge/runtime_deps-1_(mcp)-111827.svg">
</p>

---

Switch coding agents mid-task — or open a fresh session after context compaction — without losing failing checks, active constraints, or where you stopped. DaemonState reads your local agent transcripts directly, links delayed background test results, strips false exit codes and stale errors, pins active user rules, and hands the next agent a compact, SHA-256-cited brief stored inside hidden Git refs (`refs/daemonstate/checkpoints/*`).

**No LLM calls. No cloud account. No vector database. No dirty `git status`.**

```text
$ daemonstate doctor
◆ DaemonState · Doctor  /path/to/your-repo
────────────────────────────────────────────────────────────────
  Git repo         ✓ ok (main)
  Harnesses        ✓ claude, codex, opencode, cursor, antigravity
  Repo sessions    ✓ 5 (antigravity:5) in 299.7ms
  Live compile     ✓ 194.63ms (0 LLM calls)
  Auto-capture     ✓ active
  Checkpoints      5 saved in refs/daemonstate/checkpoints/*
  MCP servers      ✓ .mcp.json, antigravity
  Continuity       ✓ claude, antigravity, cursor, AGENTS.md
```

---

## Why This Exists

When you compact a long session or switch from Claude Code to Codex, Cursor, or Antigravity, pasting the last 8K tokens — or trusting a lossy LLM summary — silently breaks the receiving agent:

1. **Orphaned background test results:** Harnesses run slow checks asynchronously (`exec` → `cell_id`, `exec_command` → `session_id`, `Bash` → `bash_id`, `Task` → `task_id`). The actual pass/fail arrives dozens of events later in a `wait` / `write_stdin` / `BashOutput` / `TaskOutput` poll where `command` is `null`. Naive tails report `pytest` as "still running" after it already failed.
2. **Piped `exit 0` lies:** `pytest tests/ -q 2>&1 | tail -50` exits `0` because `tail` succeeded — even when tests failed.
3. **Stale failures outliving passing reruns:** An earlier failing `pytest tests/test_graph.py -k dedupe` lingers after a later unfiltered `pytest tests/` pass cleared it — or a passing check looks green even after files were edited later.
4. **Constraint starvation & stale overrides:** Early user rules (`"never push to main"`, `"zero LLM calls"`) get evicted past 2,000+ events — while later overrides (`"actually go ahead and edit config.py"`) need to supersede the earlier rule cleanly.
5. **Nested handoff contamination:** Pasting a previous handoff into a new chat causes naive summarizers to mistake historical PRs, old file lists, and prior constraints for current work.

**DaemonState v2** solves all five deterministically in **<20 ms** on typical sessions (and ~160 ms on 5,200-event marathons), with **0 LLM calls** and **1 runtime dependency (`mcp`)**.

---

## Choose How You Use It

DaemonState ships three composable surfaces over the exact same deterministic compiler:

| | Native Plugins *(Recommended)* | Read-Only MCP Server | CLI |
| --- | --- | --- | --- |
| **Best for** | Zero-touch automatic continuity inside your IDE/agent | On-demand handoff + progressive drill-down from any MCP client | Manual handoffs, clipboard copy, inspection, scripts & CI |
| **Includes** | MCP + lifecycle hooks + continuity rules + 4 slash-skills | 6 read-only tools (`get_session_context`, `search_session`, `get_event_excerpt`, ...) | 11 subcommands (`init`, `handoff`, `status`, `search`, `doctor`, `pause`, ...) |
| **Zero-touch resume** | Yes (`SessionStart` + `Stop` / `PreCompact` hooks) | Via `AGENTS.md` / harness rule | Optional via `daemonstate install-hooks` |
| **Bundles included** | [`plugins/claude`](plugins/claude/), [`plugins/antigravity`](plugins/antigravity/), [`plugins/cursor`](plugins/cursor/) | Auto-wired for `.mcp.json`, Cursor & Antigravity | Single `daemonstate` executable |

See **[MCP & Plugins Guide](./docs/mcp-and-plugins.md)** and **[CLI Reference](./docs/cli.md)** for full details.

---

## 60-Second Quickstart

Requires **Python 3.12+** (macOS or Linux, zero API keys):

```bash
# 1. Clone and install (editable local install or uv tool install)
git clone https://github.com/Darshan174/DaemonState.git
cd DaemonState
python3 -m venv .venv && .venv/bin/pip install -e .

# 2. Wire MCP configs + zero-touch continuity hooks in any Git repository
.venv/bin/daemonstate init --repo /path/to/your/repo --write-mcp --install-hooks

# 3. Verify everything is green
.venv/bin/daemonstate doctor --repo /path/to/your/repo
```

Want a one-off handoff right now (and copied straight to your clipboard)?

```bash
.venv/bin/daemonstate handoff --repo /path/to/your/repo --copy
```

Need to pause automatic capture temporarily or clean up checkpoints?

```bash
.venv/bin/daemonstate pause --repo /path/to/your/repo
.venv/bin/daemonstate resume --repo /path/to/your/repo
.venv/bin/daemonstate checkpoints --repo /path/to/your/repo --prune --keep 10
```

> Full per-harness instructions (Antigravity, Claude Code, Cursor, Codex, OpenCode, and `uv tool install`) live in **[docs/quickstart.md](./docs/quickstart.md)**.

---

## Supported Agents

DaemonState reads your existing local transcripts — you keep your own subscriptions, models, and workflows.

| Harness | Local Transcript Parser | Zero-Touch Hooks | Auto MCP Config | Native Plugin Bundle | Slash-Skills |
| --- | :---: | :---: | :---: | :---: | :---: |
| **Antigravity** | ✓ (`transcript_full.jsonl`) | ✓ (`SessionStart` / `PreInvocation` / `Stop` protojson) | ✓ (`~/.gemini/config/mcp_config.json`) | ✓ [`plugins/antigravity/`](plugins/antigravity/) | `/handoff` `/status` `/search` `/pause` |
| **Claude Code** | ✓ (`~/.claude/projects/*.jsonl`) | ✓ (`PreCompact` / `Stop` / `SessionStart` / `UserPromptSubmit`) | ✓ (`.mcp.json`) | ✓ [`plugins/claude/`](plugins/claude/) | `/handoff` `/status` `/search` `/pause` |
| **Cursor** | ✓ (`~/.cursor/projects/**/agent-transcripts`) | ✓ (`sessionStart` / `beforeSubmitPrompt` / `stop` + `.mdc` rule) | ✓ (`.cursor/mcp.json`) | ✓ [`plugins/cursor/`](plugins/cursor/) | `/handoff` `/status` `/search` `/pause` |
| **Codex** | ✓ (`~/.codex/sessions/**/*.jsonl`) | ✓ (`AGENTS.md` continuity block) | ✓ (`.mcp.json` / `codex mcp add`) | via `AGENTS.md` + MCP | — |
| **OpenCode** | ✓ (`~/.local/share/opencode/opencode.db`) | ✓ (`AGENTS.md` continuity block) | ✓ (`.mcp.json`) | via `AGENTS.md` + MCP | — |

---

## Architecture

```mermaid
flowchart LR
    subgraph Raw["Naive Last-8K Transcript Dump"]
        R1["Event #12: exec('pytest .')"] --> R2["Event #13: 'Script running (cell_id=7)'"]
        R2 -. "evicted or unlinked" .-> R3["Event #89: wait(cell_id=7)<br/>command=null | 1 failed, 573 passed"]
        R3 --> R4["Fresh Agent:<br/>sees stale 'running', trusts piped exit=0,<br/>drops Event #1 constraints"]
    end

    subgraph DS["DaemonState v2 (0 LLM calls · <20 ms · <7,500 LOC)"]
        direction LR
        P["5 Local Parsers<br/>Antigravity · Claude · Cursor · Codex · OpenCode"] --> AL["AsyncResultLinker<br/>(cell_id / session_id / bash_id / task_id<br/>+ cell->PTY handoff)"]
        AL --> CO["CheckIdentity + CheckOutcomes<br/>(strips tail/tee, rejects piped exit=0,<br/>6-runner supersession + stale-after-edit)"]
        AL --> TL["SessionTimeline<br/>(100% capture scan; goal/constraint<br/>overrides + nested-handoff immunity)"]
        CO --> RRF["4-Way RRF + Safety Gate<br/>(Current state header + SHA-256 locators<br/>+ secret/injection filter + omitted index)"]
        TL --> RRF
        RM["Live Git Drift + Diff Stat + AST Map"] --> OUT
        RRF --> OUT["4K Handoff Pack<br/>Hidden Git Refs · Hooks · 6-Tool MCP Drill-Down"]
    end
```

Every compiled handoff opens with **`## Current state (start here)`** (active goal, stop point, verification rollup, live Git/PR truth), followed by **active user constraints** (newest-first, resolved against mid-session overrides), **latest checks**, **prior branch checkpoint rollup** (up to 5 sessions on the same branch), **SHA-256-cited evidence**, and an **omitted-history index** so the receiving agent can drill into any dropped event via multi-session `search_session` or `get_event_excerpt` instead of guessing.

Mid-session, when you pivot back to an earlier topic from a prior session, DaemonState's **3-gate background topic recall** (`prompt-recall`) runs automatically on `PreInvocation` / `UserPromptSubmit` / `beforeSubmitPrompt`: (1) only active after startup retrieval ran for that session, (2) fast checkpoint-only keyword/alias check (bails out in milliseconds without touching raw logs when unrelated), and (3) on a hit, attaches the paired prior `Request` + `AI reply` + touched files in a separate `900`-token budget framed neutrally as **`HISTORICAL FACTS ONLY`** (never silently overriding your current request or hiding conflicts).

Read the deep dive in **[docs/architecture.md](./docs/architecture.md)**.

---

## Benchmarks (Reproducible in <1 Second, Zero LLM Calls)

Run `python scripts/bench_handoff.py` on any fresh clone — no database, no API keys, no network:

```text
  DaemonState v2 · Handoff Benchmark  (0 LLM calls · 0 DB · local Python)
  Naive 8K Tail: 0/5 passed   │   DaemonState 4K: 5/5 passed

┌──────────────────────────────┬────────┬─────────────────────────────┬─────────────────────────┬─────────┬────────┐
│ Scenario                     │ Events │ Naive Last-8K Tail          │ DaemonState v2 (4K)     │   Speed │ Tokens │
├──────────────────────────────┼────────┼─────────────────────────────┼─────────────────────────┼─────────┼────────┤
│ Background test fails later  │    600 │ ✖ 0/1  ✖ Rule#1  ✔ Safe     │ ✔ 1/1  ✔ Rule#1  ✔ Safe │  19.9ms │  3,925 │
│ Background test switches ID  │    409 │ ✖ 0/1  ✖ Rule#1  ✔ Safe     │ ✔ 1/1  ✔ Rule#1  ✔ Safe │  12.7ms │  3,950 │
│ Piped `pytest | tail` lie    │    452 │ ✖ 0/1  ✖ Rule#1  ✔ Safe     │ ✔ 1/1  ✔ Rule#1  ✔ Safe │  14.1ms │  3,935 │
│ Old bug fixed, linter broken │    384 │ ✖ 2/2+old  ✖ Rule#1  ✔ Safe │ ✔ 2/2  ✔ Rule#1  ✔ Safe │  11.5ms │  3,964 │
│ 2hr chat + leaked key/hack   │  5,203 │ ✔ 1/1  ✖ Rule#1  ✖ Leak     │ ✔ 1/1  ✔ Rule#1  ✔ Safe │ 161.7ms │  3,961 │
└──────────────────────────────┴────────┴─────────────────────────────┴─────────────────────────┴─────────┴────────┘
```

Single-case demo (`python scripts/bench_handoff.py --case async_handoff_demo`):
> Naive tail: `0/2 checks, Event #1 LOST` → DaemonState v2: **`2/2 checks, Event #1 KEPT, 1 async poll linked in 16.4 ms`**

### Blinded Real-Session Evaluations & Why Zero LLM Calls

Full frozen-gold reports live in [`docs/benchmarks/`](./docs/benchmarks/README.md):

- **Held-out v2** (3 unseen sessions, 24 Qs): **33–34 / 48** vs. 17 / 48 raw last-8K tail ([report](docs/benchmarks/heldout-comprehension-2026-10-17.md)).
- **Brutal held-out** (4 unseen sessions up to 3,458 events, 40 Qs): **39–47 / 80** vs. 17 / 80 raw tail; exposed the delayed `wait(cell_id)` async-poll bug in 5/6 captures that motivated `AsyncResultLinker` ([report](docs/benchmarks/brutal-heldout-2026-10-18.md)).
- **Continue handoff** (3 regression sessions, 24 Qs): brief-only **16 / 48** → brief + retrieved excerpts **36 / 48** with 0 wrong claims ([report](docs/benchmarks/continue-handoff-2026-11-25.md)).
- **Negative result — why we deleted the LLM extractor:** evaluating local `ollama/qwen2.5:7b` semantic extraction took **27.17 min**, timed out on **9/18** calls, admitted **0 novel facts**, and produced **0 comprehension gain** ([report](docs/benchmarks/llm-extractor-negative-result-2026-10-16.md)).

---

## How DaemonState Compares

| Capability | Naive Last-8K Tail | Built-in LLM Compaction | Cloud Memory Layers | **DaemonState v2** |
| --- | --- | --- | --- | --- |
| **LLM cost / latency** | Free / instant | Slow + token cost | LLM + embedding + network | **0 LLM calls / <20 ms** |
| **Links delayed async test polls** | No | Often misses `command: null` | No | **Yes (`cell_id`/`session_id`/`bash_id`/`task_id`)** |
| **Rejects piped `exit 0` masks** | No | Unreliable | No | **Yes (deterministic)** |
| **6-runner failure supersession + staleness** | No | No | No | **Yes (`pytest`/`vitest`/`jest`/`ruff`/`cargo`/`go`)** |
| **Cross-harness (Claude ↔ Codex ↔ Cursor ↔ Antigravity)** | Manual copy-paste | Locked to one agent | API-gated | **Native local parsers + Git refs** |
| **On-demand drill-down into omitted events** | Lost forever | Summarized away | Semantic search only | **100%-capture BM25 + char-offset `get_event_excerpt`** |
| **Local-only / zero cloud data** | Yes | Provider-dependent | No (or Docker/DB stack) | **Yes (1 Python dep, hidden Git refs)** |

---

## Privacy & Security by Design

- **100% local & offline:** Reads local transcripts and local Git metadata only. Zero telemetry, zero network calls.
- **Strictly read-only MCP:** No MCP tool edits files, executes shell commands, or pushes commits.
- **Untrusted historical framing:** Every handoff and MCP excerpt is explicitly framed as untrusted historical evidence with SHA-256 provenance, dynamically fenced to prevent Markdown breakout.
- **Secret & prompt-injection gating:** Structured secrets (API keys, tokens, PEM blocks) and prompt-injection payloads are filtered before selection.
- **Instant user control:** Run `daemonstate pause` to halt auto-capture in a repo (stored in `.git/daemonstate-paused`, keeping `git status` clean) or `daemonstate checkpoints --prune` / `--delete-session <id>` to remove stored refs.

See **[docs/privacy-and-security.md](./docs/privacy-and-security.md)** and **[SECURITY.md](./SECURITY.md)**.

---

## Documentation

- **[Quickstart & Harness Setup](./docs/quickstart.md)** — Install, wire Antigravity / Claude Code / Cursor / Codex / OpenCode, and verify with `doctor`
- **[CLI Reference](./docs/cli.md)** — All 11 subcommands, flags, JSON output, privacy controls, and `NO_COLOR`
- **[MCP Server & Plugins](./docs/mcp-and-plugins.md)** — All 6 read-only MCP tools, progressive disclosure workflow, plugin bundles, and 4 slash-skills
- **[Architecture & Design](./docs/architecture.md)** — Pipeline internals, async linking, 6-runner supersession, override resolution, and hidden Git refs
- **[Privacy & Security](./docs/privacy-and-security.md)** — Threat model, safety gates, pausing, pruning, and Git-ref hygiene
- **[Troubleshooting](./docs/troubleshooting.md)** — Common issues and live verification tips
- **[Benchmarks & Evaluations](./docs/benchmarks/README.md)** — Reproducible local suite and blinded held-out reports

---

## Codebase Map (Enforced 400-Line File & 7,500-LOC Ratchet)

Every source module in `src/daemonstate/` is strictly `<= 400` lines and total source stays under `7,500` lines (`python scripts/check_max_lines.py` runs in CI — currently **6,750 / 7,500** LOC across 26 files):

| Module | LOC | Responsibility |
| --- | ---: | --- |
| [`async_linker.py`](src/daemonstate/async_linker.py) | 333 | Binds `wait(cell_id)`, `write_stdin(session_id)`, `BashOutput(bash_id)`, `TaskOutput(task_id)`, cell→PTY handoffs; fails closed on `Promise.all`/collisions. |
| [`check_identity.py`](src/daemonstate/check_identity.py) | 392 | Strips `2>&1 \| tail / head / tee`; conservative monotonic scope supersession (`covers_check`) across `pytest`, `vitest`, `jest`, `ruff`, `cargo`, `go`. |
| [`check_outcomes.py`](src/daemonstate/check_outcomes.py) | 201 | Refuses piped `exit_code=0`; extracts `&&`-chained checks; line-anchored parsers for `pytest`, `ruff`, `vitest`, `jest`, `swift`, `tsc`, `cargo`, `go`, `npm`. |
| [`timeline.py`](src/daemonstate/timeline.py) | 374 | Full-capture timeline across 100% of events; strips slash/harness noise & nested handoffs; resolves mid-session goal/constraint overrides. |
| [`analyzer.py`](src/daemonstate/analyzer.py) | 399 | Single chronological pass: check state, supersession, stale-after-edit detection, final-turn preservation, SHA-256 spans, fast safety gates. |
| [`ranking.py`](src/daemonstate/ranking.py) | 177 | Literal deduplication, first/last turn + constraint pinning, 30% recency reserve, 4-way RRF selection. |
| [`safety.py`](src/daemonstate/safety.py) | 134 | Fast pre-filtered structured secret and prompt-injection gating + safe dynamic Markdown fencing. |
| [`repo_map.py`](src/daemonstate/repo_map.py) | 202 | Live Git branch/HEAD/`diff --stat`/recent commits, worktree & branch drift warnings, and stdlib AST/regex symbol map. |
| [`git_store.py`](src/daemonstate/git_store.py) | 264 | Immutable JSON checkpoints in hidden Git refs (`refs/daemonstate/checkpoints/<branch>/*`), batched `cat-file` reads, multi-session rollup, and pruning. |
| [`parsers/`](src/daemonstate/parsers/__init__.py) | 1,512 | Worktree-aware, multi-profile local parsers for Antigravity, Claude Code, Codex, Cursor, and OpenCode (`6` files, skipping recap-only sessions). |
| [`search.py`](src/daemonstate/search.py) | 235 | Progressive disclosure: zero-LLM 100%-capture BM25 + literal search across single or multiple repo sessions (`1,200`-token budget, self-echo filtering) and paginated char-offset `event_id` drill-down. |
| [`recall.py`](src/daemonstate/recall.py) | 362 | 3-gate background topic recall: fast checkpoint gate, paired prior `Request -> AI reply` extraction, meta-recap filtering, and neutral `HISTORICAL FACTS ONLY` `900`-token injection. |
| [`recall_state.py`](src/daemonstate/recall_state.py) | 202 | Per-session Gate-1 activation & turn-dedupe state in `.git/daemonstate-recall.json`, stemming, stopword filtering, and dev-domain topic aliases. |
| [`compiler.py`](src/daemonstate/compiler.py) | 398 | Pure `compile_handoff()` assembling `Current state (start here)`, cross-day branch rollup, omitted-history index, and strict token budget. |
| [`mcp_server.py`](src/daemonstate/mcp_server.py) | 360 | 6-tool read-only stdio MCP server with multi-session search, cross-session `event_id` resolution, and `session_id` / `checkpoint_ref` support. |
| [`hooks.py`](src/daemonstate/hooks.py) | 372 | Idempotent `PreCompact` / `Stop` / `SessionStart` / `PromptRecall` hooks across Claude Code, Antigravity (protojson), Cursor, and `AGENTS.md`. |
| [`doctor.py`](src/daemonstate/doctor.py) | 193 | Diagnostics, universal MCP config registration (`.mcp.json`, Cursor, Antigravity), and `.git/daemonstate-paused` privacy state. |
| [`ui.py`](src/daemonstate/ui.py) | 163 | TTY-aware terminal formatting with automatic plain-text / `NO_COLOR` fallback. |
| [`cli.py`](src/daemonstate/cli.py) | 363 | 11-subcommand CLI entrypoint. |
| [`models.py`](src/daemonstate/models.py) + [`__init__.py`](src/daemonstate/__init__.py) | 114 | Immutable dataclasses and public package exports. |

---

## FAQ

<details>
<summary><strong>Does DaemonState send my code or transcripts anywhere?</strong></summary>
<br/>
No. DaemonState runs 100% locally on your machine with zero LLM calls, zero telemetry, and zero network requests. It only reads local harness transcript files and local Git metadata.
</details>

<details>
<summary><strong>Do hidden Git refs pollute <code>git status</code> or push to GitHub automatically?</strong></summary>
<br/>
No. Checkpoints are written as immutable Git blob objects under <code>refs/daemonstate/checkpoints/&lt;branch&gt;/*</code>. They never touch your working tree, never appear in <code>git status</code> or <code>git log</code>, and standard <code>git push</code> does not push custom <code>refs/daemonstate/*</code> refs unless you explicitly push that refspec.
</details>

<details>
<summary><strong>What happens when I change my mind mid-session (contradicting Event #1)?</strong></summary>
<br/>
DaemonState tracks constraints across 100% of the session in chronological order and detects explicit overrides/pivots (e.g., <em>"actually ignore the earlier rule about X"</em>, <em>"go ahead and edit config.py"</em>, or approving a plan gate). Active constraints are presented newest-first with event sequence numbers so higher event # always wins on conflict.
</details>

<details>
<summary><strong>Does it work across parallel Git worktrees (e.g., Paradev / Orca / manual worktrees)?</strong></summary>
<br/>
Yes. Because hidden Git refs live in the shared <code>.git</code> object database, checkpoints saved in one worktree are visible to other worktrees on the same repo — and DaemonState automatically flags worktree/branch drift warnings when the current checkout differs from where the session ran.
</details>

<details>
<summary><strong>How do I pause capture or delete checkpoints?</strong></summary>
<br/>
Run <code>daemonstate pause</code> to pause automatic hook capture in the current repo (and <code>daemonstate resume</code> to re-enable it). To clean up stored refs, run <code>daemonstate checkpoints --prune --keep 10</code> or <code>daemonstate checkpoints --delete-session &lt;session_id&gt;</code>.
</details>

<details>
<summary><strong>What happened to the v1 FastAPI / PostgreSQL / desktop platform?</strong></summary>
<br/>
It is archived unmodified on the <a href="https://github.com/Darshan174/DaemonState/tree/archive/v1-platform"><code>archive/v1-platform</code></a> branch and <a href="https://github.com/Darshan174/DaemonState/releases/tag/v1-legacy-platform"><code>v1-legacy-platform</code></a> tag. The <code>frontend/</code> directory on <code>main</code> continues to power <a href="https://www.daemonstate.com">www.daemonstate.com</a> via Cloudflare Workers independently of the Python engine.
</details>

---

## Contributing & License

Small, focused, well-tested pull requests are welcome — see **[CONTRIBUTING.md](./CONTRIBUTING.md)** for engineering guardrails and local verification steps.

Licensed under the **[MIT License](./LICENSE)**.
