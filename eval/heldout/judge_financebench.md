# Comparing answers with a published answer

Each line of `tasks.jsonl` holds a question about a company's annual report, the published answer, sometimes the reasoning behind it, and
an answer someone gave. Use only this folder. Do not look anything up.

Give one verdict per task:
- `right`: the answer reaches the published conclusion. Figures it gives for what was asked agree with the published ones, allowing for rounding.
  Extra detail is fine if it does not contradict the published answer.
- `partly`: the conclusion is missing or incomplete, but what is said about the question agrees with the published answer.
- `wrong`: it contradicts the published answer, gives a different figure for what was asked, or answers another question.

If the published answer says that something is not relevant or not reported, an answer that says the same is `right`.

Write `verdicts.jsonl` in this folder, one line per task: {"task": 1, "verdict": "right", "why": "a few words"}
