# Answer-fit checks: test protocol

Written before the held-out answers or any v3 question were read. The change is one step after the
model: `src/secrag/fit.py` refuses an answer whose figures do not match what was asked. Search, prompt,
model and claim checks are the same, so every question is answered once and scored twice, with the step
off and on.

**Where it came from.** All 21 wrong answers in the [second locked test](results-v2.md) were read. The
model rarely invented a figure. It gave a real one for something else: a share count for equity, one of
two years, a quarter for a year. Rules were written on the v2 questions and v1's development questions.

## What it can and cannot do
It only turns answers into refusals, so "handled correctly" cannot rise. It is worth having if it removes
wrong answers and keeps right ones. It is not expected to catch close definitions, such as net income
with or without minority interests, which are about a third of the wrong answers.

## Step 1: held-out check on old questions
v1's 106 non-prose test questions, answered for the first time with the current search. The rules are
frozen before these are scored, and scored once. v1's 38 written-text answers, from the earlier search,
are replayed too: any refusal there is read and reported.

If more than 3% of the answerable questions lose a right answer, the change stops here.

## Step 2: new locked test (v3)
Decided on answerable, non-prose questions, with a paired 95% bootstrap interval:
1. **Net effect:** wrong answers removed minus right answers lost, as a share of questions. The interval
   must be above zero.
2. **Limit on harm:** right answers lost are at most 3% of questions.

Both must hold (`decide()` in `eval/bench/report_v3.py`), or the step is not shipped and the result is
reported anyway. A system that refuses at
random fails the first, and one that refuses everything fails the second.

Also reported: each check alone, results by question type, and refusals of unanswerable questions.

**The questions.** 140: 50 comparing two companies, 45 comparing two years and 45 single figures. None uses a
(company, line item) pair from v1 or v2, and most line items are new. The rules and the question templates
have the same author, so the local model rewords each question without seeing the rules, and a script checks
that the company, year and item survive. Generator: `eval/bench/build_v3.py`.

Questions name the line item exactly, often in the filing's own words, because loose wording ("how much does
it owe?") made some v2 errors arguable. That exempts v3 from the rubric's limit on repeating row labels, and
it makes the evidence easier to find. So v3 measures the effect of the checks, and its overall accuracy must
not be compared with v1 or v2.

**Scoring.** The scorer mistakes found by re-reading v2 are fixed for this test: a correct rounding to two
digits counts ($1.4 billion for $1,354 million), and "as of January 28, 2024" is read as that filer's fiscal
2023. Both steps use these rules. Published v1 and v2 scores keep theirs. Every answer the checks refuse is
then re-read, and corrections are listed next to the result, which keeps the original score.

## Limits known in advance
- A model wrote the rules and the questions. No person has reviewed either.
- Same 42 filings and 14 companies as before.
- Some answers scored as wrong are differences of definition or rounding. Refusing cannot bring wrong
  answers close to zero.
