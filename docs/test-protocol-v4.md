# Verified facts: test protocol

Frozen in two steps. Each system answers each question once. **Both sets have been run: [set 1](results-v4.md), [set 2](results-financebench.md).**

1. **Before the first held-out filing is downloaded:** this protocol, the code of all three systems, the sampler and the
   scorer are committed, and the commit is written here. **Done on 30 December 2026: commit `2d1ceb6`.** System C is that commit.
2. **Before any system runs:** the questions, the key and their hashes are committed. **Done on 30 December 2026:**
   [`eval/results/locked-v4`](../eval/results/locked-v4), 259 questions. The commit that adds this line is the freeze.

Between the two steps only reading a filing may be repaired, such as a table or tag that the parser cannot handle. Each repair is
listed. The rules, the metric list, the sampler and the scorer may not change. After step 2 nothing changes.

**Repairs made between the steps.** All are in how the answer key finds tables (`eval/heldout/rows.py`). No system was changed, no question had been
worded, and the 9,944 rows read from the 42 old filings are the same before and after.
1. Honeywell and Chevron print their statements outside Item 8, which only points to them. They gave no rows. When Item 8 has fewer than 10
   tables, reading now starts at the first full statement.
2. Amgen prints a date line under each statement's title and Chevron prints the title as plain text, so their statements were not recognised. The
   three short lines above a table now count as its title.
3. IBM's 10-K holds no financial statements; it refers to an exhibit. Nothing was repaired. IBM stays among the filings and gets no question about a
   figure, so the figures come from **10 companies and 30 filings**.

**Question.** Does reading reported figures from their tags give fewer wrong answers than searching passages,
without answering much less?

## Systems
All use the same filings, questions and local model (`qwen3.5:9b`, temperature 0, seed 0).
- **A, passages:** the released system, commit `7a0bfc4`, run from its own checkout. Only the data is swapped: the filings, their
  list, and the names people use for each company (`eval/heldout/aliases.json`). A and C get the same names.
- **B, simple tag lookup:** the tagged fact whose name and row label share the most words with the question, for
  the company and year named. No metric list, no model, no refusal except when no word matches.
- **C, verified facts:** this branch.

`eval/heldout/build.py` makes a checkout per system with only the held-out filings in it, and stops if either one fails to
recognise a company's name. The names were added before the freeze. Without them both systems answered "No filing is
indexed for Visa", since names are listed by hand for each company.

## Set 1: held-out companies (decides)
**Companies.** Fixed by the rule in `eval/heldout/companies.json`: Dow 30 members in neither our corpus nor
FinanceBench. That gives 11 companies and 33 filings, none opened while the resolver was written.

**Gold answers** come from printed tables, read by `eval/heldout/rows.py`: caption, row label, column heading,
printed cell. It never reads tags, so the gold does not share the source that C and B read. Rules settled on the
old companies before any held-out filing was opened:
- A date column is read as the fiscal year the company gives it. If only the caption hints that columns are dates,
  the row is not used.
- Brackets around a cost or a payment are layout, so the line is scored on its size. A line that can go either way
  (income, net cash, "gain (loss)") keeps its sign, and the answer must state it in figures or in words.
- A label the filing prints with two different values for the year is not drawn, because the question would have two
  right answers. For a statement line this looks at the statements, for a note line at the whole filing, and for a
  part at the rows under the same heading.
- Rows that the printed table alone cannot settle are not drawn. The last three rules were added after reading practice answers
  that the scorer had marked wrong, so part of the improvement in the rehearsal comes from them and not from a better system.
  Counts are for the 42 old filings (`python -m eval.heldout.sample --root . --rules`); those of the new filings will be published.

| Not drawn | Statement rows | Note rows |
|---|---|---|
| Can be drawn | 2,110 | 5,383 |
| Bare or structural label ("Other", "Total", "Balance at") | 123 | 908 |
| Label under 4 or over 110 characters, or no figure | 37 | 215 |
| Parent-company table | 0 | 148 |
| No scale given, or a small decimal that may be per share | 0 | 261 |
| Bracket on a change or a tax line | 178 | 251 |
| A number of shares, including dilutive share equivalents | 59 | 186 |
| Bracket on an income line that may be layout, such as interest income deducted from expenses | 23 | 62 |

  In the comparison groups, a line in brackets is used only if it is a total that keeps its sign or a plain cost. A smaller
  loss is both a fall and a rise. This removes 96 of 1,122 company pairs and 159 of 1,656 year pairs.

