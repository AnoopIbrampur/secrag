# Writing questions about annual reports

Each line of `briefs.jsonl` describes one or two rows of a table in a company's annual report, or one paragraph. Write one
question for each brief, in English, as someone reading about the company might ask it. Use only this folder. Do not look
anything up and do not guess any figure.

Rules for every question:
- Name the company, or both companies, as people usually call them, and the fiscal year or years, such as "fiscal 2024".
- The question must be answerable on its own by someone who cannot see the brief. If the row's label is unclear by itself, use the
  heading or the table's subject to say what is meant.
- Ask for exactly the row in the brief and nothing broader or narrower.

By `group`:
- `statement`, `note`, `part`: ask for that figure.
- `companies`: ask which of the two companies had the higher figure that year.
- `years`: ask how the figure changed between the two years.
- `calculation`: ask for the percentage named in `line`.
- `ambiguous`: ask for the figure using only the words in `words`, the company and the year. Do not say which of the two rows is meant.
- `text`: ask something that the paragraph in `passage` answers in its words, not about a figure.

In every group, `style` "everyday" means: do not copy the label, say it the way a person would. With `style` "plain" or none, stay
close to the label.

Vary how the questions are phrased. Write `questions.jsonl` in this folder with one line per brief: {"id": "...", "question": "..."}
