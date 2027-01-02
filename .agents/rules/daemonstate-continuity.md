---
trigger: always_on
---

# DaemonState Session Continuity

When starting or resuming a session in this repository, call DaemonState MCP `get_session_context` (if not already injected by a SessionStart hook). On your first reply, open with a 2-line **Resumed** confirmation stating: (1) which prior session/branch you continued from, (2) active failing/stale checks and highest-priority user constraints (higher event # wins on conflict), and (3) your immediate next step. Use `search_session` or `get_event_excerpt` for omitted details instead of guessing.
