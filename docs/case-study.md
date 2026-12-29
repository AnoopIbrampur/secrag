# Case study: finding the right number in the wrong filing

## The problem
Ask for "Amazon's total assets in 2023" over a set of annual reports and almost every filing has a row that
looks right. The first version of this project searched six filings and reported 0.91 section-level retrieval.

An audit showed that number meant little. 83% of JPMorgan's passages carried one section label, and
JPMorgan was 12 of 17 questions. Random passages from the right company scored 0.83. Table cells had
also been split onto separate lines, away from their labels, years and units. See [baseline](baseline/README.md).

## Measure first
- 42 filings, 14 companies, three fiscal years each, pinned by hash.
- 220 questions, frozen before scoring: 76 for development, 144 locked. Figures are checked against the
  filings' XBRL tags. Labels point at evidence text, not at passage IDs, so any parser can be scored.
- The original system was run on the same filings, questions and language model, so the comparison
  measures the method and not the corpus or the model.

On this benchmark, half of the passages the original system retrieved came from the wrong filing.

## What changed, and why
| Evidence | Change |
|---|---|
| Half of the passages came from the wrong filing | Read company and year from the question; search only those filings |
| Clean tables from different filings look identical | Put company, year and section at the top of every passage |
| Table values had lost their labels and units | Parser that keeps each row with its column headings |
| Answers cited passages without support | The model returns claims with citations; code checks figure, year and company, and drops failures |
| Missing companies were discovered by the model, slowly | Refuse before searching, in about a tenth of a second |

Changes were tested one at a time on development questions, and shipped only if the paired interval
excluded zero. Fusion, reranking, query rewriting and per-company splitting did not pass. One conflict is on record: a
looser rule written after the first results would have shipped keyword fusion. The earlier rule won.

## First result
The locked split was run once: **35.4% to 66.7%** of 144 questions handled correctly (+31 points, 95% interval
22 to 40). That counts correct refusals. On the 114 answerable questions alone it went from **23.7% to 57.9%**.
Development had shown 72.4%, so the locked result is lower, which is what a locked split is for.
All measures: [results](results.md).

![Correct questions by type, original against December version](results.png)

| Evidence in the top 5? | Correct | Refused | Wrong |
|---|---|---|---|
| Yes (63) | 60 | 0 | 3 |
| No (51) | 6 | 35 | 10 |

## Two failures worth studying
**A true figure, the wrong question.** Asked what Walmart still owed suppliers, the system reported
supplier-financing amounts from passage 4. The balance-sheet row was in passage 1. The claim check passed
it, because the figures were in the cited passage. Checking support is not checking meaning.

**A confident wrong winner.** Asked whether Coca-Cola or Verizon had the larger operating income, the system
compared Coca-Cola's total with one Verizon segment ($2,066 million; the company total is $22,877
million) and named Coca-Cola. Search never found Verizon's total. Both sides had a cited figure, so nothing stopped it.

## The evaluation had bugs too
- Figures listed in the order of the years were matched to the wrong year, which rejected right answers and passed a
  wrong one. Found by reading development failures.
- The faithfulness judge contradicted its own reasons, so it now quotes a source row for each statement.
- A prompt edit made the correctness judge accept "the filings do not say". It was caught by comparing
  verdicts with the reference answers, before any locked answer was graded, and is [recorded in the protocol](test-protocol.md).

## Second round: the passage was there, ranked too low
Search caused nearly all the remaining failures, so I read its misses. Every needed passage was in the index.
Asked for "total current liabilities", the search put the balance sheet somewhere between rank 18 and 35, because one vector for a
whole passage blurs the single row that matters.

Two ideas had each failed alone. Comparing the question with single rows scored 0.30, against 0.58 for whole
passages. Removing the company and year from the question had been rejected in round 2. The first failed because of
what the second fixes: the question names a company and a year, and no row contains either. Together they scored
0.79, and 0.85 once a comparison got five passages from each filing.

Those are development numbers. The first locked set was used up, so 166 new questions were written and frozen, on
company and line item pairs the first set never asked about. The rule for shipping was fixed before the run.

**Second locked test, run once: 50% to 79%** of 136 questions handled correctly, with all the evidence reaching
the model on 81% instead of 47%. Company comparisons went from 3 of 30 to 22 of 30. All measures:
[results](results-v2.md).

**Then I checked the scorer.** A re-read of all 194 answers disagreed with it on 7, and its mistakes favoured the new
system. Corrected, the gain is 25 points, not 29 (52% to 77%). Both figures are published.

One more fault turned up on the way. The claim check read the 28 in "Jan 28, 2024" as an unsupported figure and
threw out a correct answer. It was fixed for both systems before the test.

## Third round: true figures, wrong question
On the 28 questions where search missed something, the new search led to 16 wrong answers and 7 refusals. I
read every wrong answer. The model almost never invents a figure. It gives a real one for something nearby: one
segment, total debt for long-term debt, one of two years.

So I added a check in code, after the claims are matched to their passages: do the figures cover what was asked?
The right kind of amount, for the whole company and year, for every company and year named. On saved answers it
stopped 19 of 60 wrong ones and lost none of 207 right ones, but those were the answers I built it from.

**The first fair test was a warning.** On fresh answers to 76 questions from the first test, it stopped 1 wrong
answer of 8. It lost no right ones, so the plan went on unchanged to a new locked set of 140 questions.

**Third locked test, run once.** It stopped 9 of 26 answers scored wrong and lost 1 of 106 right ones. That met the
rule fixed in advance, so the check ships. Then I read what it had stopped. All 9 were missing a figure, and 5
said so themselves. One named the wrong company. Two named the right one, and had those counted as right, the
check would have failed its test. No answer with a wrong figure was stopped. The rule was met, but the problem
I set out to fix is mostly still there ([results](results-v3.md)).

The one right answer it lost cites a parent-company-only statement that happens to show the group's figure. The
check refuses figures from those statements, so it did what it was built to do.

**The refusal had a fault too.** The page showed the model's own sentences as the closest thing found, and one of them
was the false conclusion. Now only plain figures are shown, never a comparison made from half of them.

## Next
1. Fix the claim check. In 2 of the 9 stopped answers the model had written the right figure and the claim check
   removed it, because of a unit or because a 2024 figure came from the 2025 filing.
2. When a figure is missing, search that filing again before refusing. Six of the 9 lacked a passage that is in
   the index.
3. Require the same measure on both sides of a comparison. Of the 16 wrong answers that remain, 10 are company
   comparisons, usually with a similar line for one company.
4. Have a person review a sample of the questions, labels and verdicts.

Any change needs a **new** locked set. All three have been used.
