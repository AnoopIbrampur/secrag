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

Both must hold, or the step is not shipped and the result is reported anyway. A system that refuses at
random fails the first, and one that refuses everything fails the second.

Also reported: each check alone, results by question type, and refusals of unanswerable questions.

## Limits known in advance
- A model wrote the rules and the questions. No person has reviewed either.
- Same 42 filings and 14 companies as before.
- Some answers scored as wrong are differences of definition or rounding. Refusing cannot bring wrong
  answers close to zero.
