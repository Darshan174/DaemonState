# DaemonState Benchmarks & Evaluation Reports

DaemonState's context selection and verification-state architecture is guided by
blinded, frozen-gold evaluations and reproducible synthetic failure-mode
benchmarks.

## Reproducible Local Benchmark (Zero DB, Zero API Keys)

Run [`scripts/bench_handoff.py`](../../scripts/bench_handoff.py) on any checkout
to benchmark DaemonState against a naive last-8K transcript tail across five
cross-agent handoff failure modes (delayed `cell_id` polls, `cell_id -> session_id`
handoffs, `pytest | tail -50` exit-code masking, monotonic pytest scope
supersession, and 5,200+ event constraint survival + secret/injection gating):

```bash
.venv/bin/python scripts/bench_handoff.py
```

## Blinded Offline Evaluation Reports

All reports below used frozen source captures, frozen gold rubrics written before
context generation, fresh receiving agents with no tools or transcript access,
and anonymized graders:

| Date | Evaluation | Key Result | Report |
| --- | --- | --- | --- |
| 2026-10-16 | Local LLM semantic extraction (`qwen2.5:7b`) vs. baseline | **Negative result:** 27.17 min runtime, 9/18 timeouts, 0 novel facts → LLM extractor deleted | [llm-extractor-negative-result-2026-10-16.md](llm-extractor-negative-result-2026-10-16.md) |
| 2026-10-17 | Held-out v2 (DaemonState 8K vs. raw last-8K transcript) | **33–34/48 vs. 17/48** (~2× comprehension at equal 8K budget, 0 model calls) | [heldout-comprehension-2026-10-17.md](heldout-comprehension-2026-10-17.md) |
| 2026-10-18 | Brutal held-out (4 unseen sessions up to 3,458 events, Rounds 1 & 2) | **47/80 vs. 17/80** raw tail; exposed delayed `wait(cell_id)` poll bug in 5/6 captures | [brutal-heldout-2026-10-18.md](brutal-heldout-2026-10-18.md) |
| 2026-11-25 | Continue handoff (brief-only vs. brief + retrieved excerpts) | **16/48 → 36/48** (13 wins, 0 losses, 0 wrong claims) | [continue-handoff-2026-11-25.md](continue-handoff-2026-11-25.md) |
