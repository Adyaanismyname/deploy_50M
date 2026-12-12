# 1. Record architecture decisions

Status: accepted

We record each significant technical decision as a short ADR in this folder: the context, the decision and its consequences.

# 2. Copy model code instead of depending on the training repo

Status: accepted

`hybrid50m/model.py` and `core.py` are copied from Distil_50M_SLM. The training repo is not a package, and copying keeps CI free of cross-repo access. Changes to the model code must be synced by hand.

# 3. Golden set and eval gate metrics

Status: accepted

`eval/golden.json` was built once with the training repo's `prepare_bench` (seed 0, 250 items per task) and `wikitext_test()` (first 150k characters), and is never regenerated. Quality is zero-shot accuracy on four benchmarks plus WikiText bits-per-byte. Quality numbers are deterministic on CPU. Latency is not (about 25% spread between runs on one laptop), so the latency part of the gate needs a wide tolerance or a baseline measured on the CI runner.

# 4. Serve ONNX FP32 with a KV cache, not INT8

Status: accepted

The Phase 2 rule is that the chosen variant loses 1% quality or less. Measured on the golden set (WikiText bits/byte, LAMBADA accuracy and perplexity):

| Variant | Size | bits/byte | LAMBADA acc | LAMBADA ppl | 32 tokens p50 |
|---|---|---|---|---|---|
| ONNX FP32 | 223 MB | 1.531 | 17.6 | 755 | 218 ms |
| Dynamic INT8, per tensor | 57 MB | 1.590 | 10.8 | 1985 | 135 ms |
| Dynamic INT8, per channel | 57 MB | 1.59 | 10.8 | 1870 | 158 ms |
| Dynamic INT8, per channel, `lm_head` in FP32 | 70 MB | 1.59 | 11.3 | 1865 | 167 ms |
| Weight-only INT8 (MatMulNBits, 8 bit) | 72 MB | 1.531 | 17.2 | 754 | 834 ms |

Dynamic INT8 loses the same quality however it is set up, so the loss comes from quantizing activations, not from one sensitive layer. Weight-only INT8 keeps quality but its 8-bit kernel is 4× slower than FP32 on this CPU. We serve ONNX FP32. Static INT8 with calibration data is the untested next option, and it is only worth it if the 223 MB image size or the 218 ms latency becomes a problem. The weight-only and per-channel runs are not reproducible from the repo.

# 5. No micro-batching in the serving app

Status: superseded by ADR 7

The README planned an asyncio micro-batcher (`max_batch=16`, `max_wait=5ms`). That fits a model that answers in one pass. This model generates token by token with a KV cache, so batching means padding prompts, a cache per sequence and requests joining and leaving a running batch. The model is small, so we scale with more pods instead (Phase 6). Each request runs alone with `ORT_THREADS` threads, and Phase 8 compares threads per request against pods. We revisit this only if those load tests show a CPU limit that more pods cannot fix.

# 6. A bounded wait for a free slot instead of failing at once

Status: accepted

Only `MAX_CONCURRENT` generations run at once, because each uses the CPU for the whole request. Failing every extra request immediately made bursts fail with 503 even when a slot would free up in a fraction of a second. A request now waits up to `QUEUE_WAIT_S` (2 s) for a slot, and at most `MAX_WAITING` (4 × slots) requests wait, because each waiter holds a thread-pool thread (about 40). The health, ready, version and metrics endpoints are `async` so waiters cannot starve them. Measured on one laptop (5 slots, 64 tokens per request): 8 simultaneous requests all succeed in 1.45 s at worst, 32 simultaneous requests give 15 successes and 17 rejections, and throughput stays near 380 tokens/s throughout. Waiting longer would raise latency for everyone without adding capacity, so the way to serve more is more pods.

# 7. Continuous batching with one session per worker

Status: accepted

ADR 5 skipped batching as too much work for a small model. Measuring it showed otherwise: one decode step at batch 8 costs about 3.5 times a step at batch 1 but produces 8 tokens, because the 200 MB of weights are read once for all of them. A shared ONNX session across worker threads was much slower (407 tokens/s) than one session per worker (745), so each worker owns a session.

The graph takes a `lens` input (real cache entries per sequence) so sequences of different lengths can share a left-padded cache. A worker admits one new request per step (its prefill runs alone), drops finished or cancelled sequences between steps and trims padding nobody needs. `tests/test_batcher.py` checks that batched output equals unbatched PyTorch token for token with sequences of different lengths joining and leaving, and fails if the padding mask or the positions are broken. On the real model, 12 different prompts sent at once gave the same text as sent one by one.

