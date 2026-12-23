# Held-out v3: Continue Handoff With Retrieved Excerpts (2026-11-25)

**Continue now gives the receiving agent more than twice as much understanding as before (`16 → 36` of 48 points, 13 wins, 0 losses, 0 wrong claims).**

Same three held-out sessions, frozen inputs, and 24 frozen questions/gold as the 2026-10-16 corpus (unread during development). Code frozen at commit `1a1f527` before rendering; zero model calls used to generate contexts. 12 fresh receivers (one per session × arm, single read, no tools), 3 blinded graders (four anonymous answer sets each). All receiver quotes matched the context each receiver saw (`0` unmatched).

| Arm (≈ tokens) | Points /48 | Full | Partial | Not recorded | Wrong |
| --- | ---: | ---: | ---: | ---: | ---: |
| v7_8k — 2026-10-17 copy path, reused verbatim (8K) | 34 | 13 | 8 | 3 | 0 |
| v8_8k — copy path with Phases 1–2 (8K) | 32 | 12 | 8 | 2 | 2 |
| continue_before — Continue brief only, before Phase 3 (1.1–1.4K) | 16 | 5 | 6 | 10 | 3 |
| **continue_now — Continue brief + excerpts, Claude Code profile (16K)** | **36** | **15** | **6** | **3** | **0** |

Paired per question: `continue_now` vs `continue_before` = **13 wins / 11 ties / 0 losses**; `v8_8k` vs `v7_8k` = 1 / 21 / 2; `continue_now` vs `v8_8k` = 4 / 19 / 1 (different budgets, not like-for-like).

## Key Findings

1. **Retrieved exact excerpts drive the gain.** Brief-only Continue left receivers unable to answer 10 of 24 questions and produced 3 wrong claims; adding retrieved excerpts cut misses to 3 and wrong claims to 0.
2. **Constraint pinning matters for long sessions.** One late user constraint (`"cost free"`) was crowded out when all user spans competed for the pin share—prompting dedicated constraint extraction and rendering in `app/services/session_timeline.py`.

## Limits

Three sessions from one user, one receiver per cell, no repeat runs. These sessions have informed design twice and are retained as a regression benchmark rather than a fresh unseen split.
