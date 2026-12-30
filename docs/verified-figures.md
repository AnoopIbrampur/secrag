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

## What I changed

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

**Not yet a fair test.** These numbers come from the 14 companies the rules were written on.

| Practice questions, scored against the printed tables | Released system | Simple tag lookup | New system |
|---|---|---|---|
| 60 single figures in everyday words | 48 right, **5 wrong** | 18 right, 42 wrong | 51 right, **5 wrong** |
| 30 comparisons in the filing's words | 20 right, **4 wrong** | 25 right, 5 wrong | 28 right, **0 wrong** |
| 10 percentages of a total | 0 right, 10 unfinished | 0 right, 10 wrong | 8 right, 0 wrong |

The gain is in comparisons and calculations. **On single figures the new system is wrong as often as the old one.** The
simple lookup shows that having tags is not enough: the hard part is knowing which one was asked for.

| Check, on development data | Result |
|---|---|
| 615 practice questions in the filing's own words; answered by rule | 372 right, 1 wrong, 10 refused, 7 asked back, 225 passed to the model |
| Past test questions about figures (377), answered by rule | 273 right, 0 wrong, 2 asked back, 102 passed on |
| The small facts file behind the public page against the full store | 826 questions, no difference |

The fair test is written down in [test-protocol-v4.md](test-protocol-v4.md): 11 companies whose filings have not been
opened, questions worded by a writer who has not seen the rules, and three systems on the same questions. It is waiting for
those filings to be downloaded.

## What the rehearsal found

I first tried the sampler, the rules and the scorer on the old companies. The rules got 136 of 137 right and asked back once. That was too good.
The list of lines to compare was hand-written, and every name on it was one the rules already knew. With lines drawn from the
filings instead, 19 of 341 answers were marked wrong. A language model checked each against its filing (no person has): 12 were
faults in the answer key and 7 were real misreadings.

"Total liabilities and shareholders' equity" had been answered with total liabilities. "Total other income, net" had been
answered with "Other income, net", another line in the same table. Disney's "Net income" includes the share of minority owners,
and nothing said so. Now a line is what its full printed name says, and a company's differing line is mentioned.

The model had its own version of this. Asked for state and local tax, it chose total income tax, which is why step 2 checks its
choice against the words of the question.

Then a separate writer put the questions in everyday words, and the rules, so good on the filing's wording, settled 1 of 60.
Everything else hung on the model's choice. That is where the second choice in step 2 comes from. The same run showed that my
scoring had been unfair to the old system, and that neither system knew the new companies' names.

## Limits

- 42 filings from 14 large companies. Smaller companies tag less consistently.
- A company's tag can itself be wrong. The link to the cell is there so that a reader can check.
- The public page has no language model, so it answers only when the wording is close to a reported line. For everyday words it offers up to
  four reported lines and leaves the choice to the reader. The right one was among them for 30 of 42 practice questions about a
  statement line. Every other line can be picked from a list.
- No person has reviewed the questions or the grading.
