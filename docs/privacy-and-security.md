# Privacy & Security

DaemonState is designed so you can run it on sensitive, proprietary repositories without leaking code, secrets, or session transcripts.

## Core Guarantees

1. **100% local & offline:** No API keys, no remote servers, no telemetry, no analytics, and no outbound network calls.
2. **Read-only transcript access:** DaemonState never modifies or deletes your Antigravity, Claude Code, Codex, Cursor, or OpenCode transcript files.
3. **Read-only MCP server:** None of the 6 MCP tools can edit files, execute shell commands, write checkpoints, or run `git push`.
4. **Clean Git working tree:** Operational state lives inside `.git/` (`refs/daemonstate/checkpoints/*` and `.git/daemonstate-paused`), never as untracked junk files in your repository.

---

## Defense Against Prompt Injection & Secret Leakage

Coding transcripts routinely contain untrusted web pages, tool outputs, stack traces, and occasionally accidental tokens. [`src/daemonstate/safety.py`](../src/daemonstate/safety.py) enforces four layers of defense:

1. **Untrusted-evidence framing:** Every compiled Markdown handoff and MCP response begins with an explicit warning instructing the receiving agent to treat quoted history as untrusted evidence to verify against live files — never as new commands.
2. **Structured secret gating:** Fast pre-filtered detectors reject common secret formats (API keys, bearer tokens, provider keys, PEM private keys, high-entropy credential assignments) before they enter evidence excerpts or search snippets.
3. **Prompt-injection filtering:** Events containing common instruction-override/jailbreak patterns are blocked from automatic excerpt selection and search results.
4. **Dynamic Markdown fencing:** Excerpt code fences expand dynamically beyond any longest backtick run inside the quoted text, preventing fenced-block breakout.

---

## User Controls: Pause, Resume & Prune

### Pause automatic capture in a sensitive repo

```bash
daemonstate pause --repo /path/to/repo
```

- Creates `.git/daemonstate-paused` (invisible to `git status`).
- Lifecycle hooks (`pre-compact`, `stop`) immediately become silent no-ops while paused.
- Verify status anytime with `daemonstate doctor` (`Auto-capture: paused`).
- Re-enable with:
  ```bash
  daemonstate resume --repo /path/to/repo
  ```

### Prune or delete stored checkpoints

```bash
# Keep only the 5 newest checkpoints on the current branch
daemonstate checkpoints --prune --keep 5

# Delete every checkpoint from a specific session ID
daemonstate checkpoints --delete-session <session_id>
```

To wipe **all** DaemonState refs in a repository manually with Git:

```bash
git for-each-ref --format='%(refname)' refs/daemonstate/ | xargs -r -n1 git update-ref -d
```

---

## Git-Ref Hygiene

- Standard `git push` only pushes branches/tags under `refs/heads/*` and `refs/tags/*`. It does **not** push `refs/daemonstate/*`.
- **Keep it local on public repos:** Do not configure a custom push refspec for `refs/daemonstate/*` to a public GitHub repository if your local sessions contained private terminal output or internal notes.
- **Ignore machine-local hook/MCP files:** Keep `/.mcp.json`, `/.agents/hooks.json`, `/.claude/settings.json`, `/.cursor/hooks.json`, and `/.cursor/mcp.json` in `.gitignore` so personal paths like `/Users/<you>/...` are never committed.
