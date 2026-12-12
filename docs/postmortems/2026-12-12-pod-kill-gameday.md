# Postmortem: killing the only pod under load (game day)

Date: 2026-12-12 | Duration: about 3 s of refused connections, 7 s until the new pod was ready | Severity: would count against the SLO; no real users

This was a planned exercise on the kind cluster: one replica, 6 clients sending requests with no pause (k6, `loadtest/ramp.js`, a new connection each time) and `kubectl delete pod` on the only `distil` pod 50 s into a 150 s run.

## Summary
Deleting the single pod made the Service refuse connections until the replacement was ready. k6 recorded 6,732 failed requests out of 7,002, which looks like a 96% outage, but the clients do not wait between failures, so almost all of those are refused connections retried in a tight loop over about 3 seconds (13:27:55 to 13:27:58 UTC). Only 270 requests were completed in the whole 150 s run.

## Impact
No real users. For a real client with backoff, the effect is a few seconds of 503 or connection errors; one request also hit an i/o timeout about 30 s later (13:28:27), probably a connection still pointed at the dead pod. The new pod was Ready 7 s after the delete.

## Timeline (UTC)
| time | event |
|---|---|
| 13:27:55 | pod deleted; Service has no endpoints; connections refused |
| 13:27:58 | refusals stop in the k6 log |
| about 13:28:02 | new pod passes `/ready` (7 s after the delete, image already on the node) |
| 13:28:27 | one request times out |
| 13:29:39 | run ends (threshold report) |

## Root cause
Trigger: a deliberate pod delete. Weakness: the Deployment had a single replica (KEDA `minReplicaCount: 1`), so there was no other pod to take traffic. The PodDisruptionBudget (`minAvailable: 1`) only blocks evictions such as a node drain, not a direct delete, so it did not help here and would also block a drain of this node entirely.

## What went well
The replacement started by itself and the readiness probe kept traffic away until the model was loaded. No data was lost; nothing was stuck after recovery.

## What went badly
The run has no clean count of failed users, because the load generator retries without a pause; the failure rate is not a usable number. We did not check whether any alert fired, and the Phase 5 alert rules are only loaded in the compose stack, not in the cluster's Prometheus.

## Action items
| action | done |
|---|---|
| Set `minReplicaCount: 2` for anything that must survive a pod loss, and repeat this test to confirm the Service keeps serving | not done, not re-tested |
| Load the Phase 5 alert rules into the cluster Prometheus (PrometheusRule) | not done |
| Make the load test pause between failed requests, so error rates can be compared | not done |
