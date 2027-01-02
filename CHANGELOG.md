# Changelog

All notable changes to DaemonState are documented in this file.

## 2.0.0 - 2027-01-02

### Added

- **Native Antigravity support (`src/daemonstate/parsers/antigravity.py`, `src/daemonstate/hooks.py`):**
  parses local Antigravity `transcript_full.jsonl` sessions, emits strict
  camelCase protojson for `SessionStart` (`injectSteps`) and `Stop` (`{}`)
  hooks, installs always-on continuity rules, and registers the stdio MCP
  server in `~/.gemini/config/mcp_config.json`.
- **Self-contained plugins for Claude Code, Antigravity, and Cursor (`plugins/`):**
  shipped spec-valid plugin bundles (`plugins/claude/`, `plugins/antigravity/`,
  `plugins/cursor/`) plus `.claude-plugin/marketplace.json`,
  `.cursor-plugin/marketplace.json`, and four slash-skills (`handoff`,
  `status`, `search`, `pause`).
- **Top-of-brief `Current state (start here)` & override resolution (`src/daemonstate/compiler.py`, `src/daemonstate/timeline.py`):**
  surfaces active goal, stop point, verification rollup, and live Git/PR truth
  at the top of every handoff; resolves mid-session goal/constraint pivots and
  plan gates; strips harness slash-command noise, pasted AI replies, and nested
  handoff contamination.
- **Privacy controls, checkpoint pruning & polished terminal UX (`src/daemonstate/ui.py`, `src/daemonstate/doctor.py`, `src/daemonstate/git_store.py`):**
  added `daemonstate pause` / `resume` (via `.git/daemonstate-paused` so
  `git status` stays clean), `daemonstate checkpoints --prune --keep N` and
  `--delete-session <id>`, universal MCP wiring (`.mcp.json`,
  `.cursor/mcp.json`, Antigravity `mcp_config.json`), and TTY-aware output with
  plain-text / `NO_COLOR` fallback.
- **Progressive disclosure over MCP & CLI (`src/daemonstate/search.py`):**
  added `search_session` (100%-capture BM25 + literal search) and
  `get_event_excerpt` (paginated character-offset drill-down) plus an
  omitted-history event index in every handoff brief.
- **Zero-touch lifecycle hooks & diagnostics (`src/daemonstate/hooks.py`, `src/daemonstate/doctor.py`):**
  added idempotent `daemonstate install-hooks --target all|claude|antigravity|cursor|agents`
  and `daemonstate doctor` (checking Git state, harnesses, sessions, live
  compile latency, pause state, checkpoints, MCP configs, and continuity hooks).
- **6-runner monotonic supersession & `&&`-chained checks (`src/daemonstate/check_identity.py`, `src/daemonstate/check_outcomes.py`):**
  extended conservative `covers_check` supersession from `pytest` to `vitest`,
  `jest`, `ruff`, `cargo`, and `go`, plus `&&`-chained check extraction and
  Vitest `[queued]` progress-line handling.
- **Check staleness, Git drift, and multi-session branch chaining (`src/daemonstate/analyzer.py`, `src/daemonstate/repo_map.py`, `src/daemonstate/git_store.py`):**
  detects files edited after a passing check (`passed (stale: files edited later)`),
  surfaces worktree/branch drift warnings + `git diff --stat` + recent commits,
  and carries unresolved failures & unrepeated constraints across up to 5 prior
  checkpoints on the same Git branch.
- **Cursor local transcript parser (`src/daemonstate/parsers/cursor.py`):**
  discovers and parses Cursor JSONL agent transcripts alongside Antigravity,
  Claude Code (with `TaskOutput` async linking), Codex (with
  `local_shell_call`, `apply_patch` edit extraction, and non-shell JS REPL
  handling), and OpenCode (paired tool call/result events), with sandbox-safe
  `OSError` guards across all 5 parsers.

### Changed

- **Replaced the legacy v1 server/database monolith on `main` with DaemonState v2**
  (`src/daemonstate/`, single runtime dependency `mcp`, enforced `<= 400`-line
  per-file and `<= 6,000`-LOC total source-budget ratchet via
  `scripts/check_max_lines.py`).
- Optimized real-session safety & regex hot paths and consolidated Git status
  calls (`~3×` faster on large real Codex transcripts; `11–20 ms` on synthetic
  400–600 event benchmarks, `~160 ms` on 5,203 events).
- Replaced SQLite/PostgreSQL/Alembic checkpoint storage with immutable hidden
  Git-ref checkpoints (`refs/daemonstate/checkpoints/<branch>/*`) that travel
  cleanly across Git worktrees without dirtying `git status`.
- Added live Git status + stdlib AST/regex repo symbol mapping
  (`src/daemonstate/repo_map.py`) and universal worktree + multi-profile local
  session discovery across all 5 supported harnesses.
- Preserved `frontend/` (powering `www.daemonstate.com` via Cloudflare Workers)
  and `docs/benchmarks/` on `main`.
- Archived the full v1 FastAPI/PostgreSQL/desktop platform unmodified on the
  `archive/v1-platform` branch and `v1-legacy-platform` tag.

## 0.3.0 - 2026-12-26

### Added

- Added the deterministic, zero-LLM session state engine (`~1,680 LOC`):
  - `AsyncResultLinker` (`app/services/session_async_results.py`) to bind
    delayed `wait`, `write_stdin`, and `BashOutput` poll results (including
    `cell_id` -> `session_id` transitions and static wrapped polls) back to
    origin commands, failing closed on `Promise.all` or handle collisions.
  - `CheckIdentity` (`app/services/check_identity.py`) and `CheckOutcomes`
    (`app/services/check_outcomes.py`) for shell-aware output stripping
    (`tail`, `head`, `tee`, `2>&1`), refusing piped `exit_code == 0` masks,
    line-anchored runner summary parsing (`pytest`, `ruff`, `vitest`, `jest`,
    `swift`, `tsc`, `cargo`, `go`, `npm`), and conservative monotonic `pytest`
    scope supersession.
  - `SessionTimeline` (`app/services/session_timeline.py`) to scan full
    captures beyond the 5,000-event excerpt window so Event `#1` and explicit
    user constraints are preserved.
  - Query-free 4-way RRF selection with literal consolidation, structured
    secret gating, and prompt-injection filtering
    (`app/services/session_retrieval.py`).
- Wired deterministic session retrieval directly into MCP via
  `get_session_context` and `resume_task`, plus `daemonstate init --repo .`
  for one-command local workspace bootstrap.
- Added the zero-DB, zero-LLM offline handoff benchmark
  (`scripts/bench_handoff.py`) and published blinded held-out evaluation
  reports plus the local LLM extractor negative-result report under
  `docs/benchmarks/`.
- Added the workstation product loop, immutable work checkpoints,
  `workspace_foundation.v2` compiler/renderer, repository indexing, audited
  local harness adapters, optional macOS floating control, and self-hosted
  Docker deployment profile (now archived on `archive/v1-platform`).

### Changed

- Removed the local LLM semantic extraction path after blinded real-session
  evaluations showed zero novel facts and 9/18 timeouts at 27.17 min runtime;
  replaced it with deterministic exact-excerpt retrieval (36–195 ms).
- Licensed the repository under the MIT License (`LICENSE`).