**Question writing.** Rows are drawn by a seeded script (`eval/heldout/sample.py`, seed 20261229). No list of known lines is used:
- **Two years:** any statement line that a company prints under the same label in both years.
- **Two companies:** any statement line that both print under the same label in the same year. Each label is used once before
  any is used again.
- **Calculation:** any balance-sheet line as a percentage of total assets.

An earlier draft took these three groups from 15 line names written by the author of the rules. All 15 were names the rules
knew, so the groups could not have shown a misreading. The rehearsal below shows what the change revealed.

`eval/heldout/wording.py` prepares each step and applies the reader's choices. A writer who has not seen the resolver, the metric list
or their names gets the company, caption, row label and year, and no value. A second reader gets each question with the row labels of that filing and says which rows answer it. A question
whose reader does not pick the drawn row alone is dropped and listed. Dropped questions are not replaced, and the n of each group
is what is left. Writer and reader are language models in fresh sessions that receive only their own file. No person has
reviewed the set.

- **Ambiguous** questions use only the words that two lines of one statement share, such as "lease liabilities" where
  the balance sheet prints a current and a long-term line. The reader must pick both lines or the question is dropped.
- **Unanswerable** questions are written by the script, five of each kind: a year before the filings, a company that is
  not collected, a quarter, a forecast, and a line whose name appears in no table of the filing.
- **Text** questions are written from one paragraph of the business, risk or management discussion section.

| Group | n | Expected |
|---|---|---|
| Line item on a primary statement | 60 | the figure |
| Line in a note | 30 | the figure |
| Two companies, same line | 40 | both figures and the right order |
| Two years, same line | 40 | both figures and the right direction |
| Calculation from two statement lines | 15 | the result |
| Segment, product or region | 20 | that part's figure, or a refusal |
| Fits two printed lines with different values | 15 | says so |
| Not answerable: line not reported, year or company not covered, a quarter, a forecast | 25 | refusal |
| Text | 25 | supported statement |

Left after drawing and the second reader: 58 statement lines, 28 note lines, 38 company pairs, 39 year pairs, 15 calculations (**178 supported numeric
questions**), 20 parts, 13 with two readings, 25 not answerable, 23 on text. The reader dropped 7 of the 185 supported ones. Two text questions could not
be drawn, because Honeywell's filing does not label its sections.

The first five groups (185) are the **supported numeric questions**. In each of them, and in the segment group, half are asked in
everyday words and half close to the printed label. Results are also given for each half.

**Scoring.** The published v3 rules of `eval/bench/score_answers.py`, applied to the text each system returns, so
no system is scored on its own structure. A correct rounding counts. An answer is
*wrong* if it is given and a needed figure, order, direction or sign is not right. An error or a timeout is not an answer and is not
repeated. If the model server itself is down, the run is resumed and the gap is noted. "Which did you mean?" is not
an answer, even when the right figure is among those shown; those cases are counted separately.

Seven scoring rules were added after the practice runs below, before any held-out filing was opened. They apply to every system:
- For two years or two companies, the size of the gap with the right direction is a right answer ("fell by $54 million").
- "Compared to" and "versus" are read like "than", and a full stop in "Inc." does not end a sentence.
- For a question with two readings, giving both figures is as good as asking which was meant.
- For two years, the right direction with the right change, in money or in percent, is enough. "It was up by $1,917 million" needs no
  more figures. It does not count if the answer also gives a figure for those years that is neither one asked for.
- An answer with both parts of a percentage right and no percentage is *unfinished*. It counts as not answered, and not as wrong.
- "Consumed" or "spent" states an outflow as well as "used" does, and "lost" a loss.
- The direction check knows the names of the held-out companies. Without them it let a reversed comparison pass.

