# Baseline (recorded 2026-12-25; metrics are not edited)

> Correction, 2026-12-26: the first version said `main` lacked the n=11 results. That came from a
> stale local copy. `main` (`921e32f`) publishes the same run (hit@5 0.46 is 0.455 rounded) and a
> static in-browser search demo at https://anoopibrampur.github.io/secrag/ over the original six
> filings. The retrieval code on `main` is the same as at `484e122`.

| | |
|---|---|
| Commit | `484e122` (branch `eval-refresh`); same retrieval code as `main` at `921e32f` |
| Corpus | 6 filings: AAPL 2025-10-31, AMZN 2026-02-06, JPM 2026-02-13, MSFT 2025-07-30, NVDA 2026-02-25, XOM 2026-02-18; 3,340 chunks |
| Retrieval | dense only, `bge-small-en-v1.5`, Chroma cosine, k=5, 1000-character chunks |
| Questions | `eval/questions.jsonl`, 17 rows: JPM 12, NVDA 3, MSFT 1, AMZN 1 |
| Environment | [environment.txt](environment.txt), Python 3.13, Apple M4 16 GB |
| Unit tests | 6 passed |

## Results

| Metric | Stored run, 2026-06 (n=11, 6 lost to quota) | Retrieval rerun, 2026-12 (n=17) |
|---|---|---|
| exact chunk hit@5 | 0.455 | 0.529 |
| section hit@5 | 0.909 | 0.941 |
| section hit@5 from **random chunks of the right company** | not measured | **0.830** |
| faithfulness / correctness (LLM judge) | 0.818 / 0.727 | not rerun |
| retrieval p50 / p95 | 112 / 187 ms | 30.5 / 174 ms |
| total p50 / p95 | 2.0 / 13.9 s | not rerun |

Raw files: [stored run](results_2026-06_gemini_n11.json), [retrieval rerun](legacy17_retrieval.json).
The rerun differs because it scores all 17 questions, including the 6 the stored run dropped.

## What is wrong

1. **The section metric says almost nothing.** 83% of JPMorgan chunks carry one label
   ("Item 15 - Exhibits"), and 12 of 17 questions are JPMorgan. Guessing random chunks of the right
   company scores 0.83, so the reported 0.91 is not evidence of good retrieval.
2. **Financial tables are shredded.** `extract_text` puts every cell on its own line, so a value is
   separated from its row label, column period and unit.
3. **Section labels are unreliable.** Cross-references and running page headers match the Item
   pattern: MSFT has 132 "sections", XOM 57.
4. **Chunk overlap never happens.** In `chunk._window`, `start = end if end > start` is always the
   first branch, so `CHUNK_OVERLAP` is dead code. The existing test does not catch it, and the
   README's explanation based on overlap was wrong.
5. **Evaluation stages are coupled.** A generation or quota failure also discards the retrieval
   score, and retrieval runs twice per question, once for the answer and once for scoring.
6. **Section matching ignores the filing year.** Only ticker and section are compared.
7. **Citations are not checked.** `[n]` markers are returned as the model wrote them.
8. **Provider errors surface as a bare HTTP 500.** `POST /api/query` failed that way on 2026-12-25
   after 20 seconds, while `/health` reported `ok`.

## Commands

    PYTHONPATH=src python -m pytest -q
    PYTHONPATH=src python -m secrag.index query "..."
    uvicorn secrag.api:app --app-dir src --port 8123
