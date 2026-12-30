# Practice answers for the fourth test

Not a test. The questions are about the 14 companies the rules were built on, and the code was changed after some of these answers
were read. They are here so that the numbers in the [evidence sheet](../../../docs/evidence.md) can be checked.

- `natural`: 60 single figures drawn from the filings and worded in everyday English by a language model that saw the row's name
  and not its value. The check that two readings agree was designed on these questions.
- `pairs`: 15 company comparisons, 15 year comparisons and 10 percentages, in the filing's own words, drawn after that check was added.
  `facts-rerun` is the same questions on the code after the comparison repair.
- `pairs-everyday`: the same rows in everyday words. They showed that most such comparisons skipped the checks.
- `fresh`: 40 other rows in everyday words, drawn and worded after that was repaired.
- `dryrun`: the whole procedure on a small scale. `facts` is the system before the fixes and `facts2` after them.

`passages` is the released system, `tags` the simple lookup, `facts` the new one. The first line of each file names the commit.
Questions that a second reader took for another row are in `dropped.jsonl` and are not scored.

```bash
PYTHONPATH=src:. python -m eval.heldout.score --key eval/results/practice-v4/pairs/key.jsonl \
  --answers eval/results/practice-v4/pairs/{passages,tags,facts}.jsonl
```
