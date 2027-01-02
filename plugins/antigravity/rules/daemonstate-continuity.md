---
trigger: always_on
---

# DaemonState Session Continuity

When starting or resuming a session in this repository, call DaemonState MCP `get_session_context` (if not already injected by a SessionStart hook). If DaemonState reports `paused` or its MCP server is unavailable, stop immediately — do not call other DaemonState tools or fall back to CLI/Git refs; proceed normally as a fresh session. Otherwise, on your first reply, open with a 2-line **Resumed** confirmation stating: (1) which prior session/branch you continued from, (2) active failing/stale checks and highest-priority user constraints (higher event # wins on conflict), and (3) your immediate next step. When shifting to an earlier topic not detailed in the opening brief, use `search_session` or `get_event_excerpt` across prior sessions instead of guessing.
