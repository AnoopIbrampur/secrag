# SEC RAG

[![tests](https://github.com/AnoopIbrampur/secrag/actions/workflows/tests.yml/badge.svg)](https://github.com/AnoopIbrampur/secrag/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.13-blue)
![license](https://img.shields.io/badge/license-MIT-green)

**A figure can be real, correctly cited, and still answer a different question.** The previous version already rejected any
figure that is not in the passage it cites. Of the 31 wrong answers that got through, 24 gave a real figure for the wrong
measure. (A language model sorted them by cause. No person has checked that.)

SEC RAG answers questions about annual reports. For reported figures it reads the tag the company attached to each number,
does the arithmetic in code, and links to the exact cell. If evidence is missing it says so. When a question has two readings it should
ask which one you mean, but it often doesn't: it handled 5 of 13 such questions correctly in the last test.

![The same question answered by passage search, cited and wrong, and by verified figures](docs/contrast.png)

**[Open the demo](https://anoopibrampur.github.io/secrag/)** and ask for a figure. The answer is worked out in your
browser, so there is nothing to sign up for and your question isn't sent to a server. It covers 42 annual reports from 14
large US companies. One-page write-up:
[a real number, correctly cited, and still the wrong answer](docs/verified-figures.md).

> **How far to trust this.** On 11 companies the system had never seen, 7% of its answers about reported figures were wrong, down from 13%
> for the previous version. The goal of under 5% was missed. On FinanceBench, whose
> questions are broader, it was no better. No person has reviewed the questions or the grading. This is a research tool, not investment
> advice.

## Results: verified figures

One locked test: 259 new questions about 33 annual reports from 11 companies that no rule was written on. The questions, the key and the rule for
success were frozen before any system ran, and each system answered once.

| 178 questions about reported figures | Previous version | Simple tag lookup | Verified figures |
|---|---|---|---|
| Right | 125 (70%) | 84 (47%) | **146 (82%)** |
| Wrong | 19 | 91 | **11** |
| **Wrong among answers given** | 13.2% | 52.0% | **7.0%** (95% interval 4.0 to 12.1) |
| Questions answered | 81% | 98% | 88% |

- **It met the rule set in advance**: 4.5 points fewer wrong answers (95% interval 1.1 to 8.4) and 11.8 points more right ones (5.1 to 18.5).
- **A correct citation doesn't make an answer right.** 17 of the previous version's 19 wrong answers used only figures printed in the passages they cited.
- **The label is informative.** Answers built from tags were wrong 2 times in 99, answers read from text 9 times in 58. Part
  of that gap is that the harder questions are left to the text.
- **It got worse at segments and regions.** It refused 6 of 20 such questions that the previous version got right.
- "Verified" was still wrong 4 times in 53. Two of the four causes have been fixed since; the scores are from before that.

Everything else, including two faults in the answer key: [docs/results-v4.md](docs/results-v4.md).

**On FinanceBench there was no difference.** Of the 90 public questions that could be used, the new system got 25 right and 11 wrong, the previous one 24
and 11. Many of those questions ask for ratios and judgements that neither system handles, so about half went unanswered
([results](docs/results-financebench.md)).

## Results: search over the text

Three earlier tests measured the system before verified figures were added. That part still answers questions about written
text, and about figures the tags cannot settle.

The first two measured search, each run once after the design was fixed. The second compared the system
published on 26 December 2026 with the new search, on new questions:

| Second locked test | Previous | New search | n |
|---|---|---|---|
| **Questions handled correctly** | 50% | **79%** | 136 |
| All needed evidence given to the model | 47% | **81%** | 150 |
| Two companies compared, correct | 10% | **73%** | 30 |
| Two years compared, correct | 21% | **67%** | 24 |
| Single figures, correct | 65% | **80%** | 60 |
| Answerable questions refused (lower is better) | 32% | **7%** | 120 |
| Answerable questions given a wrong answer (lower is better) | 25% | 18% | 120 |
| Unanswerable questions refused | 100% | 100% | 16 |

The gain in correct questions is 29 points (95% interval 21 to 37; exact McNemar p < 0.001): 42 questions
fixed, 3 broken. The drop in wrong answers is too small to be sure of.

**The scorer made mistakes, and they favoured the new search.** A model re-read all 194 answers and
disagreed with the scorer on 7. Corrected, the result is **52% to 77%**, a gain of 25 points. The score
above is the one fixed in advance; every correction is listed in [docs/results-v2.md](docs/results-v2.md).

The first locked test compared the original system with the December one on 144 other questions: **35% to
67%** ([results](docs/results.md)). The second set has far more comparisons, so the two tests cannot be compared.

"Handled correctly" counts right answers, right refusals, and asking which company when none is named.

**Search decides the outcome.** With all the evidence, the new search led to a right answer on 86 of 92
questions. Without it, 5 of 28, and the model gave a wrong answer (16) more often than it refused (7).

**A third test measured one added check, and the gain is narrow.** The check refuses an answer whose figures do
not fit the question. On 140 new questions it stopped 9 of 26 answers scored wrong and lost 1 of 106 right ones,
a net effect of 5.7% of questions (95% interval 1.4% to 10.0%), which met the rule set in advance. All 9 were
missing a figure, usually one company's in a comparison, and one of them also named the wrong company. **It caught
no wrong figure taken from a similar row.** Two of the 9 did name the right company; had those counted as right,
the check would not have passed ([results](docs/results-v3.md)).

## How it works

```mermaid
flowchart TD
    Q[Question] --> S{Which company<br/>and year?}
    S -- not in the corpus --> R[Say what is missing]
    S -- no company named --> K[Ask which one]
    S -- ok --> M{Which reported<br/>measure?}
    M -- "settled by rule, or chosen by a<br/>model from a fixed list" --> F[Read the tagged figure<br/>for each company and year]
    F -- two readings --> K2[Show both]
    F -- one side missing --> R
    F -- complete --> C[Calculate in code] --> O[Answer, with a link<br/>to every cell]
    M -- "about text, or not settled" --> T[Search the filing's rows<br/>and sentences]
    T --> L[Language model writes<br/>claims with citations]
    L --> V{Is each claim in its<br/>passage, and does it cover<br/>the question?}
    V -- no --> R
    V -- yes --> O2[Answer, marked as<br/>supported by the text]
```

**Reported figures**

- A segment and the whole company can both print "Operating income". The tag on the figure says which measure, period
  and part of the business it belongs to, so code reads that. 101,232 tagged figures are indexed.
- The rules answer only if they can account for every word that could change the meaning.
- When they can't, the model picks from 93 defined measures. It never sees a figure. Its choice is dropped if the question
  names a line that the choice doesn't cover, or if a second choice, made from the company's own statement lines, points to
  another figure. And the answer shows how the question was read.
- A comparison needs the same measure on both sides. Amazon and NVIDIA both print "Total operating expenses", but only
  Amazon's includes the cost of what it sold. The page shows both figures, says the tags differ and draws no conclusion.

**Text**

- **Filter before searching.** The question's company and year pick the filings; search ranks only
  inside them.
- **Match rows, read passages.** A passage has one vector, which blurs the one row that matters. So the
  question is compared with every table row and sentence, and the model still gets the whole passage around
  the best ones. Company and year are first removed from the question: the filter has used them, and no row
  contains them. This was the largest gain in the second round.
- **Search each filing separately.** A comparison gets five passages from each filing it needs, so one
  company cannot crowd out the other.
- **Label every chunk.** A table without its company and year looks the same in 42 filings. The
  header fixed that and was the largest gain in the first round.
- **Check claims in code, not with a second model.** Each figure in a claim must be in the passage it
  cites, allowing for scale and rounding, and must not conflict on year or company. Claims that fail are
  dropped and shown. If the year cannot be confirmed from the passage, the answer says so.
  This proves the figure is in the passage. It does not prove the sentence reads the passage correctly.
- **Refuse an incomplete answer.** If a company, year or the right kind of amount is missing, the answer is
  withheld and what was found is shown instead.
- **No vector database.** Search is an exact matrix product over the filtered chunks. At this size an
  approximate index would add a dependency and lose accuracy.

More: [design](docs/design.md), [how search got here](docs/case-study.md), [runbook](docs/runbook.md).

## How search was tested

- **526 questions** over 14 companies and three fiscal years: 76 for development, then three locked sets of 144,
  166 and 140. The files were hashed and committed before any system was scored, and CI fails if they change.
- **A locked set is used once.** After the first test its questions became development data, and a new set was
  built for the second, and another for the third. Each asks only about company and line item pairs no earlier
  set used.
- **Gold figures come from the XBRL tags** in the filings, not from a language model.
- **Five companies appeared only in the first locked set**, so the filter and parser could not be tuned to
  them. The later sets have no new companies, so they show a change holds for new questions only.
- **Both systems in each test ran on the same questions, filings and language model.** In the third, each question
  was answered once and that reply was scored with the check off and on.
- Rules and measures were written down first, for the [first](docs/test-protocol.md),
  [second](docs/test-protocol-v2.md) and [third](docs/test-protocol-v3.md) test.

**Who wrote the questions.** Questions about figures come from templates. Questions about written text were
drafted by a language model and checked by a second model pass. In the first test, answers to them were graded
by Gemini; in the second, only search was scored on them (30 questions). The third set has none, and a language
model reworded its templates, because the check and the templates had the same author. No person has reviewed the questions,
the labels or the re-read.

## What did not work

- **Better table parsing alone made search worse** (complete evidence 25% to 10% on dev). Clean tables from
  42 filings look alike until each one carries its company and year.
- **A reranker** added about 200 ms and did not improve results. **Keyword search (BM25)** helped too little to
  tell apart from noise. Neither ships.
- **Two ideas failed alone and worked together.** Dropping the company and year from the question did not
  help when whole passages were compared. Comparing single rows was much worse than whole passages (0.30 against
  0.58) while the question still named them. Both at once: 0.79.
- **Two grading prompts** were wrong before any test answer was graded. One passed answers that said
  the information was missing. Comparing its verdicts with the reference answers caught it.

All search experiments, in three rounds, are in [docs/ablations.md](docs/ablations.md).

## Run it

Needs Python 3.13. No key is required: without one, the app returns the best passages instead of a
written answer.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # add requirements-eval.txt for the tests and charts
cp .env.example .env
export PYTHONPATH=src
python -m secrag.corpus sync                 # downloads 42 filings from the SEC, checks their hashes
python -m secrag.store build --variant v2u   # builds the search index, 120 MB
python -m secrag.factstore build             # reads the tagged figures, 5 seconds
uvicorn secrag.api:app --port 8000           # http://localhost:8000
```

Set `SEC_USER_AGENT` in `.env` to your own contact first; the SEC requires it. For written answers, set
`LLM_PROVIDER=ollama` with `ollama pull qwen3.5:9b` (the tested setup), or add a free Gemini key.

Try it in seconds with a small invented corpus:

```bash
SECRAG_FIXTURES=1 docker compose up --build
```

### Reproduce the evaluation

```bash
python eval/bench/freeze.py --check
for v in v1 v2h; do python -m secrag.store build --variant $v; done
python -m eval.bench.run_retrieval --split dev --configs baseline,dense_filter,units   # about 30 s
# Answers: 25 to 45 minutes per system, needs Ollama. Saved runs are kept, so write to a new folder.
# "previous" is the version published in December, "final" the current one.
python -m eval.bench.run_answers --system previous --split dev --out-dir eval/repro
python -m eval.bench.run_answers --system final --split dev --out-dir eval/repro
python -m eval.bench.score_answers --split dev --dir eval/repro
pytest -q
```

Raw answers, per-question scores and judge verdicts are in [`eval/results`](eval/results).

## API

`POST /api/query` returns `status` (`answered`, `abstained`, `needs_clarification`), `verification` (`verified`,
`interpreted`, `text_supported`, `ambiguous`, `insufficient`), the figures with their tag, period, unit and cell link,
the calculations, what is missing, claims with citations, sources, assumptions and timings. Errors have typed codes. `/health` says
the process is up, `/ready` says it can answer, `/api/corpus` lists the filings. Requests are size-limited
and rate-limited, and question text is not logged by default.

## Limits

- **One in 14 answers about reported figures was wrong** in the locked test, and the interval goes up to one in 8. All companies tested are
  large and tag carefully.
- **Segments and regions are mostly refused**, even when the filing reports the figure.
- **Text answers are less reliable.** About one in five was wrong in the second locked test (21 of 112 given to answerable
  questions). The claim check proves a figure is in the cited passage, not that it is the figure asked for.
- A company's own tag can be wrong or unusual. The link opens the cell so that you can check.
- The public page has no language model. It answers only when the wording is close to a reported line.
- Small groups: 24 year comparisons and 6 questions with no stated year.
- Questions follow templates or were drafted by a model, so real users will ask messier ones.
- In the first two tests, rounded answers count as wrong below three significant digits, for both systems. The
  third accepts two.
- A figure read by rule takes under a second. An answer that needs the model takes about 5 seconds to choose a measure, or
  15 to 40 seconds to write from passages, on an Apple M4 laptop.
- Text questions across many companies are not reliable: at most 15 passages are read, and nothing over three filings was
  evaluated.
- 14 large US companies. The company list and period rules would need work for smaller filers.

## History

The first version covered six filings and 17 questions. Its headline, 0.91 section-level retrieval, turned
out to be close to what random chunks of the right company score (0.83). Its numbers and the audit
are kept in [docs/baseline](docs/baseline/README.md).

## License

MIT, see [LICENSE](LICENSE). Filings are public documents from SEC EDGAR.
