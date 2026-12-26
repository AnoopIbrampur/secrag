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

![Demo: a question, its cited answer, and the highlighted source row](docs/demo.png)

## Results

On 144 locked questions, run once after the design was fixed:

| | Original | Final | n |
|---|---|---|---|
| **Questions handled correctly** | 35.4% | **66.7%** | 144 |
| Answered correctly, answerable questions only | 23.7% | **57.9%** | 114 |
| All needed evidence in the top 5 passages | 22.8% | **55.3%** | 114 |
| Top-5 passages from the wrong filing | 50.2% | **0.4%** | 114 |
| Answerable questions refused (lower is better) | 59.6% | **30.7%** | 114 |
| Unanswerable questions refused | 100% | 100% | 24 |
| Median time per question, local 9B model | 25.6 s | 15.1 s | 144 |

The gain in correct questions is 31 points (95% interval 22 to 40; exact McNemar p < 0.001). The final
system fixed 50 questions the original got wrong and broke 5. On the five companies never used in
development it scored 56% against 23% (n=43).

"Handled correctly" counts right answers, right refusals, and asking which company when none is named.
All measures with intervals: [docs/results.md](docs/results.md).

![Correct questions by type, original against final](docs/results.png)

**Search is the bottleneck.** When the evidence was in the top 5, the final system was right on 60 of 63
questions. All 35 of its unneeded refusals came when it was not.

## How it works

```mermaid
flowchart LR
    subgraph Offline
        A[SEC EDGAR<br/>42 10-Ks, hashed manifest] --> B[Parser<br/>table rows keep labels, years, units]
        B --> C[Chunks with a<br/>company / year / section header]
        C --> D[(Exact vector index<br/>bge-small, local)]
    end
    Q[Question] --> S{Scope check<br/>company and year}
    S -- not in the corpus --> R[Refuse, with reason]
    S -- no company named --> K[Ask which company]
    S -- ok --> F[Search only the<br/>matching filings]
    D --> F
    F --> L[Language model<br/>claims + citations as JSON]
    L --> V{Check each claim<br/>against its cited passage}
    V -- figure, year or company<br/>not in the passage --> X[Drop the claim]
    V -- ok --> O[Answer with evidence]
    X -- nothing left --> R
```

- **Filter before searching.** The question's company and year pick the filings; search ranks only
  inside them.
- **Label every chunk.** A table without its company and year looks the same in 42 filings. The
  header fixed that and was the largest single retrieval gain.
- **Check claims in code, not with a second model.** Each figure in a claim must be in the passage it
  cites, allowing for scale and rounding, and must not conflict on year or company. Claims that fail are
  dropped and shown. If the year cannot be confirmed from the passage, the answer says so.
  This proves the figure is in the passage. It does not prove the sentence reads the passage correctly.
- **No vector database.** Search is an exact matrix product over the filtered chunks. At this size an
  approximate index would add a dependency and lose accuracy.

More: [design](docs/design.md), [case study](docs/case-study.md).

## How it was tested

- **220 questions** over 14 companies and three fiscal years: 76 for development, 144 locked. The files
  were hashed and committed before any system was scored, and CI fails if they change.
- **Gold figures come from the XBRL tags** in the filings, not from a language model.
- **Five companies appear only in the locked split**, so the filter and parser cannot be tuned to them.
- **The original system ran on the same questions, filings and language model.**
- Rules and measures were [written down first](docs/test-protocol.md). The locked split ran once.

**Who wrote the questions.** Prose questions were drafted by a language model and checked by a second
model that answered them without seeing the draft answer. Written-text answers are graded by Gemini.
No person has reviewed the full set. The 37 written-text verdicts on the locked split
were compared with the reference answers in a second model-assisted pass, which changed none.

## What did not work

- **Better table parsing alone made search worse** (complete evidence 25% to 10% on dev). Clean tables from
  42 filings look alike until each one carries its company and year.
- **A reranker** added about 200 ms and did not improve results. **Keyword search (BM25)** helped too little to
  tell apart from noise. Neither ships.
- **Dropping company names from the query after filtering** was a reasonable idea and did not help the shipped setup.
- **Comparing two companies** still mostly fails: 1 of 8 locked questions. One answer said Coca-Cola's
  operating income beat Verizon's, because it used the figure for one Verizon segment.
- **Two grading prompts** were wrong before any test answer was graded. One passed answers that said
  the information was missing. Comparing its verdicts with the reference answers caught it.

All 18 search configurations are in [docs/ablations.md](docs/ablations.md).

## Run it

Needs Python 3.13. No key is required: without one, the app returns the best passages instead of a
written answer.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
export PYTHONPATH=src
python -m secrag.corpus sync                 # downloads 42 filings from the SEC, checks their hashes
python -m secrag.store build --variant v2h   # builds the search index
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
python -m secrag.store build --variant v1
python -m eval.bench.run_retrieval --split dev --configs baseline,dense_filter   # about 30 s
# Answers: about 25 minutes per system, needs Ollama. Saved runs are kept, so write to a new folder.
python -m eval.bench.run_answers --system baseline --split dev --out-dir eval/repro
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

- **One question in three is still handled wrongly**, mostly by refusing (35) and sometimes by a wrong
  answer (13 of 79 answers given). Check the cited row before using a figure.
- The claim check proves a figure is in the cited passage, not that it is the figure asked for.
- Small groups: 8 company comparisons, 14 year comparisons, 6 questions with no stated year.
- Questions follow templates or were drafted by a model, so real users will ask messier ones.
- Rounded answers count as wrong below three significant digits, for both systems.
- Times are from one Apple M4 laptop in normal use, one question at a time.
- 14 large US companies. The company list and period rules would need work for smaller filers.

## History

The first version covered six filings and 17 questions. Its headline, 0.91 section-level retrieval, turned
out to be close to what random chunks of the right company score (0.83). Its numbers and the audit
are kept in [docs/baseline](docs/baseline/README.md).

## License

MIT, see [LICENSE](LICENSE). Filings are public documents from SEC EDGAR.
