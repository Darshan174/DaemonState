# Troubleshooting

Start every investigation with:

```bash
daemonstate doctor --repo /path/to/your/repo
```

`doctor` checks Git state, detected harnesses, repo-matched sessions, live compile latency, pause state, saved checkpoints, MCP registrations, and installed continuity hooks in one command.

---

## Common Issues

### 1. Antigravity doesn't show the `daemonstate` MCP server after `init`

`daemonstate init --write-mcp` writes the server entry to `~/.gemini/config/mcp_config.json`, which Antigravity reads at startup/reload.

**Fix:** Reload your Antigravity window (or open **Plugins → MCP Servers** and refresh). Confirm `daemonstate` appears with `6 tools enabled`. Also make sure `daemonstate` is installed on `PATH` (e.g., `uv tool install --editable /path/to/DaemonState`) or that `mcp_config.json` points to your `.venv/bin/daemonstate`.

### 2. `daemonstate doctor` reports `Repo sessions: 0`

Sessions are matched to your repository by normalized Git root / worktree path. If you just created a new clone or switched directories, prior chats may be associated with another folder path.

**Fix:**
- Run `daemonstate status --all --limit 10` to see all discovered sessions across every repo and their recorded `cwd`.
- Compile a specific session across repos with `daemonstate handoff --all --from <harness> --no-save`, or target a file directly with `--session-file /path/to/transcript.jsonl`.

### 3. Automatic hooks aren't saving checkpoints

Check `daemonstate doctor`:
- If **Auto-capture** says `paused`, run `daemonstate resume`.
- If **Continuity** is missing your harness, run `daemonstate install-hooks --target all`.
- If a hook command fails silently (hooks intentionally fail open so they never block your agent), test it directly in your shell:
  ```bash
  daemonstate hook session-start --format antigravity   # Antigravity protojson
  daemonstate hook session-start --format claude        # Claude Code JSON
  daemonstate hook stop --format claude
  ```

### 4. Handoff shows a `Drift warning`

DaemonState compares the session's recorded `cwd` and Git branch against your current repository checkout.
- **Worktree drift:** The previous session ran in another worktree/directory; uncommitted changes there are not in your current working tree.
- **Branch drift:** Your current branch differs from the branch active when the session ran.

This is intentional — verify `git status` and `git branch` before continuing work.

### 5. A passing check is labeled `passed (stale: files edited later)`

A file edit occurred *after* the last passing test/lint run in the transcript. DaemonState refuses to claim the repo is currently green when edits happened afterward — re-run the check before merging or pushing.

### 6. Sandboxed environment (`PermissionError` reading `~/.claude` or `~/.cursor`)

Some agent sandboxes restrict read access to home-directory harness folders. All 5 parsers catch `OSError` / `PermissionError` gracefully and fall back to accessible transcripts or saved hidden Git-ref checkpoints (`refs/daemonstate/checkpoints/*`).

### 7. Piping CLI output includes ANSI escape codes

DaemonState automatically disables color when stdout is not a TTY. To force plain output even in an interactive terminal, set:

```bash
NO_COLOR=1 daemonstate doctor
```

Or pass `--json` for machine-readable output.
