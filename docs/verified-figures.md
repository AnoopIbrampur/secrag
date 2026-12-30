# A real number, correctly cited, and still the wrong answer

*One-page case study. Earlier rounds, on search: [case-study.md](case-study.md).*

![A cited but wrong answer beside the verified one](contrast.png)

**The question.** How can a system tell a correct answer from a real, accurately cited number that answers a
different question?

## What went wrong

The previous version found passages with search, had a language model write the answer, and checked in code that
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

## What the test showed

33 annual reports from 11 companies that no rule was written on. A model that had not seen the rules or the answers worded the questions, half of
them in everyday words. The questions, the key and the rule for success were frozen before anything ran, and each system answered once.

| 178 questions about reported figures | Previous version | Simple tag lookup | New system |
|---|---|---|---|
| Right | 125 | 84 | **146** |
| Wrong | 19 | 91 | **11** |
| Wrong among answers given | 13.2% | 52.0% | **7.0%** (95% interval 4.0 to 12.1) |
| Questions answered | 81% | 98% | 88% |

**It met the rule set in advance and missed the target of under 5% wrong.** Per question, wrong answers fell by 4.5 points (95% interval 1.1 to 8.4)
and right ones rose by 11.8 (5.1 to 18.5). The simple lookup uses the same tags, so tags alone don't solve this. Choosing the right one does.

**Correct citations did not help.** 17 of the previous version's 19 wrong answers used only figures printed in the passages they cited.

**Where the figure came from did.** Answers built from tags were wrong 2 times in 99. Answers a model read from the text were wrong 9 times in 58.
Those are partly harder questions: the previous version was wrong 6 times in 80 on the first group and 9 times in 53 on the second.
Of the 97 right answers from tags, 95 point to the exact cell the question was drawn from.

**It still fails in the same way.** Goldman Sachs's deposits came back as $44,855 million, labelled *verified*. The balance sheet says $433,013
million. The line is printed "Deposits (includes $44,855 and $29,460 at fair value)", and the system took the number in the brackets: a real
figure, linked to its cell, answering a different question. That fault has been fixed since, but the scores above are from before the fix.

**One thing got worse.** When asked about one segment or region it often finds the right figure, sees that it covers only part of the company, and
refuses. It did that to 6 of 20 questions the previous version got right.

**On FinanceBench it made no difference.** Of 90 usable questions written by other people, the new system got 25 right and 11 wrong, the previous one 24 and
11. They often ask for ratios, trends and judgements, which this design doesn't cover ([results](results-financebench.md)).

[Full results](results-v4.md), with every group, two faults in the answer key and one interrupted question.

## Practice misled me in both directions

Before the test I practised on the 14 companies the rules were written on ([answers](../eval/results/practice-v4)). It was too kind at first:

- **First, 136 of 137 right.** The lines to compare came from a hand-written list, and the rules knew every name on it. With lines
  drawn from the filings, 7 of 341 answers were real misreadings. "Total liabilities and shareholders' equity" had been answered with
  total liabilities.
- **Then 359 of 360 right.** The questions repeated the filing's words. A separate writer put 60 in everyday words, and the rules settled
  one, wrongly. Everything else hung on the model's choice, so now it has to choose twice.
- **Then no wrong comparison in 30.** Those were in the filing's words too. In everyday words the same rows gave 11 right and 9 wrong of
  29. "At the end of fiscal 2025, did UnitedHealth or Verizon have the bigger pile of cash and cash-like holdings?" has no
  "how much" in it, so it had skipped every check. After the repair, 35 new ones gave 27 right and 2 wrong.
- **Then too gloomy.** The last practice round found no gain in everyday words, so the protocol predicted none. The test found most of the gain
  there: 13 wrong against 7 in 87 questions.
- **The scoring favoured the new system** more than once. It marked right answers of the old one as wrong, for example when they gave
  the change and not both figures.

## Limits

- 25 large companies in all: 14 to build on, 11 to test on. Smaller companies tag less consistently.
- A company's tag can itself be wrong. The link to the cell is there so that a reader can check.
- The public page has no language model, so it answers only when the wording is close to a reported line. For everyday words it offers up to
  four reported lines and the reader picks. The right one was among them for 30 of 42 practice questions about a statement line. The
  other lines are in a list below.
- No person has reviewed the questions or the grading.
