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

## Result
The locked split was run once: **35.4% to 66.7%** of 144 questions handled correctly (+31 points, 95% interval
22 to 40). That counts correct refusals. On the 114 answerable questions alone it went from **23.7% to 57.9%**.
Development had shown 72.4%, so the locked result is lower, which is what a locked split is for.
All measures: [results](results.md).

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

## Next
1. Search separately for each company in a comparison and require the same measure on both sides.
2. Raise evidence recall, which causes nearly all remaining failures. Routing figures and prose to
   different searches looked promising on development data and needs new questions to test.
3. Have a person review a sample of the questions and labels.

Any of these needs a **new** locked split. This one has been used.
