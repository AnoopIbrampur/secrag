# Verified facts: test protocol (draft, not yet frozen)

Frozen when the question file and its hash are committed. Nothing below changes after that. Each system
answers each question once. The code is committed first.

**Question.** Does reading reported figures from their tags give fewer wrong answers than searching passages,
without answering much less?

## Systems
All use the same filings, questions and local model (`qwen3.5:9b`, temperature 0, seed 0).
- **A, passages:** the released system, commit `7a0bfc4`, run from its own checkout. Only the filing data is swapped.
- **B, simple tag lookup:** the tagged fact whose name and row label share the most words with the question, for
  the company and year named. No metric list, no model, no refusal except when no word matches.
- **C, verified facts:** this branch.

## Set 1: held-out companies (decides)
**Companies.** Fixed by the rule in `eval/heldout/companies.json`: Dow 30 members in neither our corpus nor
FinanceBench. That gives 11 companies and 33 filings, none opened while the resolver was written.

**Gold answers** come from printed tables, read by `eval/heldout/rows.py`: caption, row label, column heading,
printed cell. It never reads tags, so the gold does not share the source that C and B read.

**Question writing.** Rows are drawn by a seeded script. A writer who has not seen the resolver, the metric list
or their names gets the company, caption, row label and year, and no value. A second reader gets each question
with the row labels of that filing and says which rows answer it. A question whose reader does not pick the
drawn row alone is dropped, or moved to the ambiguous group if two rows fit and their values differ. Every
dropped question is listed. Writer and reader are language models. No person has reviewed the set.

| Group | n | Expected |
|---|---|---|
| Line item on a primary statement, half in everyday wording | 60 | the figure |
| Whole-company line in a note | 30 | the figure |
| Two companies, same line | 40 | both figures and the right order |
| Two years, same line | 40 | both figures and the right direction |
| Calculation from two statement lines | 15 | the result |
| Segment, product or region | 20 | that part's figure, or a refusal |
| Fits two printed lines with different values | 15 | says so |
| Not answerable: line not reported, year or company not covered, a quarter, a forecast | 25 | refusal |
| Text | 25 | supported statement |

The first five groups (185) are the **supported numeric questions**.

**Scoring.** The published v3 rules of `eval/bench/score_answers.py`, applied to the text each system returns, so
no system is scored on its own structure. A correct rounding counts. An answer is
*wrong* if it is given and a needed figure, order, direction or sign is not right. "Which did you mean?" is not
an answer, even when the right figure is among those shown; those cases are counted separately.

**Primary measures**, on supported numeric questions:
1. Wrong answers as a share of answers given (selective risk).
2. Share of questions answered (coverage).

**C replaces A only if** the paired 95% bootstrap interval for wrong answers (C minus A, per question) is below
zero, and the interval for right answers (C minus A) stays above -3 points.

**Targets, not promises:** under 5% wrong among answered, at least 80% answered. The interval is reported with
the point value, and "under 5%" is claimed only if the upper bound is under 5%.

**Also reported:** every group, wrong answers by cause, exact cell identity for B and C (same filing, printed
figure and row label as the gold row), citation support for A, right and wrong refusals, latency (p50, p95), tokens, model calls.

## Set 2: FinanceBench public sample (outside labels)
The 150 public questions and answers (Patronus AI, CC BY-NC 4.0). The repository holds their IDs, hashes and our
outputs, not their text.

**Eligible, decided from metadata and tags only:** the document is a 10-K, the original filing is on EDGAR, and
its main document carries at least 200 inline tags. Older filings and 10-Q, 8-K and earnings documents are
unsupported. The funnel from 150 is published, and results are given over both the eligible questions and all 150.

FinanceBench's "metrics-generated" questions have numeric answers and are scored by the same scorer. The others
need judgement: a reader who does not know which system wrote an answer compares it with the published answer by a
written rubric. That reader is a language model, which is stated beside the numbers.

Set 2 does not decide whether C ships. It is run once, after set 1.

## Limits known in advance
- The author of the resolver also wrote this protocol and the sampling script.
- Large, well-tagged US companies only. Smaller filers tag less consistently.
- "Two years" and "two companies" pair lines with the same printed label or an agreed equivalent. Lines that companies name
  differently are under-represented.
- Local model only.
