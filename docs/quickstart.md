# Quickstart & Harness Setup

DaemonState requires **Python 3.12+** and **Git** on macOS or Linux. It needs no API keys, no background daemon, and no external database.

## 1. Install

### Editable install (recommended while working from a clone)

```bash
git clone https://github.com/Darshan174/DaemonState.git
cd DaemonState
python3 -m venv .venv
.venv/bin/pip install -e .
```

### Global CLI with `uv` (recommended for everyday use across all repos)

```bash
uv tool install --editable /path/to/DaemonState
daemonstate --help
```

*(Using `uv tool install --editable` puts `daemonstate` on your `PATH`, which also makes hook commands and plugin `.mcp.json` configs work out of the box without hardcoded virtualenv paths.)*

---

## 2. Wire Your Repository (1 Command)

Inside any Git repository where you use coding agents:

```bash
daemonstate init --repo /path/to/your/repo --write-mcp --install-hooks
```

What this does safely and idempotently:
- **MCP registration:** Writes `.mcp.json` (Claude Code / Codex / OpenCode), `.cursor/mcp.json` (Cursor), and registers `daemonstate` in `~/.gemini/config/mcp_config.json` (Antigravity).
- **Zero-touch hooks & rules:** Installs lifecycle hooks (`PreCompact`, `Stop`, `SessionStart`) and continuity rules for Claude Code (`.claude/settings.json`), Antigravity (`.agents/hooks.json` + `.agents/rules/daemonstate-continuity.md`), Cursor (`.cursor/hooks.json` + `.cursor/rules/daemonstate-continuity.mdc`), and `AGENTS.md` (Codex / OpenCode).
- **Clean Git state:** Repo-local hook/MCP configs contain machine-local paths; keep `/.mcp.json`, `/.agents/hooks.json`, `/.claude/settings.json`, `/.cursor/hooks.json`, and `/.cursor/mcp.json` in `.gitignore` (already configured in DaemonState itself).

---

## 3. Verify With `daemonstate doctor`

```bash
daemonstate doctor --repo /path/to/your/repo
```

Expected output:

```text
◆ DaemonState · Doctor  /path/to/your/repo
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

## 4. Per-Harness Setup Notes

### Antigravity

- **Transcript discovery:** Automatically reads `~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl` and matches sessions to your repository.
- **Hooks:** `daemonstate install-hooks --target antigravity` writes strict camelCase protojson hooks (`SessionStart` → `injectSteps`, `Stop` → `{}`) to `.agents/hooks.json` (or `~/.gemini/antigravity/hooks.json` with `--scope user`) and an always-on continuity rule.
- **MCP:** `daemonstate init --write-mcp` (and `--install-hooks`) automatically registers `daemonstate` in `~/.gemini/config/mcp_config.json`. **Reload your Antigravity window** (or refresh MCP Servers in Plugins) once after first setup so the 6 tools attach.
- **Native plugin:** [`plugins/antigravity/`](../plugins/antigravity/) bundles `plugin.json`, `mcp_config.json`, `hooks.json`, the continuity rule, and 4 slash-skills.

### Claude Code

- **Transcript discovery:** Reads `~/.claude/projects/` and `~/.claude-alt/projects/` across worktrees and profiles.
- **Hooks:** `daemonstate install-hooks --target claude` wires `PreCompact` (auto-checkpoint before compaction), `Stop` (checkpoint at turn end), and `SessionStart` (`startup|resume|compact|clear` verified context injection).
- **MCP:** Reads `.mcp.json` automatically, or register globally via:
  ```bash
  claude mcp add daemonstate -- daemonstate mcp
  ```
- **Native plugin:** Load [`plugins/claude/`](../plugins/claude/) or point Claude Code's plugin marketplace at `.claude-plugin/marketplace.json`.

### Cursor

- **Transcript discovery:** Reads `~/.cursor/projects/**/agent-transcripts/**/*.jsonl`.
- **Hooks & rule:** `daemonstate install-hooks --target cursor` configures `.cursor/hooks.json` (`sessionStart` / `stop`) and `.cursor/rules/daemonstate-continuity.mdc` (`alwaysApply: true`).
- **MCP:** `daemonstate init --write-mcp` writes `.cursor/mcp.json`.
- **Native plugin:** [`plugins/cursor/`](../plugins/cursor/) + `.cursor-plugin/marketplace.json`.

### Codex CLI / Codex App

- **Transcript discovery:** Reads `~/.codex/sessions/**/*.jsonl` (including `local_shell_call`, `apply_patch`, and async `exec`/`wait`/`write_stdin` polls).
- **MCP & continuity:** Register MCP via `.mcp.json` or:
  ```bash
  codex mcp add daemonstate -- daemonstate mcp
  ```
  Run `daemonstate install-hooks --target agents` to add the idempotent continuity section to `AGENTS.md`.

### OpenCode

- **Transcript discovery:** Reads `~/.local/share/opencode/opencode.db` (SQLite, read-only) with paired tool calls and results.
- **MCP & continuity:** Wire `.mcp.json` and `AGENTS.md` via `daemonstate init --write-mcp --install-hooks`.

---

## 5. Test Zero-Touch Continuity Live

1. Run a short session in any supported harness (or save a checkpoint with `daemonstate handoff --repo .`).
2. Open a **brand-new chat** in Antigravity, Claude Code, or Cursor inside the same repository.
3. Send `"Continue where we left off."` without pasting anything.
4. Confirm the new session immediately knows your prior session ID, branch, active failing/stale checks, active user constraints, and exact stop point.
