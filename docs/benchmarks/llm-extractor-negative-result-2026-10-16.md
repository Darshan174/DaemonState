# Real-Session Context Evaluation — Local LLM Extractor Negative Result (2026-10-16)

**Verdict: no useful context-quality improvement was demonstrated with local LLM semantic extraction (`ollama/qwen2.5:7b`).** The extraction pipeline added 27.17 minutes of compute, 9/18 timeouts, and zero novel facts. Based on this evaluation, the extraction-model enrichment path was removed from the product (`7f32066`) in favor of deterministic retrieval (`~80–195 ms`, `0` model calls).

## Configuration Tested

- `EXTRACTION_MODEL=ollama/qwen2.5:7b`
- `EXTRACTION_CHUNK_TIMEOUT_SECONDS=120`
- `SOURCE_INGESTION_TIMEOUT_SECONDS=900`

Before = context compiler with semantic extraction disabled. After = identical frozen capture and repository observation with local-model enrichment enabled.

## Before vs. After (Local LLM Extraction)

| Real capture | Fully covered source expectations | Estimated context tokens | Candidate extraction time | Admitted semantic notes |
| --- | ---: | ---: | ---: | ---: |
| Claude — operations / restore | 2/8 → 2/8 | 1,208 → 1,300 | 10.71 min (642.9s) | 0 (0 novel) |
| OpenCode — graph correctness | 0/8 → 0/8 | 1,053 → 1,174 | 10.90 min (654.1s) | 0 (0 novel) |
| Codex — editor / paste detection | 1/6 → 1/6 | 930 → 1,049 | 5.56 min (333.5s) | 1 (0 novel) |

Across all three eligible captures, independent source review found **3/22 expectations fully supported, 4 partially supported, and 15 missing in both arms**:

- New useful information added: **0** (the single admitted Codex note duplicated a blocker already present in the baseline).
- Total candidate extraction time: **27.17 minutes** across 3 sessions.
- Provider calls: **18**, of which **9 timed out** at the 120-second limit.

## Fresh Receiving-Agent Check

Six isolated Codex subagents each received one exported context and the same frozen questions with no access to raw transcripts or other arms.

| Answer assessment | Before | After |
| --- | ---: | ---: |
| Supported and correct | 3 | 3 |
| Partially supported | 3 | 3 |
| Not recorded / abstained | 15 | 15 |
| Wrong historical branch | 1 | 1 |

## Contrast With Deterministic Retrieval

Replacing LLM extraction with `app/services/session_retrieval.py` (`0` model calls, exact byte-offset SHA-256 locators) cut context build latency on the same frozen captures from **333–654 seconds** down to **80–195 ms** (`65–150 ms` retrieval + `17–45 ms` render) with zero timeouts and ~2× higher comprehension than raw 8K transcript tails.

## What Failed in Local LLM Extraction

1. **Latency:** 30s timeouts failed 6/6 chunks; even at 120s, half of eligible requests timed out.
2. **Grounding vs. paraphrasing:** The 7B model repeatedly paraphrased passages despite the exact-source contract, causing strict verification gates to reject output.
3. **Chronology labeling:** Mixing historical session state with current repository inspection caused receivers to report today's branch instead of the session's historical branch—prompting explicit timestamp separation in `app/services/session_context.py`.
