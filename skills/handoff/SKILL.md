---
name: handoff
description: Compile or inspect a verified zero-LLM DaemonState handoff pack, check latest verification status, or search omitted session history.
---

# DaemonState Handoff

Use DaemonState when resuming after compaction, switching between Claude Code / Codex / OpenCode / Cursor, or verifying which tests actually passed or failed.

1. Call `get_session_context` (MCP) to load the bounded handoff pack with linked async checks, Event #1 constraints, stale-check warnings, and live Git drift.
2. If an omitted traceback or earlier turn is referenced under **Omitted history**, call `get_event_excerpt(event_id=...)` or `search_session(query=...)` to inspect it without guessing.
3. Run `daemonstate doctor` in the terminal if no session is discovered or hooks need verification.