**Primary measures**, on supported numeric questions:
1. Wrong answers as a share of answers given (selective risk).
2. Share of questions answered (coverage).

**C replaces A only if** the paired 95% bootstrap interval for wrong answers (C minus A, per question) is below
zero, and the interval for right answers (C minus A) stays above -3 points.

**Targets, not promises:** under 5% wrong among answered, at least 80% answered. The interval is reported with
the point value, and "under 5%" is claimed only if the upper bound of the 95% Wilson interval is under 5%. With about
150 answers that allows about 2 wrong ones.

**Text answers** are read by a language model that sees the paragraph and the answer, not the system's name, and says
whether each statement is supported. They do not count in the primary measures.

**By label shown.** Every answer from C carries a label: *verified figures*, *verified figures, interpreted question* or
*supported by the text*. The wrong share and the number of answers are reported for each. This is the direct test of the
research question: a label is only useful if answers called verified are wrong less often than the others.

**Same name, different measure.** The key takes a printed label at its word. When two companies print one name for measures they
tag differently, C declines to compare them. That counts against its coverage, and such cases are listed.

**Also reported:** C's wrong share separately for metrics chosen by rule, by the company's own label and by the model;
every group, wrong answers by cause, exact cell identity for B and C (same filing, printed
figure and row label as the gold row), citation support for A, right and wrong refusals, latency (p50, p95), tokens, model calls.

**The run was interrupted. Written down before anything was scored.** B and C finished at 02:09 on 30 December, one minute before the laptop's
lid was closed. A was still running. It carried on in the short spells when the laptop woke, and at full speed from 11:35. This has two effects:
- **One timeout.** `h1-note-010` ran out of its 120 seconds while the laptop was awake for only 70 of them. By the rule above it stays a question A did not
  answer, and it is not asked again. The main result is also given with that question counted as right and as wrong for A.
- **A's response times.** Times before 11:35 include sleep and another program using the same model, so A's times are given only for the questions it
  answered after that. C ran on battery and A's timed part mostly on mains power, so the two are a rough comparison.

While looking into this I saw two of A's answers. No code, question or key changed after that.

## Set 2: FinanceBench public sample (outside labels)
The 150 public questions and answers (Patronus AI, CC BY-NC 4.0). The repository holds their IDs, hashes and our
outputs, not their text.

**Eligible, decided from metadata and tags only:** the document is a 10-K, the original filing is on EDGAR, and
its main document carries at least 200 inline tags. Older filings and 10-Q, 8-K and earnings documents are
unsupported. The funnel from 150 is published, and results are given over both the eligible questions and all 150.

FinanceBench's "metrics-generated" questions have numeric answers and are scored by the same scorer. The others
need judgement: a reader who does not know which system wrote an answer compares it with the published answer by a
written rubric. That reader is a language model, which is stated beside the numbers.

`eval/heldout/financebench.py` holds the loader and the scoring, committed before the sample was downloaded. The filing used is the original 10-K whose own
fiscal year is the one FinanceBench names, filed before its paper came out on 20 November 2023. (The date was added after the filings were matched and before
any question was read: Ulta Beauty had been matched to a filing from 2024.) A numeric answer is right if it agrees to within one unit of the last digit printed. FinanceBench asks for many
ratios that neither system computes, so many refusals are expected. Reader's rubric: `eval/heldout/judge_financebench.md`.

**Funnel, fixed before any question was read:** 150 questions; 38 are about a 10-Q, 8-K or earnings release; 22 about a 10-K without inline tags (2015 to 2019);
**90 can be used**, from 44 filings of 30 companies. None of the 44 filings was used in development, but 7 of the companies were, in later years. Results are
also given without them.

Set 2 does not decide whether C ships. It is run once, after set 1.

## Rehearsal
The procedure was run on the 14 old companies first (`eval/heldout/rehearse.py`), with templated questions that repeat the printed
label. These are development data and not a test. Each line is three draws, 615 questions, answered by rule:

