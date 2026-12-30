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
   the choice does not cover, the choice is thrown out.
3. **Code does the arithmetic**, on the same measure for every company and year. If one side is missing, there is no
   conclusion: the page shows what was found and what was not.
4. **Every figure links to its cell** in the filing on SEC.gov.

An answer is labelled *verified figures*, *verified figures, interpreted question* (the model chose the measure),
*supported by the text*, *more than one reading* or *not enough evidence*. Questions about written text still use search and a model, and say so.

## What has been shown so far

**Not yet a fair test.** These numbers come from the 14 companies the rules were written on, and the practice questions
repeat the filing's own wording.

| Check, on development data | Result |
|---|---|
| 615 practice questions with answers read from the printed tables, not the tags; answered by rule | 359 right, 1 wrong, 6 refused, 7 asked back, 242 passed to the model |
| The 373 of them that the rules settled, given to a simple tag lookup that matches words | 284 right, 89 wrong |
| 28 single figures passed to the model | 17 right, 9 refused, 2 marked wrong because of faults in the key |
| Past test questions about figures (377), answered by rule | 273 right, 0 wrong, 2 asked back, 102 passed on |
| The small facts file behind the public page against the full store | 731 questions, no difference |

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

## Limits

- 42 filings from 14 large companies. Smaller companies tag less consistently.
- A company's tag can itself be wrong. The link to the cell is there so that a reader can check.
- The public page has no language model, so it answers only when the wording is close to a reported line.
- No person has reviewed the questions or the grading.
