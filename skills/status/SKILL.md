---
name: status
description: Diagnose DaemonState harnesses, hooks, MCP servers, pause state, checkpoints, and live compile speed in this repository.
---

# DaemonState Status & Doctor

Run diagnostics and report the structured state clearly:

```bash
daemonstate doctor --json
daemonstate status --json
```

Report: Git repo/branch, detected harnesses (`claude`, `codex`, `opencode`, `cursor`, `antigravity`), matched repo sessions, live compile latency, whether auto-capture is active or paused, MCP server registration, and continuity hooks. If hooks or MCP are missing, recommend `daemonstate init --write-mcp --install-hooks`.
