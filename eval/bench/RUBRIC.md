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

# Version 2: a second locked set

Built on 2026-12-28 by `build_v2.py`, because v1's locked split had been used and any further tuning
needs questions nobody has tuned on. v1, both splits, is now development data.

- **Same corpus and rules.** The same 42 filings, evidence rules and matcher as v1. The companies are
  therefore not new; only the questions are.
- **New facts.** Every figure is for a (company, line item) pair that v1 never asked about. No evidence
  row or prose passage is shared with v1.
- **New wording.** Templates were rewritten. Usually one uses the standard name of the line and one
  uses plain words.
- **166 questions:** 60 single figures, 30 company comparisons, 24 year comparisons, 6 with no year, 16 to
  refuse and 30 on prose. v1's test split had only 8 and 14 comparisons.
- **Refusals.** Mostly figures the companies do not disclose, because a change to search cannot affect a
  company that is refused by name before searching.
- **Prose rows** are drafted by the local model from one passage. A script keeps a draft only if its
  sentence occurs once in the filing, a second pass that sees the question and passage picks the same
  sentence, and the question copies no five-word run. The second pass is the same model and never
  disagreed, so it proves little; the script's checks dropped 42 drafts. These rows measure search
  only: with no independent judge available, prose answers are not scored.
- **Not read.** The generator prints counts, not questions. An early draft with another seed printed
  some gold values in error messages, so the seed was changed before freezing.

# Version 3: a locked set for the answer-fit checks

Built by `build_v3.py` for [test protocol 3](../../docs/test-protocol-v3.md). It measures one thing: what
`fit.py` changes when it is switched on.

- **Same corpus and evidence rules** as v1 and v2, so the companies are not new.
- **New facts.** No (company, line item) pair or evidence row is shared with v1 or v2, and most line items
  were never asked about.
- **140 questions:** 50 company comparisons, 45 year comparisons, 45 single figures. Weighted to
  comparisons because most wrong answers in v2 were comparisons. No prose, refusal or no-year questions:
  the checks can only turn an answer into a refusal.
- **Exact names.** Each question names its line item exactly, so the limit on repeating row labels does not
  apply. This makes search easier, so v3's overall accuracy must not be compared with v1 or v2.
- **Left out:** flows that are often negative, where "higher" can be read two ways, and names whose figure
  depends on the reader's definition (net income, equity, capital spending).
- **Wording.** The local model rewords each template without seeing the checks. A script keeps a rewording
  only if the item, companies, years and dates survive and the scope reads the same. `drafted_by` says which.
- **Not read** by whoever wrote the checks until the answers were scored. The generator prints counts.
- **Used once**, on 2026-12-29. It is now development data.
