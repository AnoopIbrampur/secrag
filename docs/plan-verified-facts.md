# Plan: verified facts

Working checklist for the `fact-verification` branch. The starting point, with measured failures, is in
[baseline-facts.md](baseline-facts.md).

**Question.** How can an AI system tell a correct answer from a real, accurately cited number that answers
a different question?

**Approach.** Companies tag nearly every figure in a 10-K with a concept, a period and the part of the
business it covers. For questions about reported figures, code reads those tags and does the arithmetic.
A language model may only choose which listed metric the wording means. It never sees or writes a figure.
Questions about text still use passage search, and their answers are labelled as text-supported.

| # | Work | Done when | State |
|---|---|---|---|
| 1 | Baseline: failures by cause, hashes, latency | Every wrong v2/v3 answer has a cause; old results untouched | done |
| 2 | Normalized fact store | Built from filings only; each fact has company, concept, period, unit, scope, sign, precision and a link to its cell; damage and staleness detected | done |
| 3 | Question to metric | No unexplained word is ignored; two readings give an ambiguity; unknown wording is never guessed by rule | done, under review |
| 4 | Comparisons and calculations | Same metric on every side; no conclusion with a missing side; every figure traces to a fact id | done, under review |
| 5 | Regression tests for the known mistakes | NVIDIA cash, Walmart suppliers, Verizon segment, wrong year, missing side, sign, duplicates, revisions | done |
| 6 | Frozen protocol | Questions, scoring, primary metric, exclusions, threshold and baselines committed before any run | next |
| 7 | New locked test: new companies, questions not worded by the author of the resolver | Three systems, same questions; each run once; raw answers kept | |
| 8 | FinanceBench public sample | Eligibility decided from filing type and tags alone; full funnel published | |
| 9 | Live answer flow with evidence view | Ask, see verified figures, open the exact cell; ambiguous, refused and failed states | |
| 10 | Operations | Docker smoke, concurrency, corrupt index, malformed model reply, security review | |
| 11 | Written results | Case study and README report the locked result, good or bad | |
| 12 | Human review | Reviewer packet ready; review itself is pending until a person does it | |

**Targets for the locked test, not promises:** under 5% wrong among answered supported numeric questions,
with at least 80% answered.

**Needs the owner's approval:** merging to `main`, publishing a backend, anything that costs money.
