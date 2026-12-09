# Error budget burn (ErrorBudgetFastBurn, ErrorBudgetSlowBurn)

More than 0.5% of `/v1/generate` requests return 5xx. Most 5xx here are 503 "server is busy".

1. Open the Grafana dashboard (http://localhost:3000 locally), panel "Requests per second by status". Which 5xx is it: 503 (too much traffic) or 500 (a bug)?
2. If 503: check "Running and waiting requests". Capacity is full. Add pods (Phase 6 autoscaling does this), or raise `MAX_BATCH` / `WORKERS` if CPU is free.
3. If 500: read the app logs in Grafana (`{service="app"} | json`) for the `request_id` of a failing request and its `generate` event with `finish_reason: error`.
4. If it started right after a release: roll back (see the bad model rollback runbook once Phase 10 adds it; until then redeploy the previous image tag).
