# A real number, correctly cited, and still the wrong answer

*One-page case study. Earlier rounds, on search: [case-study.md](case-study.md).*

![A cited but wrong answer beside the verified one](contrast.png)

**The question.** How can a system tell a correct answer from a real, accurately cited number that answers a
different question?

## What went wrong

The released version found passages with search, had a language model write the answer, and checked in code that
every figure appears in the passage it cites. On 336 answerable questions from earlier tests it showed 33 answers
that were scored wrong. A language model read each one beside the reference and the filing; no person has checked its
work. It found 2 scoring mistakes. The other 31:

| What the answer got wrong | Answers |
|---|---|
| **The wrong measure**: a true figure for a neighbouring line | **24** |
| One segment, or the parent company alone | 2 |
| Unit or scale | 2 |
| Wrong year | 1 |
| Sign or direction | 1 |
| Wrong conclusion from the right figures | 1 |

Asked whether Coca-Cola or Verizon had the higher operating income, it cited Coca-Cola's $11,311 million and $2,066
million for Verizon, and named Coca-Cola. Both numbers are in the filings, but $2,066 million is one Verizon segment.
The whole company earned $22,877 million. Checking the citation doesn't help, because the citation is right.

## What changed

US companies attach a machine-readable tag to nearly every figure in a 10-K. It records what is measured, the
period, and the part of the business. The printed label often leaves that out, so one segment's row and the whole
company's row can both read "operating income".

So questions about reported figures no longer go through search first:

1. **Code finds the measure.** It matches the question against 93 defined measures and the company's own statement lines.
   If a word is left over that could change the meaning, the rules don't answer.
2. **The model may only choose from that list.** It never sees or writes a figure. If the question names a line that
   the choice does not cover, the choice is thrown out. It then chooses again, this time from the company's own statement
   lines, and the choice counts only if both point to the same figure.
3. **Code does the arithmetic**, on the same measure for every company and year. If one side is missing, there is no
   conclusion: the page shows what was found and what was not.
4. **Every figure links to its cell** in the filing on SEC.gov.

An answer is labelled *verified figures*, *verified figures, interpreted question* (the model chose the measure),
*supported by the text*, *more than one reading* or *not enough evidence*. Questions about written text still use search and a model, and say so.

## What has been shown so far

**Not yet a fair test.** These are practice questions about the 14 companies the rules were written on, scored against the printed
tables.

| | Released system | Simple tag lookup | New system |
|---|---|---|---|
| **In the filing's own words** | | | |
| 30 comparisons | 20 right, **4 wrong** | 25 right, 5 wrong | 28 right, **0 wrong** |
| 10 percentages of a total | 0 right, 10 left undivided | 0 right, 10 wrong | 10 right, 0 wrong |
| **In everyday words** | | | |
| 60 single figures | 48 right, **5 wrong** | 18 right, 42 wrong | 51 right, **5 wrong** |
| 25 comparisons | 20 right, **2 wrong** | 12 right, 13 wrong | 22 right, **2 wrong** |
| 10 percentages of a total | 0 right, 6 left undivided | 0 right, 10 wrong | 5 right, 0 wrong |

The rest were refused or asked back. When a question names the line as the filing does, the new system makes fewer mistakes: 4 fewer wrong
answers in 40 (95% interval 1 to 8 fewer). It was run on those 40 twice. The first run got 8 percentages right, and the table shows the
second, on later code.

**In everyday words no difference was found.** The new system answers a few more questions and does the division, but the change in wrong
answers was 0 in 60 (interval -3 to 3) and 0 in 35 (-4 to 4). Those samples are too small to rule out a small gain or a small loss. The label
doesn't yet tell a reader which answers to trust either: 2 of 8 *verified* answers were wrong, 2 of 36 *interpreted* ones and 3 of 41
*supported by the text*.

When the new system reads the right measure, the evidence holds: all 76 right answers that came from tags point to the exact row and year
asked for. The mistakes come from choosing the wrong line. The simple lookup has the same tags and gets most everyday questions wrong.

One filter flatters everyone. A second reader saw each comparison's question without the answer, and 5 of the 40 new everyday ones were
dropped because that reader took them for another row. Those are the hard cases, and they are not in the table. The 60 single
figures had no such check.

The fair test is written down in [test-protocol-v4.md](test-protocol-v4.md): 11 companies whose filings have not been opened, questions
worded by a writer who has not seen the rules, half of them in everyday words, and three systems on the same questions. It is waiting
for those filings to be downloaded.

## Where practice was too kind

- **First, 136 of 137 right.** The lines to compare came from a hand-written list, and the rules knew every name on it. With lines
  drawn from the filings, 7 of 341 answers were real misreadings. "Total liabilities and shareholders' equity" had been answered with
  total liabilities.
- **Then 359 of 360 right.** The questions repeated the filing's words. A separate writer put 60 in everyday words, and the rules settled
  one, wrongly. Everything else hung on the model's choice, so now it has to choose twice.
- **Then no wrong comparison in 30.** Those were in the filing's words too. In everyday words the same rows gave 11 right and 9 wrong of
  29. "At the end of fiscal 2025, did UnitedHealth or Verizon have the bigger pile of cash and cash-like holdings?" has no
  "how much" in it, so it had skipped every check. After the repair, new questions gave the table above.
- **The scoring favoured the new system** more than once. It marked right answers of the old one as wrong, for example when they gave
  the change and not both figures.

## Limits

- 42 filings from 14 large companies. Smaller companies tag less consistently.
- A company's tag can itself be wrong. The link to the cell is there so that a reader can check.
- The public page has no language model, so it answers only when the wording is close to a reported line. For everyday words it offers up to
  four reported lines and the reader picks. The right one was among them for 30 of 42 practice questions about a statement line. The
  other lines are in a list below.
- No person has reviewed the questions or the grading.
