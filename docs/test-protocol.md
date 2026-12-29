# Locked test protocol

Written before any test question was retrieved or answered. One test question (`test-num-037`) was seen
and reworded for clarity before the benchmark was frozen. The rest were not looked at while choosing settings.

- **Data:** `eval/bench/v1/test.jsonl`, 144 questions, hash in `eval/bench/v1/MANIFEST.json`. Five of
  its companies (KO, CAT, DIS, UNH, VZ) appear in no dev question.
- **Baseline:** the original parser, chunker, dense retrieval and prompt, on the same 42 filings.
- **Final:** preset `dense_filter`, the grounded answer pipeline, at the commit that adds this file.
- **Same for both:** `qwen3.5:9b`, temperature 0, seed 0, k=5, 12,288-token context.
- **Runs:** each system answers each question once. A question that fails with a provider error may be
  retried once and is reported. Nothing is changed after results are seen. Bugs found afterwards are
  reported, not fixed and rerun, unless a fresh test set is made.

## Primary measures
1. Answer accuracy over all 144 questions, errors counted as wrong. Paired difference with a 95%
   bootstrap interval and an exact McNemar test.
2. complete@5 over the answerable questions, paired in the same way.

Secondary: accuracy by question type, false refusals, abstention precision and recall, citation
support, faithfulness, latency, tokens. Also accuracy on companies never seen in dev against the rest.

## Scoring rules, fixed on dev
- Figures: match the XBRL gold value at printed precision, or a correct rounding to 3 or more
  significant digits. "$1.7 billion" for $1,659 million is therefore wrong, for both systems.
- Comparisons need both values and must not name the wrong winner.
- A question with no year is right only if the answer states the period it used.
- Refusals in the baseline's free text are detected by wording.
- Prose answers and faithfulness are judged by `gemini-2.5-flash`, blind to the system.

## How far to trust the judge
**Correctness of prose.** On all 19 dev answers the current prompt agreed with a separate
model-assisted comparison against the reference answers (15 right, 4 wrong). That is a small sample, not
independent, and not a human review.

**Faithfulness.** The first prompt was unusable: it often contradicted its own reasons. The second
passed everything. The current one quotes a source row for each statement. On 11 disputed answers it
caught 2 of 3 known errors with no false alarms, and missed an average balance presented as a year-end
balance. Faithfulness is therefore a supporting measure, not a headline.

**Amendment, 2026-12-26, 14:25 EST.** The first version of this file reported 18 of 19 agreement for
correctness. That was measured before the prompt was reordered to give reasons first, and the reordered
prompt was broken: it passed answers that said the information was missing. This was noticed on dev
while the test answers were still being generated, before any test answer had been read, scored or
judged. The prompt now states that a missing fact is a wrong answer, and was checked again as above.
No other rule changed.

## Changes made on dev after its first answer run
Three defects, each general: figures listed in the order of the years were tied to the wrong year; a
per-share column in a table "in millions" was read as millions; a question naming one filing searched
others too. First run: `eval/results/dev_run1/`. Accuracy without prose went from 0.768 to 0.804 (n=56).

**Amendment, 2026-12-28.** The 144 questions were read one by one, with the results above, to find out why
search misses evidence. They are development data from that date. No later score on them is a locked
score, and the results already published stay as they are. A new locked set, [v2](../eval/bench/RUBRIC.md), was
frozen before any change to search.
