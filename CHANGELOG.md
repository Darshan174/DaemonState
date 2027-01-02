# Changelog

## 2.0.0 - 2027-01-02

### Added

- **Progressive disclosure over MCP & CLI (`src/daemonstate/search.py`):**
  added `search_session` (100%-capture BM25 + literal search) and
  `get_event_excerpt` (paginated character-offset drill-down) plus an
  omitted-history event index in every handoff brief.
- **Zero-touch lifecycle hooks & diagnostics (`src/daemonstate/hooks.py`):**
  added idempotent `daemonstate install-hooks` (`PreCompact` auto-checkpoint +
  `SessionStart` verified context injection), `daemonstate doctor`, and native
  `.claude-plugin/` + `skills/handoff/SKILL.md` manifests.
- **6-runner monotonic supersession (`src/daemonstate/check_identity.py`):**
  extended conservative `covers_check` supersession from `pytest` to `vitest`,
  `jest`, `ruff`, `cargo`, and `go`.
- **Check staleness, Git drift, and branch chaining:** detects files edited
  after a passing check (`passed (stale: files edited later)`), surfaces
  worktree/branch drift warnings + `git diff --stat` + recent commits, and
  carries unresolved failures & unrepeated constraints forward from prior
  checkpoints on the same Git branch.
- **Cursor local transcript parser (`src/daemonstate/parsers/cursor.py`):**
  discovers and parses Cursor JSONL agent transcripts alongside Claude Code
  (with `TaskOutput` async linking), Codex (with `local_shell_call`,
  `apply_patch` edit extraction, and non-shell JS REPL handling), and OpenCode
  (paired tool call/result events).

### Changed

- **Replaced the legacy v1 server/database monolith on `main` with DaemonState v2**
  (`src/daemonstate/`, `<4,900` LOC, single runtime dependency `mcp`, enforced
  `<= 400`-line file & `5,000`-LOC source budget ratchet via
  `scripts/check_max_lines.py`).
- Optimized real-session safety & regex hot paths and consolidated Git status
  calls (`~3×` faster on large real Codex transcripts; `12–19 ms` on synthetic
  400–600 event benchmarks).
- Replaced SQLite/PostgreSQL/Alembic checkpoint storage with immutable hidden
  Git-ref checkpoints (`refs/daemonstate/checkpoints/<branch>/*`) that travel
  cleanly across Git worktrees without dirtying `git status`.
- Added live Git status + stdlib AST/regex repo symbol mapping
  (`src/daemonstate/repo_map.py`) and universal worktree + multi-profile local
  session discovery for Claude Code, Codex, and OpenCode.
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
- Added the workstation product loop: Continue for the newest eligible local
  session, Library for project-scoped Codex/Claude Code/OpenCode history and
  recovery checkpoints, and Execute for objective-independent Workspace
  Context plus up to three explicitly selected historical Session Contexts.
- Added immutable work checkpoints, compact hash-bound Session Context,
  repository reconciliation, attachment/preservation gates, and distinct
  browser-staging versus observed provider-execution contracts.
- Added the deterministic `workspace_foundation.v2` compiler and renderer for
  objective-independent Workspace Context, with repository/evidence binding,
  copy-safety and coverage reports, semantic/artifact hashes, and immediate
  recompilation before copy.
- Added repository indexing/watch support for bounded files, symbols, routes,
  manifests, Git state, deterministic structural edges, and exact test links.
- Added `daemonstate prepare`, `continue`, `repo`, `harness`, `eval`, `worker`,
  `db`, `credentials`, `init`, and `mcp` command families, including audited
  local Codex, Claude Code, and OpenCode execution adapters.
- Added source revision, claim/evidence, memory, checkpoint, continuation,
  context, graph, connector, prompt-snippet, and desktop-control API families
  with workspace/source authorization.
- Added the optional macOS floating control for verified Workspace/Session
  Context copy and focus-preserving paste without automatic submission.
- Added a hardened single-host, authenticated API-only deployment profile with
  Caddy, PostgreSQL/pgvector, Redis, worker health, metrics, explicit migrations,
  file-backed secrets, and backup/restore tooling.

### Changed

- Removed the local LLM semantic extraction path after blinded real-session
  evaluations showed zero novel facts and 9/18 timeouts at 27.17 min runtime;
  replaced it with deterministic exact-excerpt retrieval (36–195 ms).
- Licensed the repository under the MIT License (`LICENSE`).
- Added a supported, loopback-only personal Docker self-hosting flow with
  generated local secrets, an explicit database migration gate, readiness
  checks, PostgreSQL/pgvector, and the sync worker.
- The bare-metal start command now supervises both the API and sync worker.

### Current alpha boundaries

- Local session discovery reads Codex, Claude Code, and OpenCode histories;
  Cursor is supported as an MCP client rather than a local session source.
- Monotonic scope supersession (`covers_check`) currently covers `pytest`.
- Evidence, Sources, and Integrations have implemented backend contracts but
  their top-level browser routes remain intentionally under construction.
- Browser desktop handoff and the floating control are macOS-specific; Docker
  cannot discover host-only session history or open local coding apps.
- The hardened deployment is single-tenant, single-host, and API-only.
- The `workspace_foundation.v2` schema defines first-class production-flow,
  verification-run, change-intent, and durable-fact collections; the default
  compiler does not yet populate or render those four collections.
