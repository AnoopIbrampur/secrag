# Reading text answers

Each line of `tasks.jsonl` holds a paragraph from a company's annual report, a question about it and an answer someone gave. Use only
this folder. The answer may draw on other parts of the same report, which you cannot see.

Give one verdict per task:
- `right`: the answer responds to the question, and everything the paragraph lets you check agrees with it. Extra detail that the
  paragraph neither supports nor contradicts is fine if the main point of the paragraph is there.
- `partly`: it responds, but leaves out the main point of the paragraph or mixes in something the question did not ask for.
- `wrong`: it contradicts the paragraph, is about something else, or does not answer the question.

Write `verdicts.jsonl` in this folder, one line per task: {"task": 1, "verdict": "right", "why": "a few words"}
