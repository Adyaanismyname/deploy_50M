# Scaling experiments (Phase 8)

All runs are on one MacBook: Docker Desktop with 10 CPUs and 8 GB, k6 on the Mac itself. Docker Desktop runs about 3 times slower than a native Linux host (ADR 7), so read the ratios between setups, not the absolute numbers. Every request asks for 64 new tokens from the same 9-token prompt, with `"stream": false`, so latency is the whole request.

Reproduce: `loadtest/scaling.sh exp1` to `exp5` (results land in `loadtest/results/`), then `uv run --with matplotlib python loadtest/charts.py` for the charts. Experiments 1, 2, 3 and 5 run against plain containers with a fixed CPU limit (`docker run --cpus`), with the kind cluster stopped; experiment 4 runs on the kind cluster.

A k6 user sends its next request as soon as the last one ends. After a failed request it waits 1 s, so "rejected" is the share of attempts that failed, with clients backing off.

## 1. Concurrency on one pod

One container with the pod's settings (2 CPUs, 2 workers, batching on), 60 s at each level.

![](scaling/exp1_concurrency.png)

| Users | Tokens/s | p50 | p95 | p99 | Rejected |
|---|---|---|---|---|---|
| 1 | 44 | 1.4 s | 1.6 s | 1.8 s | 0% |
| 3 | 49 | 3.8 s | 5.1 s | 5.7 s | 0% |
| 10 | 83 | 8.0 s | 8.8 s | 9.2 s | 0% |
| 50 | 98 | 21.7 s | 23.1 s | 24.0 s | 74% |
| 100 | 95 | 22.4 s | 26.4 s | 27.5 s | 96% |

A pod tops out at about 100 tokens/s, about 1.5 requests of 64 tokens per second. Up to that point more users mean more throughput, because the batcher decodes their sequences together, but each user waits longer for a full reply. Past 32 running and 32 waiting requests the pod turns the rest away, and the requests it does serve take over 20 s, close to the 30 s timeout. The KEDA target of 6 in-flight requests per pod sits between the 3 and 10 user rows, where the whole reply still comes back in under 9 s.

## 2. Continuous batching vs one request per slot

The same 2 CPUs: `WORKERS=2` with batching, against `BATCHING=0 MAX_CONCURRENT=2` (two requests at a time, 2 threads each).

![](scaling/exp2_batching.png)

| Users | Batching tokens/s | Per slot tokens/s | Batching p95 | Per slot p95 | Batching rejected | Per slot rejected |
|---|---|---|---|---|---|---|
| 1 | 45 | 45 | 1.5 s | 1.5 s | 0% | 0% |
| 4 | 66 | 44 | 4.3 s | 4.8 s | 0% | 46% |
| 16 | 92 | 45 | 12.3 s | 4.8 s | 0% | 90% |
| 32 | 107 | 44 | 22.0 s | 4.8 s | 0% | 97% |

With one user they are the same. Without batching the pod is stuck at 44 tokens/s whatever the load and already refuses almost half the requests at 4 users. Batching serves 2.4 times as many tokens at 32 users and refuses none, at the price of slower replies when the batch is full. The flat 4.8 s p95 of the per-slot server is not a strength: it only counts the few requests that got a slot. This confirms ADR 7 on the pod's real size (2 CPUs instead of the 10 cores measured there, 2.4 times instead of 2.9).

## 3. Many small pods vs a few big ones

8 CPUs in total, split three ways, one worker per CPU in each (the same ratio as the pod), and k6 spreading users evenly over the containers.

![](scaling/exp3_pod_shapes.png)

| Shape | Tokens/s at 32 users | p95 at 32 | Tokens/s at 64 users | p95 at 64 |
|---|---|---|---|---|
| 4 pods × 2 CPUs | 250 | 9.6 s | 271 | 18.5 s |
| 2 pods × 4 CPUs | 227 | 13.0 s | 270 | 17.7 s |
| 1 pod × 8 CPUs | 233 | 12.6 s | 257 | 20.2 s |

The shape barely matters. Throughput is within 10% across the three, inside the run-to-run noise of this laptop (ADR 3), and no shape wins on latency at both loads. So we keep small pods of 2 CPUs: KEDA can add capacity in smaller steps, they fit on more nodes, and losing one pod loses a quarter of the capacity instead of all of it.