Load test on this laptop (10 cores, 64 tokens per request, requests sent all at once):

| Setup | 16 at once | 32 at once | 64 at once |
|---|---|---|---|
| No batching, 5 slots | 15 served, 407 tokens/s | 15 served, 408 | 15 served, 401 |
| Batching, 2 workers | 16 served, 742 | 32 served, 815 | 35 served, 743 |
| Batching, 3 workers | 16 served, 841 | 32 served, 1037 | 48 served, 1163 |
| Batching, 4 workers | 16 served, 853 | 32 served, 1160 | 64 served, 1187 |

Four workers give 2.9 times the throughput and serve all 64 simultaneous requests. With few requests (4 at once) nothing changes, because each lands on its own worker. The cost is memory, about 225 MB per worker, and a slower reply per user when the batch is full. Inside Docker Desktop on this Mac the same load ran about 3 times slower (371 tokens/s at 32 at once), which is the Linux VM and not the server, so the real numbers come from Phase 8 on a Linux host. `BATCHING=0` keeps the old path.

# 8. Eval gate thresholds, pinned weights and the CI baseline

Status: accepted

The gate fails a PR when the served model (ONNX FP32 with KV cache) gets worse than the baseline: any of ARC-Easy, HellaSwag, SciQ or LAMBADA accuracy more than 3 points lower (250 items per task give about 3 points of noise), WikiText bits-per-byte more than 0.02 higher (about 1.3%), or p95 latency for 32 tokens more than 50% higher. Latency is only compared when the baseline came from the same kind of machine (`machine` field), because a laptop baseline says nothing about a CI runner.

The Hugging Face revisions of the model and the tokenizer are pinned in `weights.env`, so a new model has to arrive through a PR that changes the pin and the baselines, and the gate runs on that PR.

Findings from the first CI runs: quality on the x86 Linux runner was identical to the Mac to the last digit, so the quality baseline is portable. The runner (2 CPUs) takes 438 ms at p95 where the laptop takes 205 ms, so latency has its own baseline, `eval/baseline_ci.json`, taken from a CI run. The dynamic INT8 model from ADR 4 fails the gate on two counts (LAMBADA down 6.8 points, bits-per-byte up 0.062). Trivy found fixable HIGH vulnerabilities in the pinned Debian base image, so the Dockerfile runs an OS package upgrade; since the base image is pinned by digest, Dependabot proposes newer digests.

Proof: PR #2 switched the gated model to dynamic INT8 and the gate blocked it (LAMBADA 17.6 to 11.8, bits-per-byte 1.531 to 1.592); the PR was closed without merging. PR #1, with the same gate and the correct model, passed and its p95 latency was 472 ms against the 438 ms baseline. One side finding for ADR 4: on the x86 runner the INT8 model took 121 ms at p95 where FP32 takes 438 ms (3.6 times faster), while on the Mac the gain was only 1.5 times. INT8 may be worth another look on x86 with better quantization, since the quality loss is the only thing that rules it out.

# 9. Observability stack, SLOs and no tracing

Status: accepted

Prometheus, Alertmanager, Loki (with Alloy as the shipper) and Grafana run in the compose file next to the app. Alloy mounts the Docker socket read-only, so it is for local development only, and it keeps only containers of this compose project (an unfiltered first version also read the logs of unrelated containers on the laptop). On the cluster, Phase 6 uses the Helm stack instead.

OpenTelemetry tracing from the README is not built. It needs a collector and a trace store to show the stages of one request, and the new `queue_wait_seconds` and `inference_seconds` histograms plus the `generate` log line already give that breakdown. Add it if a request-level view is ever needed.

The SLO latency target (first token under 2 s for 95% of requests) comes from a load test in Docker Desktop, up to 32 requests at once: p50 0.34 s, p95 0.91 s. Phase 8 measures it again on the real cluster.

Fault tests on the compose stack, each seen in Prometheus and Alertmanager: throttling the app to 0.3 CPUs under 24 parallel clients pushed first-token p95 to 5 s (the top histogram bucket) and HighFirstTokenLatency fired after its 5 minutes; shrinking capacity to one slot (22497 requests refused, 30 served) fired ErrorBudgetFastBurn and ErrorBudgetSlowBurn within a minute; three restarts in a row fired CrashLoop; stopping the app fired ServiceDown after 1 minute. All 14 dashboard queries return data.

