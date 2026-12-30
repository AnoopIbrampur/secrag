# FinanceBench public sample: results

Rules written first: [test protocol 4](test-protocol-v4.md#set-2-financebench-public-sample-outside-labels). FinanceBench is a set of questions about
company filings written by Patronus AI, so neither the questions nor the answers are ours. Each system answered once.

**No difference between the new and the previous version, and neither is good at these questions.** Of the 90 that could be used, the new system got 25
right and the previous one 24. Both gave 11 wrong answers and left about half unanswered.

| 90 questions | A: previous version | B: simple tag lookup | C: verified figures |
|---|---|---|---|
| Right | 24 | 6 | 25 |
| Partly right | 5 | 8 | 6 |
| Wrong | 11 | 63 | 11 |
| Refused or asked back | 50 | 13 | 48 |
| Wrong among answers given | 28% [16, 43] | 82% [72, 89] | 26% [15, 41] |
| Right, of all 150 in the sample | 16% | 4% | 17% |

C minus A: wrong 0 of 90 (95% paired interval -3 to 3), right +1 (-5 to 7).

## Which questions could be used

| 150 questions | |
|---|---|
| About a quarterly report, press release or earnings release | 38 |
| About an annual report without machine-readable tags, 2015 to 2019 | 22 |
| **Used** | **90**, from 44 filings of 30 companies |

None of the 44 filings was used while building, but 14 questions are about companies that were, in other years. Without those, C has 22 right and 11 wrong
of 76, and A 18 and 11.

## Why the scores are low

These questions often ask for something neither system does: a ratio worked out from several lines, a trend with a reason, or whether a measure makes sense for
that company. About 41 of the 90 mention a ratio, margin, average or growth. C knows a few such measures, and passes the rest to the search and the
model, where most of its wrong answers come from.

| C's answers | Right | Partly | Wrong |
|---|---|---|---|
| Built from tags | 8 | 1 | 4 |
| Read from text by the model | 17 | 5 | 7 |

**The 4 wrong ones built from tags are right to the rounding.** The published answers carry zeros at the end. For "$1616.00" the filing prints 1,615.9, which is
what C answered, and the rule fixed in advance allows one unit of the last printed digit, here one cent. I found this after the run, so the scores above keep
the fixed rule. If zeros at the end are taken as padding, for all three systems:

| After the run | A | B | C |
|---|---|---|---|
| Right | 27 | 7 | 29 |
| Wrong | 8 | 62 | 7 |
| Wrong among answers given | 20% | 81% | 17% |

That leaves no wrong answer among the 13 built from tags, and C minus A is still too small to tell apart from zero (wrong -1, interval -3 to 0; right +2, -4
to 8).

## Limits

- A language model compared 112 of the answers with the published ones, without knowing which system wrote them. No person checked it.
- These systems answer from one or two filings with a small local model. Published FinanceBench scores of larger models are not comparable, because 60 of the
  150 questions are left out here.
- 90 questions can only show a large difference.

## Repeat it

`python -m eval.heldout.financebench` with the steps `fetch`, `filings`, `questions`, `prepare` and `score`. The sample and the filings are downloaded outside the
repository. Outputs: [`eval/results/financebench`](../eval/results/financebench).
