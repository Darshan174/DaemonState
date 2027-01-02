# Architecture & Design

DaemonState v2 is a **deterministic, zero-LLM session state compiler** written in `<7,500` lines of Python 3.12 with a single runtime dependency (`mcp`).

Its core thesis is empirically grounded: **coding-agent handoffs fail on deterministic state-reconstruction bugs, not lack of prose summarization.** Blinded held-out evaluations showed that running a local 7B LLM extractor took 27.17 minutes, timed out on 9/18 calls, and added **0 novel facts** ([negative result report](./benchmarks/llm-extractor-negative-result-2026-10-16.md)), whereas deterministic async linking, piped-exit rejection, check supersession, and exact-excerpt retrieval doubled downstream comprehension in `<20 ms`.

---

## End-to-End Compilation Pipeline

```text
Local Agent Logs (5 harnesses)
   │
   ▼
1. Parsers (src/daemonstate/parsers/)
   │  Normalizes Antigravity, Claude Code, Codex, Cursor, OpenCode
   │  into chronologically ordered SessionEvent records.
   ▼
2. AsyncResultLinker (src/daemonstate/async_linker.py)
   │  Links delayed wait / write_stdin / BashOutput / TaskOutput polls
   │  back to their originating command (cell_id -> session_id handoffs).
   ▼
3. CheckIdentity + CheckOutcomes (check_identity.py, check_outcomes.py)
   │  Strips pipes (tail/head/tee), rejects piped exit_code=0,
   │  parses && chains, applies 6-runner monotonic supersession.
   ▼
4. SessionTimeline (src/daemonstate/timeline.py)
   │  Scans 100% of events (even >5,000), strips slash/harness noise &
   │  nested handoffs, resolves mid-session goal & constraint overrides.
   ▼
5. Single-Pass Analyzer (src/daemonstate/analyzer.py)
   │  Computes final check states, stale-after-edit flags, touched files,
   │  final assistant stop point, SHA-256 spans, and safety-gated items.
   ▼
6. 4-Way RRF Ranker + Safety Gate (ranking.py, safety.py)
   │  Pins first/last turns + constraints + failing checks, reserves 30%
   │  for recency, deduplicates literals, filters secrets & injections.
   ▼
7. Repo Map + Branch Chaining + Compiler (repo_map.py, git_store.py, compiler.py)
      Merges live Git state / drift warnings / AST symbols + up to 5 prior
      branch checkpoints -> budget-enforced 4K HandoffPack + Hidden Git Ref.
```

---

## Key Engineering Primitives

### 1. Delayed Async Poll Linking (`async_linker.py`)

Coding agents rarely block synchronously on long test suites. Instead:
- Codex starts `exec("pytest .")` → gets `cell_id=7` → later polls `wait(cell_id=7)` (or transitions `cell_id` → PTY `session_id` via `write_stdin`) where `command` is `null`.
- Claude Code starts `Bash(..., run_in_background=true)` → gets `bash_id` (or `Task` → `task_id`) → later polls `BashOutput` / `TaskOutput`.

`AsyncResultLinker` tracks open handles forward in chronological order, stitches multi-poll outputs back to the originating command, detects non-terminal `"still running"` polls, and **fails closed** on ambiguous `Promise.all` batches or colliding handles (never attributing a pass to the wrong command).

### 2. Piped Exit-Code Rejection & 6-Runner Supersession (`check_identity.py`, `check_outcomes.py`)

- **Shell normalization:** Unwraps `2>&1 | tail -n 50`, `| head`, `| tee`, and `&&`-chained verification commands (`ruff check && pytest -q`) into individual canonical check identities.
- **No piped `exit 0` trust:** If a command is piped to `tail`/`head`/`tee`, exit code `0` reflects the pipe sink, not the test runner. `CheckOutcomes` refuses to mark a piped command `passed` unless a line-anchored runner summary explicitly confirms pass (`pytest`, `ruff`, `vitest`, `jest`, `swift`, `tsc`, `cargo`, `go`, `npm`).
- **Conservative monotonic supersession (`covers_check`):** Across **`pytest`**, **`vitest`**, **`jest`**, **`ruff`**, **`cargo`**, and **`go`**, a later passing broader run (e.g., `pytest tests/`) supersedes an earlier narrower failure (e.g., `pytest tests/test_graph.py -k dedupe`) — never the reverse.
- **Stale-after-edit detection:** If files are modified after a passing check, the check is surfaced as `passed (stale: files edited later)` so the next agent knows to re-verify.

### 3. Full-Capture Timeline, Override Resolution & Nested-Handoff Immunity (`timeline.py`)

