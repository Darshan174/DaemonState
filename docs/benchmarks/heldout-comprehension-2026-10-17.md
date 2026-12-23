# Held-out v2: DaemonState vs. Raw Transcript (2026-10-17)

**DaemonState's retrieved context roughly doubles what a fresh agent understands compared with pasting the same amount of raw transcript. The v7 selector ties the v6 selector overall: it fixes early user intent and constraints, while highlighting the need for a capture-time recency reserve.**

Three held-out sessions, frozen inputs, and 24 frozen questions/gold (gold hash-verified, unread during development). 12 fresh receivers (one per session × arm, same model, single read, no tools), 3 blinded graders (four anonymous answer sets each). All 154 receiver quotes matched the context each receiver saw. Zero LLM calls were used to construct any context.

| Arm (≈ tokens) | Points /48 | Facts fully answered /21 | Partial | Missing | Wrong |
| --- | ---: | ---: | ---: | ---: | ---: |
| before — 2026-10-16 compiler, no retrieval (1.4–2.9K) | 21 | 4 | 7 | 9 | 1 |
| **raw8k — last 8K of raw transcript, no DaemonState** | **17** | **3** | 5 | 13 | 0 |
| old8k — v6 retrieval (8K) | 34 | 10 | 8 | 3 | 0 |
| new8k — v7 retrieval (8K) | 33 | 9 | 9 | 2 | 1 |

All arms correctly abstained on 3/3 absence controls. Paired per question: `new8k` vs `raw8k` = 12 wins / 8 ties / 4 losses; `old8k` vs `raw8k` = 13 / 7 / 4; `new8k` vs `old8k` = 3 / 17 / 4.

## Key Findings

1. **Selection is the product.** An unselected 8K tail scored below even the 2K overview. It is dominated by recent tool output and loses the task, constraints, and reasoning.
2. **Pinned user intent recovers early constraints.** `v7` recovered the original request and explicit cost-free constraint that every earlier arm missed.
3. **Budgeting needs an explicit capture-time recency reserve.** Pins and fused ranking alone took budget from the newest verification runs—prompting the 30% recency reserve added in v8 (`app/services/session_retrieval.py`).

## Limits

Three sessions from one user, one receiver per cell, no repeat runs: a 1-point total difference is within noise. Measures comprehension rather than end-to-end live coding completion.
