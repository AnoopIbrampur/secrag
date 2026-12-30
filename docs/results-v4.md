# Verified figures on companies the system had not seen: results

Rules, written and frozen first: [test protocol 4](test-protocol-v4.md). 33 annual reports from 11 companies that no rule was written on,
259 questions, three systems, one answer each. Raw answers, key and scores: [`eval/results/locked-v4`](../eval/results/locked-v4).

**The new system passed the rule set in advance and missed one of its two targets.** On 178 questions about reported figures it gave fewer wrong
answers and more right ones than the previous version (commit `7a0bfc4`). 7% of its answers were still wrong; the target was under 5%.

| 178 questions about reported figures | A: previous version | B: simple tag lookup | C: verified figures |
|---|---|---|---|
| Right | 125 (70%) | 84 (47%) | **146 (82%)** |
| Wrong | 19 | 91 | **11** |
| Not answered: refused, asked back, unfinished or timed out | 34 | 3 | 21 |
| **Wrong among answers given** | 13.2% [8.6, 19.7] | 52.0% [44.6, 59.3] | **7.0% [4.0, 12.1]** |
| Questions answered | 80.9% [74.5, 86.0] | 98.3% | 88.2% [82.6, 92.2] |

| Set in advance | Result | |
|---|---|---|
| Wrong answers, C minus A: 95% paired interval below zero | -4.5 points [-8.4, -1.1] | met |
| Right answers, C minus A: interval above -3 points | +11.8 points [+5.1, +18.5] | met |
| Target: at least 80% answered | 88.2% | met |
| Target: under 5% wrong among answers | 7.0% | **missed** |

B has the same tags as C. Having the tags is not enough: picking the right one is the hard part.

## Wrong answers with correct citations

**17 of A's 19 wrong answers state only figures that are printed in the passages they cite.** Checking the citation would pass all 17.

| Why it was wrong | A | C |
|---|---|---|
| A real figure from another line | 8 | 6 |
| The right digits without their unit, such as "$17" for $17 million | 5 | 3 |
| One side of a comparison missing or replaced | 3 | 0 |
| A figure for another date | 1 | 1 |
| Rounded wrongly | 1 | 0 |
| Fault in the answer key | 1 | 1 |

I sorted these by hand after scoring ([causes.json](../eval/results/locked-v4/causes.json)). Nobody else has checked the sorting.

## Does the label tell a reader what to trust?

| Label on C's answer | Wrong, of answers about reported figures | Wrong, of all but the written-text questions |
|---|---|---|
| Verified figures | 1 of 50 (2%) | 4 of 53 (8%) |
| Verified figures, interpreted question | 1 of 49 (2%) | 1 of 49 (2%) |
| Supported by the text | 9 of 58 (16%) | 14 of 75 (19%) |

An answer built from tags was wrong 2 times in 99. An answer the model read from text was wrong 9 times in 58. In practice the labels had shown no
such difference.

Part of the gap is that harder questions are left to the text. On the first 99 questions A was wrong in 6 of the 80 it answered, and on the other 58 in
9 of 53. So tags cut the mistakes on the first group from 6 to 2 while 19 more were answered, and changed nothing on the second.

"Verified" is still not a guarantee. It was wrong four times:
- **Goldman Sachs's deposits** were given as $44,855 million. The balance sheet says $433,013 million. The line is printed as "Deposits
  (includes $44,855 and $29,460 at fair value)", and the system took the figure in the brackets.
- **What Honeywell showed as "held for sale"** was answered with net sales.
- **Cisco's financing receivables** were given as the change over the year, from the cash flow statement.
- **Chevron's term debt** was answered with long-term debt alone, where the question could also mean short-term debt.

The last three were questions with two readings, where the right move was to ask.

**The first two are fixed in the current code. That does not change the scores, which belong to commit `2d1ceb6`.** A figure inside a row's name
no longer counts as that row's figure, and "held for sale" is no longer read as sales. Each has a regression test, and the 377 development and 615
practice questions give the same counts as before. On the locked questions, whose answers are now known, the two false answers no longer come from the
rules. Two refused percentages are now worked out, and both match the key. The model was not run again, so this says nothing about how often the current
code is wrong. The other two mistakes and the refusals of segment questions are not fixed.

## By kind of question

Right / wrong / not answered:

