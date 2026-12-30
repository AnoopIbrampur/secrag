# Evidence sheet

Every claim made about this project, where it comes from and how to repeat it. Commands assume the setup in the
[README](../README.md#run-it) and `export PYTHONPATH=src:.`

## Measured on locked questions

| Claim | Value | Source | Repeat |
|---|---|---|---|
| **Verified figures on 11 unseen companies**: wrong among answers given | 13.2% to 7.0%, n = 178 questions, 95% interval of the new share 4.0 to 12.1 | [results-v4](results-v4.md) | `python -m eval.heldout.score` on [the saved answers](../eval/results/locked-v4) |
| The same test, right answers | 70% to 82%, interval of the gain 5 to 19 points | [results-v4](results-v4.md) | the same |
| The same test, wrong answers per question | 10.7% to 6.2%, a drop of 4.5 points, interval 1.1 to 8.4 | [results-v4](results-v4.md) | the same |
| Questions answered | 81% to 88% | [results-v4](results-v4.md) | the same |
| A simple tag lookup on the same questions | 84 right, 91 wrong, 3 refused | [results-v4](results-v4.md) | the same |
| Released system's wrong answers whose figures are all printed in the passages they cite | 17 of 19 | [results-v4](results-v4.md) | `python -m eval.heldout.report --dir eval/results/locked-v4` |
| Wrong by origin of the figure, new system | From tags 2 of 99, from text 9 of 58 | [results-v4](results-v4.md) | the same |
| Right answers from tags that point to the exact cell | 95 of 97 | [results-v4](results-v4.md) | the same |
| Median time on a laptop, no paid service | 22.7 s to 14.3 s, on 183 questions. Rough: one ran on battery | [results-v4](results-v4.md) | the same |
| FinanceBench, 90 usable of 150 public questions: released, simple lookup, new | Right 24, 6, 25. Wrong 11, 63, 11 | [results-financebench](results-financebench.md) | `python -m eval.heldout.financebench score` with the sample downloaded |
| Questions handled correctly, second locked test | 50% to 79%, n = 136, interval of the gain 21 to 37 points | [results-v2](results-v2.md) | `python -m eval.bench.score_answers` on the saved answers in `eval/results` |
| The same after a second reading of the scorer's verdicts | 52% to 77% | [results-v2](results-v2.md) | The corrections are listed there |
| First locked test | 35% to 67%, n = 144. Other questions, so not comparable with the line above | [results](results.md) | as above |
| Answer-fit check, third locked test | Stopped 9 of 26 answers scored wrong, lost 1 of 106 right | [results-v3](results-v3.md) | `python -m eval.bench.report_v3` |

## Measured on development questions

The rules were written with these questions or companies in view. They show that the code does what it should on known
cases, not how it will do on new ones.

| Claim | Value | Repeat |
|---|---|---|
| Wrong answers by cause, released version | 24 of 31 gave a true figure for a neighbouring measure | [baseline-facts](baseline-facts.md); causes assigned by a language model |
| Past test questions about figures, answered by rule | 273 right, 0 wrong, 2 asked back, 102 passed on, of 377 | `python -m eval.heldout.development` (8 s) |
| Practice questions drawn from the filings, answers read from the printed tables, answered by rule | 372 right, 1 wrong, 10 refused, 7 asked back, 225 passed on, of 615 draws (595 different questions) | `python -m eval.heldout.rehearse --seed 33 34 35` (45 s) |
| A simple tag lookup by word overlap, on the 390 of those that the rules settled | 288 right, 102 wrong | the same command |
| 60 single figures in everyday words: released system, simple lookup, new system | Right 48, 18, 51. Wrong 5, 42, 5 | [answers](../eval/results/practice-v4), `python -m eval.heldout.score` |
| 30 comparisons in the filing's words, the same three | Right 20, 25, 28. Wrong 4, 5, 0 | the same, folder `pairs` |
| 10 percentages of a total in the filing's words, the same three | Right 0, 0, 10. Wrong 0, 10, 0. The first run of the new system got 8. The released system gave both parts and no percentage | the same, `facts-rerun` and `facts` |
| Wrong answers, new minus released, 95% paired interval | Filing's words -4 of 40 (-8 to -1). Everyday words 0 of 60 (-3 to 3) and 0 of 35 (-4 to 4) | `eval.heldout.score` on folders `pairs`, `natural`, `fresh` |
| Wrong among answers given, and share answered, new system | Filing's words 0 of 38, 95%. Everyday single figures 5 of 56, 93%. Everyday comparisons and percentages 2 of 29, 83%. The goal of under 5% wrong is not met in everyday words | the same |
| Right answers from tags that point to the exact row and year | 76 of 76 | `same_cell` in `eval/heldout/score.py` |
| 29 of those comparisons in everyday words, before the repair | Right 11, 5, 11. Wrong 9, 24, 9 | folder `pairs-everyday` |
| 25 new comparisons in everyday words, after it | Right 20, 12, 22. Wrong 2, 13, 2 | folder `fresh` |
| 10 new percentages in everyday words, after it | Right 0, 0, 5. Wrong 0, 10, 0 | the same |
| Wrong among answers by the label shown, everyday words, `natural` and `fresh` together | Verified 2 of 8, interpreted 2 of 36, supported by the text 3 of 41. One of the two verified ones has been corrected since | the same |
| Everyday questions that the rules settle without a model | 1 of 60, and it was scored wrong | the same |
| Public page, everyday words: the right line is among the four offered | 30 of 42 single figures, 20 of 29 comparisons | `python -m eval.heldout.offered eval/results/practice-v4/natural` |
| Wrong choices by the model, one reading against two that must agree | 7 to 2 of 60, with 2 right ones lost. The check was designed on these questions | Not kept as a command |
| The first draw from the filings, before the fixes (seeds 21 to 23). Not repeatable: the code of that moment was not committed | 322 right, 19 marked wrong, 10 refused, 3 asked back, 261 passed on, of 615. 7 of the 19 were misreadings and 12 were faults in the key | [test-protocol-v4](test-protocol-v4.md#rehearsal) |
| Practice questions passed to the model, single figures only, from an earlier draw | 17 right, 9 refused, 2 marked wrong because of faults in the key, of 28 | Not repeatable: the sampler has changed since |

## Not measured yet

| Claim we cannot make | What it needs |
|---|---|
| Under 5% wrong | The locked test gave 7.0%, with an interval of 4.0 to 12.1 |
| That a *verified* label means correct | It was wrong 4 times in 53 in the locked test |
| Better than the released version on FinanceBench | 25 right against 24 of 90 questions. A difference that small says nothing |
| Agreement with a person | A human review. No person has checked the questions, the labels or the grading |
| Real use | The project has no users or customers to report |

## Checks that run on every push

[Workflow](../.github/workflows/tests.yml): unit tests; the benchmark files match their frozen hashes; a scan for API
keys; the public page in Chromium (live answers, a blocked download, phone and desktop, light and dark, an axe
accessibility scan); known vulnerabilities in the pinned dependencies; and the container, which must return a verified
figure with no key and no network model.

## Where things are

| | |
|---|---|
| Released version measured above | commit `7a0bfc4` |
| Verified figures as tested | commit `2d1ceb6`. Two faults the test found were fixed later, and no score includes that |
| Verified figures, current | branch `fact-verification`, [pull request 4](https://github.com/AnoopIbrampur/secrag/pull/4) |
| Public page | https://anoopibrampur.github.io/secrag/ still serves the released version. The page that computes answers is on the branch and goes live when the branch is merged |
| Raw answers and scores | [`eval/results`](../eval/results) |
