# FinanceBench public sample: our outputs

Questions and answers are by Patronus AI, [FinanceBench](https://github.com/patronus-ai/financebench), licensed CC BY-NC 4.0. Their text is not in this
repository. The files here hold question IDs, a hash of each question, and what our three systems answered.

- `passages.jsonl`, `tags.jsonl`, `facts.jsonl`: one line per question, with the outcome under the frozen rule
- `results.json`: the scores. `after_the_run` is a correction made afterwards, explained in [docs/results-financebench.md](../../../docs/results-financebench.md)
