# Upgrade plan

Starting point and evidence: [baseline report](baseline/README.md).

## Order and acceptance criteria

| # | Milestone | Done when | Status |
|---|---|---|---|
| 1 | Baseline preserved | commit, config, raw outputs and commands saved | done |
| 2 | Corpus | about 14 companies x 3 fiscal years; tracked manifest; second run downloads nothing; fiscal period read from the filing, not guessed from the filing date | done: 42 filings |
| 3 | Parser v2 | table rows keep label, values and column headers; every filing maps to canonical 10-K items; original parser still selectable | done |
| 4 | Benchmark | 100+ test and 60+ dev questions, hashed manifest committed **before** any ablation; labels independent of chunk IDs and of either parser | done: 76 dev, 144 test, frozen before scoring |
| 5 | Retrieval ablations | one change at a time on dev, paired confidence intervals, latency; failures recorded | done: [results](ablations.md) |
| 6 | Grounding | invented citation IDs never reach the user as valid; wrong-period and missing-company questions refused before generation | code and tests done; measured in 9 |
| 7 | API | typed errors, readiness separate from liveness, offline mode, tests without network | code and tests done, Docker smoke test in CI |
| 8 | Demo | cited answer with exact evidence, refusal reasons, recorded answers labeled as recorded | done |
| 9 | Locked test run | baseline and final on identical questions, corpus and generator, once | done: 35.4% to 66.7% of 144 questions, [protocol](test-protocol.md) |
| 10 | Docs | every number traces to a saved result file | done |

## Decisions

**Labels do not reference chunks.** A label is a filing accession plus the evidence itself: a quote
for prose, or row label and displayed value for a table. A chunk is relevant if its normalized text
contains that evidence. The old and new parsers can then be scored on the same questions.

**Evidence groups.** A question has one or more groups. Any passage in a group satisfies it (a figure
is often printed several times, including in the next year's filing). A comparison needs every group.

**Numbers are checked against XBRL.** Each 10-K tags its figures with concept, period, unit and scale.
Those tags give gold values that did not come from a language model.

**Test integrity.** Five companies (KO, CAT, DIS, UNH, VZ) appear only in test. No fact is shared
between dev and test. Settings are chosen on dev. The test split runs once, after design freeze.

**The baseline runs on the expanded corpus** with the original parser, chunker and dense retrieval,
so differences come from the method and not from corpus size.

## Ablation order (dev only)

1. original parsing and chunking, dense (baseline)
2. table-preserving parsing and canonical sections, dense
3. plus company and fiscal-year header in the embedded text
4. BM25 alone
5. dense + BM25 with reciprocal rank fusion
6. plus company/year metadata filter from the question
7. plus a small local cross-encoder reranker
8. per-target retrieval for comparisons, only if comparisons lag after step 6

A step ships only if it improves evidence recall on dev by more than its paired interval suggests is
noise, or simplifies the system at equal quality.
