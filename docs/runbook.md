# Runbook

For whoever runs the service. The public page needs none of this: it is static files and has no server.

## Start

| Need | Command |
|---|---|
| Local, own corpus | `python -m secrag.corpus sync`, then `python -m secrag.store build --variant v2u` and `python -m secrag.factstore build`, then `uvicorn secrag.api:app --app-dir src --no-proxy-headers --port 8123` |
| Container | `docker compose up --build` |
| Check a build without a corpus, a model or a key | `docker run -p 8000:8000 -e SECRAG_FIXTURES=1 -e LLM_PROVIDER=none secrag` |

`/health` answers as soon as the process is up. `/ready` turns 200 when the index, the tagged facts and the model
provider can serve a question, and otherwise lists the reasons. Route traffic on `/ready`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `gemini` if a key is set | `ollama`, `gemini` or `none`. With `none`, verified figures still work and other questions return passages |
| `RATE_LIMIT_PER_MIN` | 20 | Questions per minute and client address. 0 turns the limit off |
| `GENERATION_CONCURRENCY` | 1 | Model calls at a time. Verified figures read by rule do not wait for it |
| `GENERATION_WAIT_S` | 30 | How long a question waits for a free model before it gets `busy` |
| `TRUST_PROXY` | off | Set to 1 only behind a proxy that appends to `X-Forwarded-For` |
| `LOG_QUESTIONS` | off | Questions are not logged unless this is 1 |

## When something is wrong

| `/ready` or error code | Cause | Do |
|---|---|---|
| `index is still loading` | Start-up, about 10 to 30 s | Wait |
| `index is missing` / `stale` | No index, or it was built from another corpus or code version | Rebuild with the command in the message |
| `fact store is missing or stale` | The facts file is absent, damaged (its hash differs) or from another corpus | `python -m secrag.factstore build` (about a minute) |
| `index does not match the corpus manifest` | Filings were updated while the service ran | Rebuild both, restart |
| `provider_unavailable`, `provider_timeout` | Model server down or slow | Check `ollama ps`. Verified figures keep working |
| `busy` | All model slots taken for 30 s | Retry after 10 s, or raise `GENERATION_CONCURRENCY` if memory allows |
| `rate_limited` | Client over its limit | The reply says how long to wait |
| `internal` | A bug | Find the `request_id` in the log. The log holds the error type and place, never the question |

## Refresh the filings

1. Set `SEC_USER_AGENT` to a name and contact address. The SEC asks for this and refuses anonymous clients.
2. `python -m secrag.corpus update` downloads new annual reports at no more than 5 requests a second and updates
   `corpus/manifest.json` with each file's hash and download date.
3. If a company is new, add the names people use for it to `corpus/aliases.json`, as for the ones there. Without a name the
   system answers that no filing is held for that company.
4. Rebuild both stores, then run `pytest -q`.
5. `python -m secrag.site` rewrites the public files. A test fails if they do not match the code.
6. Restart. The coverage panel shows the newest filing date and the download date.

If the SEC answers 403, stop. Do not retry in a loop or change the name to get around it.

## Roll back

The service keeps no state beyond the index folder. Check out the earlier commit, rebuild both stores (or restore
the saved `data/index`), and restart. The public page rolls back by reverting the commit on `main`.

## Watch

Each request writes one JSON line: `status`, `reason`, `duration_ms`, `verification`, `model`, `rejected_claims`.
Worth an alert: `/ready` not 200 for five minutes, more than 5% of requests with status 5xx, or a jump in the
share of `insufficient` answers after a corpus update, which usually means a company changed its tags.
