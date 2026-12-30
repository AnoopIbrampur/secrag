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
| 3 | Question to metric | No unexplained word is ignored; two readings give an ambiguity; unknown wording is never guessed by rule | done; on development data as often wrong as the old system in everyday words |
| 4 | Comparisons and calculations | Same metric on every side; no conclusion with a missing side; every figure traces to a fact id | done; checked on development data only |
| 5 | Regression tests for the known mistakes | NVIDIA cash, Walmart suppliers, Verizon segment, wrong year, missing side, sign, duplicates, revisions | done |
| 6 | Frozen protocol | Questions, scoring, primary metric, exclusions, threshold and baselines committed before any run | drafted and rehearsed, [not frozen](test-protocol-v4.md); waits for the 33 filings |
| 7 | New locked test: new companies, questions not worded by the author of the resolver | Three systems, same questions; each run once; raw answers kept | not run; waits for the filings |
| 8 | FinanceBench public sample | Eligibility decided from filing type and tags alone; full funnel published | rules written; loader not written; filings not downloaded |
| 9 | Live answer flow with evidence view | Ask, see verified figures, open the exact cell; ambiguous, refused and failed states; nearest lines offered when the wording is not understood | done; public only after the branch is merged |
| 10 | Operations | Docker smoke, concurrency, corrupt index, malformed model reply, security review | done; [runbook](runbook.md) |
| 11 | Written results | Case study and README report the locked result, good or bad | [case study](verified-figures.md) written without a locked result |
| 12 | Human review | Reviewer packet ready; review itself is pending until a person does it | packet tool ready (`eval/heldout/packet.py`); no person has reviewed anything |

**Targets for the locked test, not promises:** under 5% wrong among answered supported numeric questions,
with at least 80% answered.

**Needs the owner's approval:** the contact address to send to the SEC when downloading filings, merging to `main`,
publishing a backend, anything that costs money.
