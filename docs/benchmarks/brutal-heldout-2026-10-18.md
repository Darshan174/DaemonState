# Brutal Held-Out Evaluation — Rounds 1 & 2 (2026-10-18)

4 unseen sessions (2 normal; 2 very long: **3,458** and **2,395** events), 10 hard questions each, frozen before any context was generated. Zero LLM calls were used to build any context.

## Round 1: DaemonState vs. Raw Transcript Tail

5 blind readers (Claude Sonnet, Latin-square rotation), 4 blind graders (Codex subagents).

| Arm | Points /80 | Facts fully answered /36 | Missing | Wrong |
| --- | ---: | ---: | ---: | ---: |
| Raw transcript, last 8K (no DaemonState) | 17 | 1 | 28 | 0 |
| Overview only (no retrieval) | 30 | 4 | 17 | 1 |
| Codex v6, 8K | 38 | 7 | 12 | 1 |
| v8 (pinned intent + recency reserve + RRF), 8K | 41 | 9 | 9 | 3 |
| v8, 4K (product default) | 39 | 8 | 10 | 3 |

Paired: `v8 8K` vs `raw 8K` = **20 wins / 18 ties / 2 losses**. `v8 8K` vs `v6 8K` = 6 / 30 / 4.

Main failures observed in Round 1:
1. Very long sessions (2,395–3,458 events).
2. Stale latest-check state: contexts showed an earlier failing check and missed the later passing rerun, causing all 3 `v8` wrong answers.
3. Tool observations (1/8 points at best).

## Round 2: v9 (Latest-Check Table) vs. v8

Same 4 frozen held-out sessions and gold. `v9` contexts read by 2 fresh blind Sonnet readers; all 16 answer sets (`v8 4K/8K` from Round 1 + `v9 4K/8K`) regraded together, anonymized, by 4 Claude graders.

| Arm | Points /80 | Facts fully answered /36 | Wrong |
| --- | ---: | ---: | ---: |
| v8 4K | 42 | 8 | 0 |
| v9 4K (default) | 39 | 8 | 0 |
| v8 8K | 45 | 10 | 0 |
| **v9 8K** | **47** | **13** | 1 |

Paired: `v9 8K` vs `v8 8K` = 4 wins / 34 ties / 2 losses; `v9 8K` vs `v9 4K` = 7 wins / 33 ties / 0 losses.

Grader drift note: regrading the identical `v8` answers moved them `39 → 42` and `41 → 45` (`37/40` and `36/40` questions unchanged); differences of ±3–4 points are within grader noise.

## Root-Cause Discovery That Drove `AsyncResultLinker`

Round 2 uncovered a structural harness defect: Codex `exec` returns `"Script running with cell ID N"`, while the actual result arrives dozens of events later in a `wait` tool result carrying `{"cell_id": N}` and `command: null`. Because `v9` did not link those split events, its check table showed `pytest .` as `running` after it had finished `1 failed / 573 passed`—producing the sole wrong answer in `v9 8K`.

Delayed poll results occurred in **5 of 6 frozen captures**, directly motivating `app/services/session_async_results.py`, `app/services/check_identity.py`, `app/services/check_outcomes.py`, and `app/services/session_timeline.py`.
