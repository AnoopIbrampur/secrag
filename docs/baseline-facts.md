# Baseline before fact verification

Recorded on 2026-12-29 at commit `7a0bfc4`, before any change on this branch.

## State

| | |
|---|---|
| Corpus | 42 10-Ks, 14 companies; manifest sha256 `2137b08958a7…` |
| Search | `units` preset, index `v2u`: 22,176 passages, 157,572 rows and sentences, bge-small-en-v1.5 |
| Model | `qwen3.5:9b` (`2e16a80fe3d7`) on Ollama 0.40.25, temperature 0, seed 0, 12,288-token context |
| Machine | Apple M4, 16 GB, Python 3.13.7; packages pinned in `requirements.txt` |
| Tests | 542 passed; benchmark matches its frozen manifest; 42 filings match their hashes |
| End to end | "What was Apple's net income in fiscal 2025?" answered with $112,010 million in 28 s |
| | "Which had higher operating income in fiscal 2023, Coca-Cola or Verizon?" refused in 28 s |
| Docker | Not run locally: the daemon was off. CI built the image and passed its smoke test at this commit |

Saved runs of this system: median answer 24 to 52 s, 95th percentile 55 to 92 s, about 2,500 to 3,300
prompt tokens and 60 to 85 output tokens. No API cost: the model is local.

## What it gets wrong

Every answer scored wrong in the second locked test, the third, and the held-out check on the first set was read
beside the reference and the XBRL tag of the figure it gave.

336 answerable questions: 33 wrong answers shown, 19 withheld by the fit check, 24 other refusals, 3 timeouts.

| Cause | Shown | Withheld | What fixes it |
|---|---|---|---|
| wrong metric | 24 | 3 | validation: compare the tagged concept, not the printed label |
| wrong period | 1 | 2 | validation: compare the tagged period |
| segment or parent only | 2 | 1 | validation: compare the tagged dimensions |
| unit or scale | 2 | 0 | validation: take the scale from the tag |
| sign or direction | 1 | 0 | validation: work out direction from signed values |
| wrong conclusion | 1 | 1 | validation: calculate the comparison in code |
| missing evidence | 0 | 12 | retrieval: look the fact up when search does not return it |
| scorer error | 2 | 0 | none: the answer is right |

**24 of the 31 answers that were really wrong gave a true figure for a neighbouring metric**, with a valid
citation: total equity for shareholders' equity, cash with restricted cash for cash without, dividends declared
for dividends paid. No check on whether the number is in the passage can catch these, because it is.

The parser caused none of them.

## Decisions

| Decision | Reason |
|---|---|
| Answer supported numeric questions from tagged facts, not from retrieved text | 24 of 31 shown errors are the wrong metric; the tag names the metric |
| Calculate differences, percentages, rankings and "which is higher" in code | direction and conclusion errors |
| Look up each missing company, year and metric directly | 12 withheld answers and most of the 24 refusals had no evidence in the passages |
| Leave the parser and chunks alone | they caused no error, and changing them would make every saved run impossible to rescore |
| Keep passage search for questions about text | XBRL holds no reasons, risks or policies |

## Limits of this diagnosis

A language model assigned the causes; no person has reviewed them. All three question sets are now
development data. Their reference figures also come from XBRL tags, so a system that reads the same tags has an
advantage on them. They can guide this work but cannot prove it.

Reproduce: `pytest -q`, `python eval/bench/freeze.py --check`, `python -m secrag.corpus verify`,
`python -m eval.bench.failures`.
