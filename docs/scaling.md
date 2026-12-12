# Scaling experiments (single machine, trimmed Phase 8)

Everything here ran on one laptop (10 cores, native, no Docker) with the server started by `uvicorn`, 64 new tokens per request, a fresh connection for every request, and 40 s per level. The kind cluster was idle in the background. Reproduce with `loadtest/sweep.py 1,3,10,50,100 40s` against `localhost:8001`.

Not done on purpose: many small pods against a few big ones, and multi-node runs. They need more than one machine, and a single laptop would only measure CPU contention between pods.

## 1. Concurrency, batching on (default)

| users | req/s | tokens/s | p50 s | p95 s | p99 s | failed | first token p95 (bucket) |
|---|---|---|---|---|---|---|---|
| 1 | 2.09 | 134 | 0.46 | 0.51 | 0.54 | 0.0% | <= 0.05 s |
| 3 | 4.67 | 299 | 0.62 | 0.66 | 0.79 | 0.0% | <= 0.05 s |
| 10 | 8.08 | 517 | 1.25 | 1.50 | 1.59 | 0.0% | <= 0.1 s |
| 50 | 14.03 | 898 | 3.47 | 3.80 | 4.06 | 0.0% | <= 0.25 s |
| 100 | 22.91 | 925 | 5.04 | 6.02 | 6.47 | 36.8% | <= 0.5 s |

Throughput stops growing at about 900 tokens/s, between 50 and 100 users. At 100 users the bounded queue refuses 37% of requests with 503. The rejected requests are fast, so the latency percentiles at that level describe only the requests that were served. The first-token SLO (95% under 2 s) holds at every level, including 100 users, because first-token time is the part the queue protects; it is the whole request that gets slower.

Conclusion: one 10-core machine serves about 50 users at 64 tokens each with no errors, and a user count above that needs another replica, not a bigger queue.

## 2. Threads against micro-batching

Same machine, same harness, `BATCHING=0` (one request per slot, 5 slots, no shared decode step):

| users | req/s | tokens/s | p95 s | failed |
|---|---|---|---|---|
| 1 | 2.00 | 128 | 0.53 | 0.0% |
| 3 | 4.69 | 300 | 0.67 | 0.0% |
| 10 | 5.76 | 367 | 1.82 | 0.0% |
| 50 | 554 (rejections) | 223 | 0.05 | 99.4% |

With one or three users there is no difference, since there is nothing to batch. At 10 users batching serves 41% more tokens per second (517 against 367) with a lower p95 (1.50 s against 1.82 s). At 50 users the unbatched server has 5 slots and rejects 99% of requests, while the batched one serves all of them. Batching is what makes one machine usable for more than a handful of users, which matches ADR 7.

## 3. Autoscaling under a ramp

Measured on kind in Phase 6, see ADR 10: 1 to 4 replicas in about 4 minutes, back to 1 about 10 minutes after the load fell, first-token p95 0.41 s. Those numbers come from Docker Desktop, which is about 3 times slower than native, so they show the behavior and not the capacity.

## 4. Cold start

Time from starting the process until `/ready` returns 200, three runs each:

| where | seconds |
|---|---|
| native `uvicorn` | 2.3, 2.0, 2.0 |
| Docker container, weights mounted | 7.2, 5.9, 4.3 |

The weights (223 MB) are mounted and not in the image, so the start is mostly loading the ONNX file once per worker. The image is 501 MB; on the kind cluster the first start of a new tag was dominated by pulling it, about 2 to 3 minutes in the Phase 7 test, which is not part of the table. A new pod on a node that already has the image is ready in seconds, which is why a pod kill recovers quickly (see the post-mortem in `docs/postmortems/`). Weights baked into the image would make every new tag slower to pull; a download at start would add to the start time. Neither was measured.

## What these numbers do not show

One machine, one model size, one prompt, no GPU, no network between client and server (k6 and the server share the laptop's CPU), and no real traffic. Use them to size replicas (`docs/cost.md`), not as a benchmark of the model.
