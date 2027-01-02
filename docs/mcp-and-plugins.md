# MCP Server & Native Plugins

DaemonState exposes two agent-facing integrations on top of the same deterministic compiler:

1. **Read-Only stdio MCP Server** — 6 tools that any MCP-compatible harness can call on demand.
2. **Self-Contained Native Plugin Bundles** — 1-unit packages for **Claude Code**, **Antigravity**, and **Cursor** that bundle the MCP server, lifecycle hooks, continuity rules, and 4 slash-skills together.

---

## Read-Only MCP Server (`daemonstate mcp`)

**Strict security contract:** Every MCP tool is strictly **read-only**. No tool edits files, runs shell commands, writes checkpoints, or pushes Git commits. Every payload carries an untrusted-evidence warning and SHA-256 character-offset provenance.

### Tool Reference

| Tool | Required Args | Optional Args | Purpose |
| --- | --- | --- | --- |
| `get_session_context` | — | `repo_path`, `provider`, `session_id`, `checkpoint_ref`, `token_budget` (default `4000`), `use_saved_checkpoint`, `include_branch_history` (default `true`) | Compiles the verified 4K handoff pack from the newest (or specified) local Antigravity, Claude Code, Codex, OpenCode, or Cursor session, or loads a hidden Git-ref checkpoint, including prior branch rollup, stale-check & drift warnings, and an omitted-history index. |
| `get_latest_checks` | — | `repo_path`, `provider`, `session_id` | Returns deterministic verification check states with async poll linking, piped `exit 0` rejection, 6-runner monotonic supersession, and `stale_after_edit` flags. |
| `get_pinned_constraints` | — | `repo_path`, `provider`, `session_id` | Returns all user requests and active explicit constraints scanned across 100% of the capture (resolved for mid-session overrides). |
| `search_session` | `query` | `repo_path`, `provider`, `session_id`, `scope` (`all` \| `previous` \| `latest`), `token_budget` (default `1200`), `limit` (default `8`, max `25`) | Runs zero-LLM token-budgeted BM25 + literal search across recent repo sessions (including prior sessions and omitted history) with self-echo suppression and secret & injection gating. |
| `get_event_excerpt` | `event_id` | `repo_path`, `provider`, `session_id`, `start_char` (default `0`), `max_chars` (default `4000`, max `16000`) | Paginated character-offset drill-down into any specific omitted `event_id` across recent repo sessions (`next_start_char` until `null`). |
| `list_checkpoints` | — | `repo_path`, `branch`, `limit` (default `10`, max `100`) | Lists immutable checkpoints stored in hidden Git refs (`refs/daemonstate/checkpoints/*`). |

### Progressive Disclosure Workflow

Instead of bloating a fresh session's context window with 50K tokens of raw logs, agents follow a 3-step progressive drill-down:

1. **Orient (`~2–4K` tokens):** Start from the `SessionStart` injection or call `get_session_context`. Read `Current state (start here)`, active checks, active constraints, and the omitted-history index.
2. **Search (`0` LLM calls):** If an earlier decision, filename, or error isn't in the 4K brief, call `search_session(query="...")` across 100% of the transcript.
3. **Drill down (`exact` evidence):** Call `get_event_excerpt(event_id="...", start_char=0)` to read the exact untruncated traceback or user turn with SHA-256 verification — never guess.

### Manual MCP Registration

`daemonstate init --write-mcp` writes all three configs automatically:
- **Claude Code / Codex / OpenCode:** `.mcp.json`
- **Cursor:** `.cursor/mcp.json`
- **Antigravity:** `~/.gemini/config/mcp_config.json`

Or register via CLI:

```bash
# Claude Code
claude mcp add daemonstate -- daemonstate mcp

# Codex CLI
codex mcp add daemonstate -- daemonstate mcp
```

---

## Native Plugin Bundles (`plugins/`)

Each harness gets a spec-valid, self-contained plugin directory so users don't have to hand-edit JSON configs:

| Harness | Plugin Directory | Marketplace Manifest | What's Inside |
| --- | --- | --- | --- |
| **Claude Code** | [`plugins/claude/`](../plugins/claude/) | [`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json) | `.claude-plugin/plugin.json`, `.mcp.json`, `hooks/hooks.json` (`PreCompact`/`Stop`/`SessionStart`/`UserPromptSubmit`), 4 skills |
| **Antigravity** | [`plugins/antigravity/`](../plugins/antigravity/) | — | `plugin.json`, `mcp_config.json`, `hooks.json` (camelCase protojson `SessionStart`/`PreInvocation`/`Stop`), `rules/daemonstate-continuity.md`, 4 skills |
| **Cursor** | [`plugins/cursor/`](../plugins/cursor/) | [`.cursor-plugin/marketplace.json`](../.cursor-plugin/marketplace.json) | `plugin.json`, `.mcp.json`, `hooks/hooks.json` (`sessionStart`/`beforeSubmitPrompt`/`stop`), `rules/daemonstate-continuity.mdc`, 4 skills |

### Included Slash-Skills (All 3 Plugins + Root [`skills/`](../skills/))

| Skill | Purpose |
| --- | --- |
| **`/handoff`** | Compile a verified handoff brief for the current repository or switch seamlessly to another harness. |
| **`/status`** | Inspect discovered local sessions, active failing/stale checks, saved checkpoints, and live compile health. |
| **`/search`** | Search 100% of the latest session transcript for omitted errors, file edits, or earlier decisions and drill into exact excerpts. |
| **`/pause`** | Pause or resume automatic checkpoint capture (`daemonstate pause` / `resume`) or prune old checkpoints. |

### Prerequisite for Plugin Bundles

All plugin manifests invoke `daemonstate` on `PATH` (for example, `daemonstate mcp` and `daemonstate hook ...`). Install `daemonstate` once on your `PATH` before enabling a plugin:

```bash
uv tool install --editable /path/to/DaemonState
```
