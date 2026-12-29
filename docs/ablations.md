# Retrieval ablations

**Shipped since round 3: passages ranked by their best row or sentence, with the company and period removed
from the question, and five passages from each filing it needs.** On the second
[locked test](results-v2.md) every needed passage reached the model on 81% of 150 questions, against 47%
for the search shipped after round 2.

Rounds 1 and 2 below used the 61 answerable development questions of benchmark v1. They shipped dense
retrieval over chunks with a company/year/section header, inside a company/year filing filter: all evidence
in the top 5 on 39 of 61, against 15 for the original system (0.639 vs 0.246, +0.393 [+0.262, +0.525]). On the
first locked split the same two systems scored 0.553 against 0.228 (n=114, +0.325 [+0.228, +0.430]). New chunks
are longer than the original ones, so the comparison was also made at an equal 6,000 characters of context:
evidence recall 0.713 against 0.262.

Labels: figures come from the filings' XBRL tags. Prose questions were drafted by a language model
and checked by a second, separate model pass that answered them blind. No human has reviewed them yet.

![Ablation results](ablations.png)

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
| **header dense + filter (shipped after round 2)** | **0.639** | 0.506 | 0.007 | +0.393 [+0.262, +0.525] |
| BM25 + filter | 0.525 | 0.375 | 0.003 | +0.279 [+0.115, +0.443] |
| RRF + filter | 0.672 | 0.550 | 0.007 | +0.426 [+0.279, +0.574] |
| RRF + filter + per-target split | 0.639 | 0.583 | 0.010 | +0.393 [+0.246, +0.541] |
| RRF + filter + reranker | 0.590 | 0.437 | 0.010 | +0.344 [+0.180, +0.492] |
| RRF + filter + reranker + per-target split | 0.541 | 0.449 | 0.010 | +0.295 [+0.131, +0.459] |

What this says:
- **Better parsing alone made retrieval worse.** A clean table without its company and year looks
  like the same table in 41 other filings. The header fixes that, and is the largest single gain
  when there is no filing filter.
- **The reranker did not earn its place.** MRR fell by 0.113 [0.014, 0.213] against RRF + filter,
  for about 200 ms per query. It helped prose (0.80 vs 0.70, n=20) and hurt figures (0.58 vs 0.73, n=26).
- **Per-target splitting did not help** comparisons (n=12).
- RRF + filter over dense + filter is +0.033 [-0.082, +0.148]: **not distinguishable** on 61
  questions. Fusion did better on prose (0.70 vs 0.50, n=20) and worse on figures (0.73 vs 0.81, n=26).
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

## Round 2 results: hypothesis rejected
Run once, 2026-12-26. Each row is compared with the same configuration without query focusing.

| configuration, focused query | complete@5 | MRR@10 | change in complete@5 (95% CI) |
|---|---|---|---|
| original parser, dense + filter | 0.607 | 0.488 | +0.262 [+0.131, +0.393] |
| dense + filter | 0.492 | 0.423 | -0.148 [-0.311, +0.016] |
| BM25 + filter | 0.574 | 0.416 | +0.049 [-0.033, +0.131] |
| RRF + filter | 0.623 | 0.479 | -0.049 [-0.148, +0.049] |
| RRF + filter + reranker | 0.656 | 0.522 | +0.066 [-0.016, +0.164] |
| RRF + filter, no header in the index | 0.656 | 0.494 | not run unfocused |

- Focusing clearly helped only the original index, whose chunks carry no company or year.
- With the header in the index, focusing hurt dense retrieval on figures (0.81 to 0.35, n=26) and helped
  prose (0.50 to 0.85, n=20). A likely reason is that chunks still carry the company and year that the
  query no longer mentions, but this was not isolated.
- Is the header still needed once the filter is on? Not shown. With focused queries, header minus no
  header is -0.033 [-0.098, +0.033]. The unfocused case was not run.

## Decision
The [upgrade plan](upgrade-plan.md), written before any scoring, says a step ships only if its gain
exceeds what the paired interval suggests is noise. Applied in order:

| step | change in complete@5 (95% CI) | ships |
|---|---|---|
| new parser alone, over baseline | -0.148 [-0.246, -0.049] | not alone |
| new parser + header, over baseline | +0.328 [+0.197, +0.459] | yes |
| filing filter, over header dense | +0.066 [+0.016, +0.131] | yes |
| BM25 fusion, over dense + filter | +0.033 [-0.082, +0.148] | no |
| reranker, over RRF + filter | -0.082 [-0.197, +0.033] | no |
| per-target split, over RRF + filter | -0.033 [-0.082, +0.000] | no |
| query focusing, over dense + filter | -0.148 [-0.311, +0.016] | no |

The "within 0.02 of the best" rule in round 2 was added after round 1 results were known, and by it
RRF + filter would ship. The two rules conflict, so the earlier one governs. RRF + filter does have the
highest point estimate and stays selectable (`RETRIEVAL_PRESET=hybrid_filter`).

## Round 3: smaller search units (plan, written before running)

*2026-12-28.* v1's locked split has been used, so both v1 splits are development data here: 175 answerable
questions. The result of this round is tested once on a new locked set,
[v2](../eval/bench/RUBRIC.md), frozen before this plan.

**What the misses look like.** With the shipped search, all evidence is in the top 5 for 102 of 175
questions, in the top 20 for 141 and in the top 60 for 163. Every needed passage is in the index. So the
passages are there and ranked too low. Questions that name a line exactly ("total current liabilities",
"goodwill") still find it at rank 18 to 35.