# 10. Kubernetes on kind, scaling on in-flight requests

Status: accepted

Phase 6 runs on a local `kind` cluster. The ONNX weights are generated, not published, so pods read them from a hostPath that kind mounts from `./weights`; a real cluster needs the weights baked into the image or pulled from a bucket, which is decided when the Oracle cluster exists.

KEDA scales on `sum(generate_in_flight + generate_waiting)` from Prometheus instead of CPU: a pod can be saturated (every slot busy, requests waiting) before CPU says so, and the waiting count is what turns into 503s. Each pod asks for 2 CPUs and has 2 workers, so four replicas fit on the 10 CPUs of the Docker VM. Scale-up took about 4 minutes from 1 to 4 pods (Prometheus scrape every 5 s, KEDA polling, pod start); scale-down waits 120 s after the load drops and then removes one pod every 15 s. A burst shorter than the scale-up time is absorbed only by the bounded queue and 503s.

Result of the ramp test (24 clients, 12 minutes): first-token p95 0.41 s with 100% under 2 s, no failed requests. The metrics came from the in-cluster Prometheus.

Not done: Sealed Secrets (the API key is a plain Secret created by hand and kept out of git), Ingress and TLS (nothing to expose on kind), the CPU HPA fallback (KEDA's own fallback setting was not configured either), and the tag bump in `release.yml`.

# 11. Canary by pod count, analysed on Prometheus

Status: accepted

Argo Rollouts replaces the Deployment. With no ingress or service mesh, traffic is split by the number of pods behind the Service, so the 25% and 50% steps are rounded to whole pods; exact 10/50/100 needs a traffic router and comes with the Oracle cluster. The Service balances per connection, so a client that keeps its connection open stays on the old pods: the first test promoted a slow release because k6 reused connections and the canary got no traffic. The load test now opens a new connection per request, and the analysis fails when the canary has no data (an empty result used to pass). The analysis also waits 60 s before its first check, since a canary with under a minute of scrapes aborted a good release.

Test: with 6 clients, release v1 passed both analysis steps. Release v2 (CPU limit 200 m) had a canary first-token p95 of 5 s, failed the first analysis and was rolled back without anyone touching it. The error-rate check stayed at 0 for the slow release, so only the latency check caught it.

# 12. ArgoCD polls the public repo; the release workflow commits the image tag

Status: accepted

ArgoCD runs in the cluster and polls the repo, so it needs no credentials (the repo is public) and no inbound webhook; a webhook would only shorten the up to 3 minute delay and needs a public endpoint. The Application ignores `spec.replicas` of the Rollout, since KEDA owns it. The `distil-keys` Secret is not in Git, so ArgoCD does not manage it.

`release.yml` now has contents write permission and, on pushes to `main`, commits the new `sha-<commit>` tag to the overlay. Pushes made with the workflow token do not trigger workflows, so this does not loop. The tag points to an image built from the commit before the bump, which is the one that was just pushed.

Test on kind: syncing the image change promoted through the canary; a broken release committed to the branch was rolled back by the analysis, and `git revert` restored the good one. The cluster used the image loaded into kind, because the GHCR package was private when tested.

# 13. Drift check on Prometheus histograms, no automatic retraining

Status: accepted

The plan for Phase 9 logged a sample of predictions to a store, ran Evidently weekly and started a Kaggle retrain when drift crossed a threshold. Two parts of that do not fit this project. The server never keeps prompt text (Phase 3), so a retrain would train on the same data as before and give essentially the same model; it would be a loop with nothing new going into it. And the measurements worth watching for a text generator (prompt length, reply length, why generation stopped) are already counted per request, so Prometheus can hold their distributions without a new store.

So the server exports those three as histograms and a counter, and `observability/drift.py` compares a window of them with a saved baseline using the population stability index, the usual score for this: under 0.1 no change, 0.1 to 0.25 worth watching, 0.25 or more drift. It runs by hand or from any scheduler with `make drift`; Prometheus keeps 15 days by default, enough for a weekly check.

Test on the compose stack: normal traffic against a normal baseline scored at most 0.024. Shifted traffic (code, long documents, French and Urdu) scored 17.2 on prompt length, while reply length and stop reason stayed below 0.05, because the token cap keeps replies the same length. Input measurements are what caught it.

Retraining comes back if there is new data to train on, for example prompts users choose to share. A retrained model would then go through the existing eval gate and canary like any release, so nothing in serving needs to change for it.