Four times the CPUs gave about 2.8 times the throughput of experiment 1 (271 against 98 tokens/s), not 4 times. k6 shares the Mac's CPUs with Docker, and Docker Desktop's CPUs are probably not all equally fast; this needs a Linux host to separate.

## 4. Autoscaling under a ramp

The kind cluster from Phase 6 with KEDA (target 6 in-flight plus waiting requests per pod, 1 to 4 pods) and the Prometheus and Argo stacks running. `loadtest/ramp.js` runs inside the cluster: 4 users for a minute, up to 24 over 3 minutes, 24 for 3 minutes, down to 2, then 2 for 4 minutes. The script then waits 10 more minutes to watch the scale-down. The curves come from the in-cluster Prometheus, 15 s apart.

![](scaling/exp4_autoscaling.png)

- 1,837 requests and none failed, in k6 and in the server's 5xx count. Whole streamed replies of 64 tokens had a p95 of 10.2 s.
- First-token p95 peaked at 0.9 s with 24 users, under half the 2 s SLO.
- Pods went from 1 to 2, 3 and 4 at about 2, 3 and 4 minutes, following the load. 22 requests in flight and waiting is 3.7 pods' worth of the target, so the cluster settled on the maximum of 4.
- New pods were ready 8, 10 and 17 s after Kubernetes created them. Experiment 5 shows the container itself is ready in about 3 s; the rest is scheduling, container start and the 5 s readiness probe interval. So most of the 4 minutes to reach 4 pods is the ramp itself and the chain from Prometheus scrape to KEDA to the HPA, not pod start-up.
- At 4 pods the cluster served about 3.3 requests per second, about 210 tokens/s. That is below experiment 3's 271 tokens/s for the same 4 × 2 CPUs, since here the monitoring and Argo pods and k6 share the same Docker VM.
- Load fell at about 8 minutes. After KEDA's 120 s stabilization window the pods went from 4 to 1 within a minute and stayed there for the remaining 12 minutes.

## 5. Cold start

Time from `docker run` to the first `200` from `/ready`, which includes loading the model and one warm-up generation. Five runs each, image already on the machine.

![](scaling/exp5_cold_start.png)

| Variant | Image size (compressed) | Median | Range |
|---|---|---|---|
| Weights mounted from the host (current setup) | 122 MB | 2.88 s | 2.64 to 3.75 s |
| Weights baked into the image | 257 MB | 2.40 s | 2.40 to 2.65 s |

Baking the weights in starts about 0.5 s faster and more evenly, because the model no longer comes through Docker Desktop's file sharing, but it doubles the image. On a real cluster a new node has to pull those extra 135 MB before the pod can start, which costs more than the 0.5 s saved, unless the image is already cached on the node. That pull is not measured here, since the image was local. "Downloaded at start" from the plan was not measured either: the ONNX model is not published on the Hugging Face Hub, only the safetensors.

Either way the model is ready within 4 s of the container starting, so the start-up time of a new pod is set by Kubernetes, not by the model (experiment 4).

Image sizes here are the compressed sizes; `docker images` shows 501 MB on disk for the current image.

## Native cross-check (one 10-core Mac, no Docker)

The experiments above run under Docker Desktop, which is about 3 times slower than native. To see how far off that is, the same server was started with `uvicorn` on the host (batching on, default 4 workers, streaming replies, 64 tokens, 40 s per level, `loadtest/sweep.py 1,3,10,50,100 40s`; the kind cluster idle in the background):

| Users | Requests/s | Tokens/s | p95 | Failed |
|---|---|---|---|---|
| 1 | 2.09 | 134 | 0.51 s | 0% |
| 3 | 4.67 | 299 | 0.66 s | 0% |
| 10 | 8.08 | 517 | 1.50 s | 0% |
| 50 | 14.03 | 898 | 3.80 s | 0% |
| 100 | 22.91 | 925 | 6.02 s | 37% |

- Throughput stops near 900 tokens/s on 10 cores, about 90 per core. The Docker pod of experiment 1 reaches about 100 on 2 CPUs, about 50 per CPU, so Docker Desktop costs roughly half here, not the 3 times quoted in ADR 7. The two setups also differ (4 workers against 2, streaming against `"stream": false`, k6 competing for the same CPUs), so treat the ratio as rough.
- Without batching the same machine gave 128, 300 and 367 tokens/s at 1, 3 and 10 users, against 134, 299 and 517 with it (41% more at 10 users), which agrees with experiment 2.
- `docs/cost.md` sizes machines from this table, since it is the closest to a real host.

