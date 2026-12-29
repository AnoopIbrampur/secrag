# Evidence sheet

Every claim made about this project, where it comes from and how to repeat it. Commands assume the setup in the
[README](../README.md#run-it) and `export PYTHONPATH=src:.`

## Measured on locked questions

| Claim | Value | Source | Repeat |
|---|---|---|---|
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
| Past test questions about figures, answered by rule | 274 right, 0 wrong, 2 asked back, 101 passed on, of 377 | `python -m eval.heldout.development` (8 s) |
| Templated questions with answers read from the printed tables, answered by rule | 136 right, 0 wrong, 1 asked back, 68 passed on, of 205 | `python -m eval.heldout.rehearse --out eval/repro/rehearsal --seed 7` (20 s) |

## Not measured yet

| Claim we cannot make | What it needs |
|---|---|
| How often verified figures are wrong on companies the rules have not seen | The locked test in [test-protocol-v4](test-protocol-v4.md) |
| Any score on FinanceBench | The same; eligible filings have not been downloaded |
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
| Verified figures | branch `fact-verification`, [pull request 4](https://github.com/AnoopIbrampur/secrag/pull/4) |
| Public page | https://anoopibrampur.github.io/secrag/ |
| Raw answers and scores | [`eval/results`](../eval/results) |
