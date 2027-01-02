# CLI Reference

DaemonState exposes 11 subcommands under a single executable: `daemonstate`.

- All human-facing commands render **TTY-aware color & status badges** (`✓` / `✗` / `⚠`) automatically and fall back to clean plain text when piped or when `NO_COLOR=1` is set.
- Every operational command supports `--json` for scripting, hooks, and CI.

---

## `daemonstate init`

Inspect local sessions in a repository and optionally register MCP configs and continuity hooks.

```bash
daemonstate init [--repo PATH] [--write-mcp] [--install-hooks] [--json]
```

| Flag | Description |
| --- | --- |
| `--repo PATH` | Target Git repository or worktree (default: `.`). |
| `--write-mcp` | Write MCP configs for `.mcp.json`, `.cursor/mcp.json`, and Antigravity (`~/.gemini/config/mcp_config.json`). |
| `--install-hooks` | Install continuity hooks and rules across all harnesses (`claude`, `antigravity`, `cursor`, `AGENTS.md`). |
| `--json` | Emit structured JSON output. |

---

## `daemonstate handoff`

Deterministically compile a verified 4K handoff pack from the newest local session and save an immutable hidden Git-ref checkpoint.

```bash
daemonstate handoff [--repo PATH] [--all] [--from PROVIDER]
                    [--session-file PATH] [--budget TOKENS]
                    [--out FILE] [--copy] [--no-save]
                    [--no-repo-map] [--no-chain] [--json]
```

| Flag | Description |
| --- | --- |
| `--repo PATH` | Target repository or worktree (default: `.`). |
| `--all` | Search local sessions across **all** repositories instead of filtering to `--repo`. |
| `--from {claude,codex,opencode,cursor,antigravity}` | Restrict discovery to a specific source harness. |
| `--session-file PATH` | Compile directly from a specific transcript JSONL file. |
| `--budget TOKENS` | Strict token ceiling for the handoff brief (default: `4000`). |
| `--out FILE` | Write compiled Markdown to a file instead of stdout. |
| `--copy` | Copy the compiled Markdown handoff directly to the system clipboard (macOS `pbcopy`, Linux `wl-copy`/`xclip`/`xsel`). |
| `--no-save` | Do not write a hidden Git-ref checkpoint. |
| `--no-repo-map` | Skip live Git status, diff stat, and AST symbol map collection. |
| `--no-chain` | Do not chain prior checkpoints from the same Git branch. |
| `--json` | Emit the full structured `HandoffPack` JSON payload. |

**Examples:**

```bash
# Compile latest session in current repo, save checkpoint, copy to clipboard
daemonstate handoff --copy

# Hand off a Codex session from any repo with a 2,500-token ceiling
daemonstate handoff --all --from codex --budget 2500 --no-save --copy

# Pipe straight into a file or another tool
daemonstate handoff --no-save > /tmp/handoff.md
```

---

## `daemonstate status`

List discovered local sessions and saved hidden Git-ref checkpoints.

```bash
daemonstate status [--repo PATH] [--all] [--limit N] [--json]
```

| Flag | Description |
| --- | --- |
| `--repo PATH` | Target repository (default: `.`). |
| `--all` | Show recent sessions across all local repositories. |
| `--limit N` | Maximum sessions/checkpoints to display (default: `10`). |
| `--json` | Emit structured JSON output. |

---

## `daemonstate search`

Run zero-LLM BM25 + literal search across **100%** of the latest local session transcript (including events omitted from the 4K handoff brief), with secret and prompt-injection gating applied.

```bash
daemonstate search QUERY [--repo PATH] [--all] [--from PROVIDER] [--limit N] [--json]
```

**Example:**

```bash
daemonstate search "check_identity" --limit 8
daemonstate search "pytest" --from claude --json
```

---

## `daemonstate checkpoints`

List, inspect, prune, or delete hidden Git-ref checkpoints stored under `refs/daemonstate/checkpoints/<branch>/*`.

```bash
daemonstate checkpoints [--repo PATH] [--branch NAME] [--load REF]
                        [--prune] [--keep N] [--delete-session ID]
                        [--limit N] [--json]
```

| Flag | Description |
| --- | --- |
| `--branch NAME` | Filter checkpoints by branch name. |
| `--load REF` | Print the Markdown (or JSON with `--json`) of a saved checkpoint ref. |
| `--prune` | Delete older checkpoints on the target branch, keeping the newest `--keep` refs. |
| `--keep N` | Number of recent checkpoints to keep when `--prune` is set (default: `10`). |
| `--delete-session ID` | Delete every saved checkpoint belonging to a specific `session_id` (useful for removing scratch or test sessions). |
| `--limit N` | Max checkpoints to list (default: `20`). |

**Examples:**

```bash
# List saved checkpoints
daemonstate checkpoints

# Keep only the 10 newest checkpoints on the current branch
daemonstate checkpoints --prune --keep 10

# Remove all checkpoints from a specific session
daemonstate checkpoints --delete-session 58f29083-25f5-4cda-95ea-5f343f4d6bb2
```

---

## `daemonstate pause` & `daemonstate resume`

Temporarily pause or resume automatic checkpoint capture by lifecycle hooks in the current repository.

```bash
daemonstate pause [--repo PATH] [--json]
daemonstate resume [--repo PATH] [--json]
```

- State is stored in `.git/daemonstate-paused` so `git status` stays completely clean.
- When paused, **all** hooks (`pre-compact`, `stop`, `session-start`, `prompt-recall`) become clean no-ops and MCP tools return `paused` without serving prior context — nothing is deleted.
- `daemonstate doctor` displays `Auto-capture: paused` while paused.

---

## `daemonstate install-hooks`

Idempotently install continuity hooks and rules for one or all harnesses.

```bash
daemonstate install-hooks [--repo PATH] [--scope {project,user}]
                          [--target {all,claude,antigravity,cursor,agents}] [--json]
```

| Flag | Description |
| --- | --- |
| `--scope project\|user` | Install into repo-local config (`.claude/`, `.agents/`, `.cursor/`) or user-global config (`~/.claude/`, `~/.gemini/antigravity/`, `~/.cursor/`). Default: `project`. |
| `--target` | One of `all`, `claude`, `antigravity`, `cursor`, `agents` (default: `all`). |

---

## `daemonstate doctor`

Diagnose Git status, installed harnesses, discovered repo sessions, live compile latency, auto-capture pause state, saved checkpoints, MCP server registrations, and active continuity hooks.

```bash
daemonstate doctor [--repo PATH] [--json]
```

---

## `daemonstate mcp`

Start the read-only stdio MCP server (intended to be launched by an MCP client such as Antigravity, Claude Code, Cursor, Codex, or OpenCode).

```bash
daemonstate mcp
```

---

## `daemonstate hook` *(Internal)*

Lifecycle hook entrypoint invoked automatically by harness hooks (`PreCompact`, `Stop`, `SessionStart`, and `PreInvocation` / `UserPromptSubmit` / `beforeSubmitPrompt` via `prompt-recall`). Always fails open so a hook error never blocks your coding agent.

```bash
daemonstate hook {pre-compact,stop,session-start,prompt-recall} [--repo PATH] [--format {claude,antigravity,plain}]
```