- **100% capture scan:** Even on 5,000+ event sessions, `SessionTimeline` scans every user turn so Event `#1` rules are never evicted.
- **Override & plan-gate resolution:** When a later user message explicitly overrides an earlier constraint (e.g., *"actually ignore the earlier rule about config.py"* or *"go ahead"* approving an earlier *"plan first, wait for go-ahead"* gate), DaemonState resolves the override and renders active constraints newest-first with event sequence numbers (higher `#` wins on conflict).
- **Noise & nested-handoff stripping:** Strips harness slash-command wrappers (`<command-name>`, `<local-command-caveat>`, Cursor `<timestamp>`/`<user_query>`), pasted diagnostic reports, questions, pasted AI replies, and pasted prior `# Session Handoff` blobs so historical PRs and file lists never contaminate the active session.

### 4. Exact-Excerpt Provenance & 4-Way RRF (`analyzer.py`, `ranking.py`, `safety.py`)

- Every evidence excerpt carries an exact `(event_id, field, start_char, end_char, sha256)` locator.
- Ranking fuses recency, verification relevance, file/symbol overlap, and constraint/goal salience via Reciprocal Rank Fusion (RRF), reserving 30% of the evidence budget for the tail of the session while pinning Event `#1`, the latest turn, and active failing checks.
- Pre-filtered regex safety gates strip structured secrets and prompt-injection payloads before selection, and Markdown fences dynamically expand past any backticks inside quoted outputs.

### 5. Hidden Git Refs & Cross-Day Branch Chaining (`git_store.py`)

Checkpoints are stored as immutable Git blob objects under:

```text
refs/daemonstate/checkpoints/<sanitized-branch>/<timestamp>-<session_id>
refs/daemonstate/checkpoints/<sanitized-branch>/latest
```

Why hidden Git refs instead of SQLite or dotfiles?
- **Zero working-tree noise:** Never shows up in `git status` or `git diff`.
- **Automatic worktree sharing:** Every `git worktree` shares `.git/objects` and refs, so agents working in parallel worktrees immediately see branch checkpoints — paired with live drift warnings when `cwd` or branch diverges.
- **Batched Git-ref reads & cross-day branch rollup:** `list_checkpoints` and `load_recent_checkpoints(..., limit=5)` load blobs in a single `git cat-file --batch` call and merge unresolved failures and durable guardrails across up to 5 distinct prior sessions on the same branch.

### 6. 3-Gate Background Topic Recall & Multi-Session MCP (`recall.py`, `recall_state.py`, `search.py`)

A fixed 4K startup brief naturally prioritizes the end of the previous session, compressing earlier topics (e.g., an earlier website or billing discussion) down to 1–2 lines. When a fresh session later shifts back to one of those topics, `daemonstate hook prompt-recall` runs automatically (`PreInvocation` in Antigravity gated on `invocationNum == 0`, `UserPromptSubmit` in Claude Code, `beforeSubmitPrompt` in Cursor):

1. **Gate 1 (Activation + Deduplication):** Only runs after startup retrieval (`SessionStart` or `get_session_context`) activated continuity for that session. State and already-injected turn IDs are persisted in `.git/daemonstate-recall.json` (zero working-tree noise), and paused repos or generic/recap prompts exit in `<1 ms`.
2. **Gate 2 (Fast Checkpoint-Only Topic Check):** Matches prompt keywords (with stopword filtering, stemming, and dev-domain aliases) against the retrieved immutable checkpoint's `timeline.entries` (and up to 4 recent branch checkpoints) without opening raw JSONL transcripts. Unrelated prompts bail out immediately.
3. **Gate 3 (Neutral Paired `Request -> AI Reply` Attachment):** Only on a Gate-2 hit does DaemonState open the matched prior transcript, filter out meta-recap turns, extract the paired `Request` + `AI reply` + touched files inside a separate **`900`-token budget**, and frame it neutrally as **`HISTORICAL FACTS ONLY`** — instructing the receiving agent never to silently revert the current request and never to silently ignore a conflict, but to briefly flag contradictions and confirm.

For Codex, OpenCode, or deeper agent-initiated drill-downs, MCP `search_session` (`scope="all"|"previous"|"latest"`, separate `1,200`-token budget with self-echo suppression), `get_event_excerpt`, and `get_session_context` (`session_id` / `checkpoint_ref`) provide the same multi-session recall on demand.

### 7. Source-Budget Ratchet (`scripts/check_max_lines.py`)

To prevent v2 from regrowing into an unmaintainable platform, CI enforces:
- **Max 400 lines per file** across every module in `src/daemonstate/`
- **Max 7,500 total LOC** across `src/daemonstate/`
- **1 runtime dependency** (`mcp`)
