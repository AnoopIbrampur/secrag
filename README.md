# secrag

[![tests](https://github.com/AnoopIbrampur/secrag/actions/workflows/tests.yml/badge.svg)](https://github.com/AnoopIbrampur/secrag/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.13-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Ask a question about a company's annual report and get an answer that cites the exact table row or
sentence it came from, or a refusal that says why.

Search over filings fails quietly. Every 10-K has a "Total assets" row, so a system can fetch the right
row from the wrong company or year and answer with confidence. This project measures how often that
happens on 42 SEC filings, fixes what the measurements point to, and reports what did not work.

**[Open the demo](https://anoopibrampur.github.io/secrag/)**: recorded answers with their evidence, plus
live search in your browser. No key or sign-up.

![Demo: two companies compared, with the source row highlighted for each figure](docs/demo.png)

## Results

Two locked tests measured search, each run once after the design was fixed. The second compared the system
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
flowchart LR
    subgraph Offline
        A[SEC EDGAR<br/>42 10-Ks, hashed manifest] --> B[Parser<br/>table rows keep labels, years, units]
        B --> C[Chunks with a<br/>company / year / section header]
        C --> D[(Exact vector index of every<br/>row and sentence, bge-small, local)]
    end
    Q[Question] --> S{Scope check<br/>company and year}
    S -- not in the corpus --> R[Refuse, with reason]
    S -- no company named --> K[Ask which company]
    S -- ok --> F[Search each matching filing<br/>for the best rows and sentences]
    D --> F
    F --> L[Language model<br/>claims + citations as JSON]
    L --> V{Check each claim<br/>against its cited passage}
    V -- figure, year or company<br/>not in the passage --> X[Drop the claim]
    V -- ok --> A{Do the figures cover<br/>what was asked?}
    A -- yes --> O[Answer with evidence]
    A -- no --> R
    X -- nothing left --> R
```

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

More: [design](docs/design.md), [case study](docs/case-study.md).

## How it was tested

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

`POST /api/query` returns `status` (`answered`, `abstained`, `needs_clarification`), the reason, claims
with citations, dropped claims, sources, assumptions and timings. Errors have typed codes. `/health` says
the process is up, `/ready` says it can answer, `/api/corpus` lists the filings. Requests are size-limited
and rate-limited, and question text is not logged by default.

## Limits

- **About one answer in five is wrong** (21 of 112 given to answerable questions in the second test). The added
  check lowers this a little, by refusing incomplete answers. Check the cited row before using a figure. When search misses the evidence, a similar-looking row often takes its place.
- The claim check proves a figure is in the cited passage, not that it is the figure asked for.
- Small groups: 24 year comparisons and 6 questions with no stated year.
- Questions follow templates or were drafted by a model, so real users will ask messier ones.
- In the first two tests, rounded answers count as wrong below three significant digits, for both systems. The
  third accepts two.
- An answer takes about 15 to 40 seconds on an Apple M4 laptop. Comparisons are the slow ones, because the model
  reads twice as many passages.
- **Not reliable for questions across many companies.** A question gets at most 15 passages, about one per company for
  all 14. Nothing over three filings was evaluated. In one try, "which company had the highest net income" missed
  several companies' figures, and it can time out on a busy laptop.
- 14 large US companies. The company list and period rules would need work for smaller filers.

## History

The first version covered six filings and 17 questions. Its headline, 0.91 section-level retrieval, turned
out to be close to what random chunks of the right company score (0.83). Its numbers and the audit
are kept in [docs/baseline](docs/baseline/README.md).

## License

MIT, see [LICENSE](LICENSE). Filings are public documents from SEC EDGAR.