**Hypothesis.** One vector for a passage of up to 1,400 characters averages away the one row or sentence that
answers the question. Scoring a passage by its best single row or sentence will rank it higher.

**Tested, in this order**

| step | change |
|---|---|
| A | more passages from the shipped search: k = 5, 10, 15 |
| B | comparisons: k passages from **each** filing, not k shared between them (round 1 split the same 5) |
| C1 | rank a passage by its best row or sentence, each with its section and table title |
| C2 | C1 fused with the whole-passage ranking (RRF) |
| C3 | C2 fused with BM25 as well |
| D | C1 and C2 with company and period words removed from the question, once the filter is on |

**Rules**
- Configurations are compared at the same number of passages, because more passages always find more.
- A step is kept only if it raises complete@k over the version without it and the paired 95% interval
  excludes zero.
- How many passages the model gets is decided by answers on v1, not by search scores.
- Ollama's own token count must show that no prompt was cut.
- Gold figures come from XBRL tags, so answers are never read from those tags.
- No list of finance synonyms is written by hand: whoever wrote it would have read the questions.
- v2 is run once, after everything is fixed, against the shipped system.

### Round 3 results
Run once, 2026-12-28, on 175 questions. Reproduce with `python -m eval.bench.round3`.

Round 2 said there would be no third round on the development split. This round broke that rule on purpose: once
the first locked test had been run, every v1 question was development data, and more tuning on them could only
be judged on new questions. That is what the second locked set is for.

"All evidence" is the share of questions where every needed passage was given to the model.

| step | configuration, k=5 | passages | all evidence | against the shipped search (95% CI) | kept |
|---|---|---|---|---|---|
| A | shipped search | 5.0 | 0.583 | | |
| B | shipped search, k per filing | 6.1 | 0.623 | +0.040 [+0.011, +0.069] | yes |
| C1 | rows and sentences | 5.0 | 0.297 | -0.286 [-0.371, -0.206] | no |
| C2 | C1 + whole passage | 5.0 | 0.474 | -0.109 [-0.177, -0.046] | no |
| C3 | C2 + BM25 | 5.0 | 0.583 | +0.000 [-0.074, +0.074] | no |
| **D** | **rows and sentences, focused question** | 5.0 | **0.794** | +0.211 [+0.131, +0.291] | **yes** |
| D | C2 with a focused question for the units | 5.0 | 0.749 | +0.166 [+0.109, +0.223] | no |
| **D + B** | **D, k per filing** | 6.1 | **0.851** | +0.269 [+0.189, +0.349] | **yes** |

- **The hypothesis was half right.** Small units alone were much worse. The question names the company and
  the year, a row does not, so the match was driven by words that no row contains. With those words
  removed, small units gave the largest gain since the company and year header.
- **Every kind of question gained:** figures 0.69 to 0.78, two years 0.36 to 0.91, two companies 0.25 to
  0.92, prose 0.57 to 0.91. Questions with no year stayed at 0.78 (n=9).
- **It is not only the extra passages.** With ten passages the old search reached 0.691, below the new one with five.
- D + B over D alone is +0.057 [+0.029, +0.091].
- 9 questions that the old search got are now missed, against 56 gained.
- Round 2 rejected focused questions for whole passages. That stands: it is the combination that works.

**With answers.** The 56 development questions outside prose, answered with D + B by the same model:
49 handled correctly against 45 with the shipped search (0.875 against 0.804). Company comparisons
went from 1 of 4 to 4 of 4, year comparisons from 5 to 7 of 8, single figures stayed at 22 of 26, and
questions with no year fell from 2 to 1 of 3. Wrong answers fell from 6 to 3. Ten questions were
fixed and six broke, each because a similar row now ranks above the right one: "cash
equivalents" in a table of securities, for example, above the balance sheet line. Three of the six are
wrong answers, not refusals.

The plan was to choose the number of passages by answers. Only five was tested with answers, for lack
of computing time, so five stays.

These are development numbers, chosen from 8 configurations on questions that had been read. The
[second locked test](results-v2.md) confirmed them: 0.813 against 0.473.

## What rounds 1 and 2 do not show
- **That the new parser is needed for retrieval.** The original parser with the filter and a focused
  query reaches 0.607, and the shipped configuration's lead over it is +0.033 [-0.131, +0.197]. The
  parser's benefit to answers (labelled table rows) has to be shown by the answer evaluation.
- **That BM25 fusion is useless.** 61 questions cannot settle a difference this small.
- Anything firm about comparisons (n=12) or questions with no stated year (n=3).

## Misses after round 2
These led to round 3. 22 of 61 questions still lack some evidence in the top 5. In 11 of them at least one needed passage is
outside the top 20. Typical: statement totals such as JPMorgan's total liabilities or dividends paid,
one side of a two-company comparison, and prose details buried in long sections.

Prose wants focused queries (0.85 vs 0.50) and figures want the plain query (0.81 vs 0.35). Routing by
question type is a plausible next step, but it was suggested by these 61 questions, so it needs new
questions to test it.

## Reproduce
    export PYTHONPATH=src
    for v in v1 v2 v2h; do python -m secrag.store build --variant $v; done
    python -m eval.bench.run_retrieval --split dev --configs baseline,dense_filter
    python -m eval.bench.plot_ablations

Rankings were identical when rerun. Latency is local, on an Apple M4, one query at a time.
