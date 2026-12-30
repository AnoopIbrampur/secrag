# Checking what a question asks for

Each line of `tasks.jsonl` holds a question about annual reports. Use only this folder. Do not look anything up.

- A task with `rows` lists rows from one filing: where the row is, the table, the heading above the row and the row's label. The filing's
  company and year are in `filing`. A row in a note often covers one segment or one item. A question that names no part of the
  company asks about the whole company. Choose every row that the question asks for from this company and year, judging by ordinary meaning.
  - If the question needs two rows from this filing, as a percentage does, choose both.
  - If it could fairly mean either of two different rows, choose both. Do not settle it by guessing.
  - The same amount may be listed in several tables. Choose all rows that mean the same thing.
  - If no row fits, choose none.
- A task with `passage`: decide whether the passage answers the question.

Write `choices.jsonl` in this folder with one line per task: {"id": "...", "rows": [3, 17]} for a task with rows, and
{"id": "...", "answered": true} or false for a task with a passage.
