# Retrieval ablations (dev split only)

61 answerable dev questions, 42 filings, k=5. `complete@5` = every piece of evidence the question
needs is in the top 5. Raw per-question results: `eval/results/retrieval_dev_*.json`.

## Round 1
Run once, 2026-12-26, after the benchmark was frozen.

| configuration | complete@5 | MRR@10 | wrong filing@5 | vs baseline, complete@5 (95% CI) |
|---|---|---|---|---|
| baseline: original parser, dense | 0.246 | 0.213 | 0.459 | |
| table-preserving parser, dense | 0.098 | 0.120 | 0.541 | -0.148 [-0.246, -0.049] |
| + company/year/section header | 0.574 | 0.430 | 0.295 | +0.328 [+0.197, +0.459] |
| BM25 (with header) | 0.279 | 0.256 | 0.534 | +0.033 [-0.115, +0.180] |
| dense + BM25, RRF | 0.508 | 0.444 | 0.341 | +0.262 [+0.115, +0.410] |
| baseline + filing filter | 0.344 | 0.284 | 0.010 | +0.098 [+0.016, +0.197] |
| header dense + filter | 0.639 | 0.506 | 0.007 | +0.393 [+0.262, +0.525] |
| BM25 + filter | 0.525 | 0.375 | 0.003 | +0.279 [+0.115, +0.443] |
| **RRF + filter** | **0.672** | 0.550 | 0.007 | +0.426 [+0.279, +0.574] |
| RRF + filter + per-target split | 0.639 | 0.583 | 0.010 | +0.393 [+0.246, +0.541] |
| RRF + filter + reranker | 0.590 | 0.437 | 0.010 | +0.344 [+0.180, +0.492] |

What this says:
- **Better parsing alone made retrieval worse.** A clean table without its company and year looks
  like the same table in 41 other filings. The header fixes that, and is the largest single gain.
- **The reranker did not earn its place.** MRR fell by 0.113 [0.014, 0.213] against RRF + filter,
  for about 200 ms per query. It helped prose (0.80 vs 0.70, n=20) and hurt figures (0.58 vs 0.73, n=26).
- **Per-target splitting did not help** comparisons (n=12).
- RRF + filter over dense + filter is +0.033 [-0.082, +0.148]: **not distinguishable** on 61
  questions.
- The filter's year and company come from the question text. Questions that name neither get less
  from it.

## Round 2: hypothesis written before running
Inspecting round 1 misses: with the filing already fixed by the filter, the company name and year in
the question match cover pages, auditor reports and exhibit lists.

Hypothesis: removing company and period words from the query **after** filtering improves retrieval.
Tested on dense, BM25, RRF and reranked variants, each against its own round 1 version, plus one
check of whether the header is still needed once the filter is on.

Decision rule: ship the simplest configuration whose complete@5 is within 0.02 of the best. The
reranker must beat the same configuration without it by at least 0.05 to justify its latency. No
round 3 on this split unless a bug is found.