| | Right | Flagged wrong | Refused | Asked back | Passed to the model |
|---|---|---|---|---|---|
| First draw from the filings, seeds 21 to 23, before any fix | 322 | 19 | 10 | 3 | 261 |
| After the fixes, new draws, seeds 30 to 32 | 359 | 1 | 6 | 7 | 242 |
| After one more rule (a line's share of a total), new draws, seeds 33 to 35 | 372 | 1 | 10 | 7 | 225 |

Of the first 19, 7 were misreadings and 12 were faults in the key or the scorer, mostly brackets that are only layout (read by a
language model, not checked by a person). The
one left is "gross margin": the filings print dollars and the system compares percentages. Later draws up to seed 29
turned up two more misreadings. The draws share companies and many lines, so the last row is not independent evidence.

**The whole procedure, once, on a small scale.** 41 rows from all nine groups of the old companies (seed 40) went through writer,
reader, the three systems, the scorer, the blind reading of text answers and the review packet. The reader dropped 6 questions.
It is a check of the procedure. With 19 supported questions it cannot rank the systems, and the code was changed afterwards.

| 19 supported numeric questions | Right | Wrong | Unfinished | Refused |
|---|---|---|---|---|
| A, passages | 12 | 0 | 3 | 4 |
| B, simple tag lookup | 12 | 7 | 0 | 0 |
| C, verified facts, as it was then | 14 | 1 | 2 | 2 |
| C after the fixes, on the same questions | 15 | 0 | 0 | 4 |

It found faults that would have spoiled the real run:
- Neither A nor C knew the names of the held-out companies, so both would have refused most questions.
- The first scoring marked four correct answers of A as wrong, and three more that only lacked the percentage. That made C look better
  than it was.
- Paragraph questions did not say which company they were about.
- On everyday wording the rules settle very little, so most questions depend on the model's choice of line. C now answers from such a choice
  only if a second one, made from the company's own statement lines, agrees with it. Calculated measures such as a margin are not
  checked this way. Both choices come from the same model, so they can share a mistake.

**Four larger practice comparisons** ([answers](../eval/results/practice-v4)).

| | System | Right | Wrong | Unfinished | Refused or asked back |
|---|---|---|---|---|---|
| 60 single figures, everyday words | A, passages | 48 | 5 | 0 | 7 |
| | B, simple tag lookup | 18 | 42 | 0 | 0 |
| | C, verified facts | 51 | 5 | 0 | 4 |
| 30 comparisons and 10 percentages, the filing's words | A | 20 | 4 | 10 | 6 |
| | B | 25 | 15 | 0 | 0 |
| | C, first run | 36 | 0 | 0 | 4 |
| | C, run again on the code after the repair | 38 | 0 | 0 | 2 |
| The same rows in everyday words, less one unclear question | A | 11 | 11 | 6 | 11 |
| | B | 5 | 34 | 0 | 0 |
| | C, before the repair | 11 | 9 | 0 | 19 |
| 25 new comparisons and 10 new percentages, everyday words | A | 20 | 2 | 6 | 7 |
| | B | 12 | 23 | 0 | 0 |
| | C, after the repair | 27 | 2 | 0 | 6 |

The third set showed that a comparison without "how much" or "what was" never reached C's checks. Such questions now do, the model is told
which sides are compared, and code divides two tagged figures when a share was asked for. The fourth set was drawn and worded after that.
Until then this protocol asked for everyday wording only in single figures, which would have hidden the fault.

Five of the 40 questions in the fourth set were dropped because the second reader took them for another row. In the locked test the number
dropped is reported next to the results for the same reason: those are the questions where the line is hardest to tell.

**What to expect.** In everyday words C has not been wrong less often than A, and its labels have not separated right answers from wrong ones.
If the locked test shows fewer wrong answers, it will most likely be in the half that stays close to the printed label. A result of no
difference is a real possibility and will be published as such.

## Limits known in advance
- The author of the resolver also wrote this protocol and the sampling script.
- Large, well-tagged US companies only. Smaller filers tag less consistently.
- "Two years" and "two companies" pair lines with the same printed label or an agreed equivalent. Lines that companies name
  differently are under-represented.
- Local model only.
