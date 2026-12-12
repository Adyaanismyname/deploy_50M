# Service level objectives

These are starting targets. Adjust them after measuring on the real cluster (Phase 8).

| SLO | Target | Measured by |
|---|---|---|
| Availability | 99.5% of `POST /v1/generate` requests return a non-5xx response over 30 days | `http_requests_total` |
| Latency | 95% of requests get their first token within 2 seconds | `generate_first_token_seconds` |

The error budget for availability is 0.5% of requests, about 3.6 hours of full outage per 30 days.

## What counts

- A `503 server is busy` counts as an error. The user did not get an answer, even though the server is shedding load on purpose.
- `401`, `413`, `422` and `429` do not count. They are the client's fault.
- Time to first token is used instead of whole-request time, because a reply can be 1 to 256 tokens long.

## Where 2 seconds comes from

Measured in Docker Desktop on a laptop (about 3 times slower than a native Linux host) with up to 32 requests at once: p50 0.34 s, p95 0.91 s, queue wait p95 under 10 ms. 2 seconds is more than twice that, and equals the longest a request waits for a free slot (`QUEUE_WAIT_S`) plus a typical first token. Phase 8 repeats this on the real cluster.

## Alerts

All alerts are in `observability/alerts/app.yaml` and link to a runbook in `docs/runbooks/`.

| Alert | Fires when | Severity |
|---|---|---|
| ErrorBudgetFastBurn | errors over 7.2% (14.4 times the budget) for 1 h and 5 min | page |
| ErrorBudgetSlowBurn | errors over 3% (6 times the budget) for 6 h and 30 min | ticket |
| HighFirstTokenLatency | p95 first token above 2 s for 5 min | page |
| ServiceDown | the app cannot be scraped for 1 min | page |
| CrashLoop | 3 or more restarts in 15 min | page |

The fast burn alert would spend 2% of the 30-day budget in one hour. Two windows have to agree, so a short spike alone does not page and a long-finished incident does not keep paging.

Phase 8 on the kind cluster (`docs/scaling.md`, experiment 4): with 24 users and KEDA scaling to 4 pods, first-token p95 peaked at 0.9 s and no request failed, so the 2 s target holds with room to spare.
