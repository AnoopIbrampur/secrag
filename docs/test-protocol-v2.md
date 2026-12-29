# Locked test protocol, version 2

Written after round 3 of the [search experiments](ablations.md) and before any v2 question was searched or
answered. v2 is a new locked set: [how it was built](../eval/bench/RUBRIC.md).

- **Previous:** the system as published on 2026-12-26. Search preset `dense_filter`, five passages.
- **New:** search preset `units`. Passages are ranked by their best row or sentence, with company and
  period words removed from the question. A comparison gets five passages from each filing it needs.
- **Same for both:** filings, passages, question scope, prompt, claim checks, `qwen3.5:9b`, temperature 0,
  seed 0, 12,288-token context.
- **One fix, applied to both:** the claim check read the day in a date such as "Jan 28, 2024" as an
  unsupported figure and rejected a correct answer. Found on a v1 question before v2 was run. So
  "previous" is the published system with this fix. It changes no published v1 score.
- **Runs:** once each. A question that fails with a provider error may be retried once and is reported.
  Nothing is changed after results are seen.

## Primary measures
1. **Search:** the share of answerable questions where every needed passage was given to the model
   (`complete_sent`). Paired difference with a 95% bootstrap interval.
2. **Answers:** the share of questions handled correctly, on every row except prose, errors counted as
   wrong. Paired difference with a 95% bootstrap interval and an exact McNemar test.

Secondary: both by question type; wrong refusals; refusals of questions the filings do not answer.

## Decision, fixed now
The new search ships if measure 1 improves with an interval above zero and measure 2 is not lower.
If measure 1 fails, the previous search stays and the result is reported anyway.

## Limits known in advance
- The companies are the same 14 as in v1. This shows the change holds for new questions, not for new
  companies.
- Prose answers are not scored: there is no independent judge for this run. Prose counts in measure 1 only.
- The new search sends more passages for comparisons, five per filing against five in all. That is part
  of the change, and results by type show it.
- The number of passages was kept at five. Ten found more evidence in development, but was not tested
  with answers.
- Times are not compared: the laptop was on battery in low power mode for some runs.
