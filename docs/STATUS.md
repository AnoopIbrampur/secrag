# Status: paused 2026-12-26

Work in progress. No retrieval method has been scored on the new benchmark yet, and no improvement
is claimed.

Done and reviewed: baseline report, XBRL facts, parser v2, chunker v2, scope, grounding, providers,
answer pipeline.

Written, not yet reviewed: `corpus.py` (pinned sync), `store.py`, `retrieve.py`, `api.py`, `obs.py`,
CI, Docker (image never built), `eval/bench/{build,match,validate,metrics,run_retrieval}.py`.

Benchmark `eval/bench/v1` is a **draft and not frozen**. Prose rows are not merged and have had no
independent check. No retrieval has been run against it.

## Resume
    uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -r requirements.txt
    PYTHONPATH=src .venv/bin/python -m secrag.corpus sync
    PYTHONPATH=src .venv/bin/python -m secrag.facts build
    PYTHONPATH=src .venv/bin/python -m pytest -q
    for v in v1 v2 v2h; do PYTHONPATH=src .venv/bin/python -m secrag.store build --variant $v; done
Then: merge and check prose rows, freeze the manifest, commit it, run dev ablations.
Latency must be measured on an idle machine.
