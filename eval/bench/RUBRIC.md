# Benchmark rubric (v1)

## Row format
```
id            dev-num-012 / test-prose-004 (stable, never reused)
split         dev | test
type          numeric | prose | compare_years | compare_companies | ambiguous_company |
              ambiguous_period | unanswerable
tags          near_miss, knowledge_trap, table, risk_factor, business, ...
question
tickers, fiscal_years
expected      answered | abstained | needs_clarification
gold_answer   short text
gold_values   [{value, unit, scale_note, ticker, fiscal_year, concept}]   numeric rows only
evidence      [[{accession, filing_id, item, label?, value?, quote?}, ...], ...]
verification  {method, checks[], human_reviewed: false}
drafted_by    template | model
```
`evidence` is a list of groups. Any passage in a group satisfies it; every group is needed.

## Quotas (minimum)

| type | dev | test |
|---|---|---|
| numeric | 24 | 45 |
| prose | 16 | 32 |
| compare_years + compare_companies | 10 | 20 |
| ambiguous_company + ambiguous_period | 6 | 12 |
| unanswerable | 12 | 24 |
| **total** | **68** | **133** |

No company above 12% of a split. At least a third of numeric rows are `near_miss`: the same row label
exists with different values in another year of the same company, and the question names one year.

## Where labels come from
- **Numeric and comparison:** undimensioned iXBRL facts. The gold value is the tagged fact after
  scale and sign. A script confirms the displayed value and row label exist in the filing. Every
  other filing in the corpus that prints the same concept, period and value joins the evidence group.
- **Prose:** a model drafts a question from one passage, with a verbatim quote. A script confirms the
  quote is in that filing exactly once (after normalization). A second model pass, which sees only
  the question and the filing passage and not the gold answer, answers it; disagreements are dropped.
- **Ambiguous, unanswerable:** written from templates and checked against the manifest. Unanswerable
  covers: company not indexed, year not indexed, and a figure the company does not disclose in the
  indexed filing (confirmed by searching the text for the topic).

## Prose question rules
Name the company and fiscal year. Do not copy the passage's distinctive wording: a question that
repeats rare words rewards lexical search. Ask something a reader would want to know. One answer.

## Split rules
KO, CAT, DIS, UNH and VZ appear only in test. For the other companies, no (ticker, concept, period)
and no quoted passage appears in both splits. The random seed is fixed. The manifest stores sha256 of
both files and is committed before any retrieval experiment.

## Relevance matching
Text is lowercased and reduced to letters and digits. A chunk satisfies a quote if it contains at
least 60% of it as one contiguous run. It satisfies a table fact if the value occurs within 200
normalized characters after the row label. Chunks must come from the evidence filing.

## What this does not establish
No row has been reviewed by a person. Rows say how they were checked. Prose rows depend on model
judgment on both sides and deserve human review first.