| | n | A | B | C |
|---|---|---|---|---|
| A line of a main statement | 58 | 48 / 4 / 6 | 29 / 28 / 1 | 51 / 4 / 3 |
| A line from the notes | 28 | 23 / 4 / 1 | 9 / 18 / 1 | 24 / 4 / 0 |
| Two companies | 38 | 27 / 7 / 4 | 20 / 17 / 1 | 29 / 1 / 8 |
| Two years | 39 | 27 / 3 / 9 | 26 / 13 / 0 | 31 / 1 / 7 |
| A percentage of a total | 15 | 0 / 1 / 14 | 0 / 15 / 0 | 11 / 1 / 3 |
| *Not in the main result:* one segment or region | 20 | 17 / 1 / 2 | 2 / 18 / 0 | **11 / 1 / 8** |
| Two fair readings (asking back counts as right) | 13 | 3 / 7 / 3 | 0 / 13 / 0 | 5 / 6 / 2 |
| No answer in the filings (refusing counts as right) | 25 | 24 / 1 / 0 | 18 / 7 / 0 | 24 / 1 / 0 |
| Written text, judged by a model | 23 | 19 / 2 / 2 | 0 / 20 / 3 | 19 / 2 / 2 |

For written text, "wrong" includes one answer each for A and C that the reader called partly right.

**What got worse.** C refused 6 questions about one segment or region that A got right. It finds the right figure, sees that it covers only part
of the company, and refuses, although part of the company was what the question asked about. In the main result C lost 9 right answers of A: 7
became refusals and 2 became wrong.

**Two comparisons were refused because the companies tag one printed name differently**: "Payments of long-term debt" at Honeywell and
Sherwin-Williams, and "Assets held for sale" at Chevron and Honeywell. The key counts both as answerable.

## By wording

| | n | Right, A and C | Wrong, A and C | Wrong, C minus A |
|---|---|---|---|---|
| Everyday words | 87 | 53, 67 | 13, 7 | -6.9 points [-13.8, -1.1] |
| Close to the printed label | 91 | 72, 79 | 6, 4 | -2.2 points [-6.6, +2.2] |

The protocol predicted the opposite, because practice had shown no gain in everyday words. Nothing was decided on these halves, so read them as a
description.

## Where the figure comes from

- 95 of C's 97 right answers from tags point to the exact cell the question was drawn from. The other 2 give the same figure from another
  place in the filing.
- The rules alone settled 35 questions: 29 right, 6 refused or asked back, none wrong. The company's own label settled 21 (1 wrong), and
  the model chose the line in 49 (1 wrong).

## Speed and cost

On the 183 questions A answered at full speed, on one laptop with a local 9B model:

| | Median | 95th percentile |
|---|---|---|
| A | 22.7 s | 45.1 s |
| B | 5 ms | 9 ms |
| C | 14.3 s | 53.4 s |

C ran on battery and A mostly on mains power, so this is a rough comparison. Over all 259 questions C made 340 model calls and A 243; C read
696,000 tokens and A 601,000. Neither used a paid service. C handled 30% of the questions without the model.

## Faults found afterwards

The scores above are the ones the frozen key gives. None was changed.
- **A timeout.** The laptop's lid was closed during A's run, and one question timed out ([details](test-protocol-v4.md)). Counted as right for A, the
  results are 19 wrong and 126 right, against 11 and 146. Counted as wrong, 20 and 125. The rule is met either way.
- **Two mistakes in the key.** Visa's 64 million repurchased shares carry a dollar unit in the key, so the correct answer of both A and C was
  scored wrong. Honeywell's first-quarter sales were listed as not in the filing, and they are: both systems gave the printed $8,925 million.
  Corrected, C has 10 wrong of 157 (6.4%) and A 18 of 144 (12.5%).

## Limits

- **No person has reviewed the questions, the key or the grading.** Language models worded the questions and checked them, and one judged
  the written-text answers. A [packet of 40 answers](../eval/results/locked-v4/review) is ready for reviewers.
- The figures come from 10 of the 11 companies. IBM prints its statements in a separate exhibit.
- 21 of 280 questions were dropped before the freeze because a second reader could not tell which line was meant. They are the hard ones.
- All 11 are large US companies with careful tagging. One local model was used.
- The person who wrote the rules also wrote the protocol and the sampler.
- This set is now used up. Any later change to the system needs new questions.

## Repeat it

```bash
python -m eval.heldout.score --key eval/results/locked-v4/key.jsonl --answers eval/results/locked-v4/{passages,tags,facts}.jsonl
```

Company names are read from the filings, so run it in a checkout that holds the 33 held-out ones (`eval/heldout/build.py`). The breakdowns come from
`python -m eval.heldout.report --dir eval/results/locked-v4`.
