# deploy-50M — production MLOps for a distilled 50M-parameter model

Everything a company needs to take a model from training to production: training, evaluation, optimization, serving, CI/CD, observability, autoscaling, progressive delivery, monitoring and retraining. **It runs on free tools only: $0 a month.**

> Status: planning. Each phase below lists what it produces and a measurable **"done when"** condition. Result tables say `TBD` until they are measured, and no numbers are filled in until then.

---

## 1. Goals and non-goals

**Goals**
- Serve a distilled ~50M-parameter model behind a secure, versioned API on CPU.
- Block a bad model from reaching production automatically (an eval gate in CI).
- Scale out with traffic, roll out new versions gradually, and roll back with one command.
- Show the work with numbers: model size, latency, throughput and quality, before and after each change.

**Non-goals**
- GPU serving, or models that don't fit on one CPU (not affordable at $0; see §9).
- Kubeflow, KServe, Seldon, Istio or feature stores. They are too heavy for one model, and the reasons are written down in `docs/adr/`.

---

## 2. Architecture

```
            ┌──────────── Training (Kaggle, free GPU) ────────────┐
            │ distill / fine-tune → evaluate → push to HF Hub      │
            └───────────────────────────┬──────────────────────────┘
                                        │ model vX.Y (versioned, with model card)
                                        ▼
GitHub ──► GitHub Actions: lint → tests → EVAL GATE → ONNX+INT8 → build → scan → push GHCR
                                        │ bumps image tag in deploy/
                                        ▼
                          ArgoCD (GitOps) syncs cluster
                                        ▼
       ┌──────────────── Kubernetes (kind locally → k3s on Oracle Free) ────────────────┐
       │ Ingress (rate limit, TLS) → Argo Rollouts canary → Deployment (N pods)          │
       │   pod: FastAPI + ONNX Runtime + micro-batcher   ◄── KEDA scales on queue/p95    │
       │ Prometheus · Grafana · Loki · Alertmanager · OpenTelemetry                      │
       └───────────────┬────────────────────────────────────────────────────────────────┘
                       │ sampled, PII-scrubbed predictions
                       ▼
           Drift report (Evidently, weekly cron) ──► retrain trigger ──► Kaggle
```

---

## 3. What a company needs, and where this repo covers it

| Need | How this repo covers it | Phase |
|---|---|---|
| Reproducible training | Kaggle notebook + pinned dependencies + fixed seeds + logged config | 1 |
| Model registry and versioning | Hugging Face Hub with semver tags and a model card | 1 |
| Evaluation and quality bar | Golden test set + `baseline.json` + eval gate in CI | 1, 4 |
| Inference optimization | ONNX export + INT8 quantization + benchmark table | 2 |
| Serving API | FastAPI, `/v1/predict`, `/health`, `/ready`, `/metrics` | 3 |
| Concurrency and throughput | Thread pool + semaphore, then micro-batching | 3 |
| API security | API keys, rate limiting, input validation, request size limits | 3 |
| Containerization | Multi-stage, multi-arch (amd64/arm64), non-root Docker image | 4 |
| CI/CD | GitHub Actions: lint, tests, eval gate, build, push | 4 |
| Supply-chain security | Trivy image scan, SBOM (Syft), Dependabot, pinned base images | 4 |
| Metrics, logs, traces | Prometheus, Loki, OpenTelemetry, Grafana dashboards as code | 5 |
| SLOs and alerting | SLO definitions + Alertmanager rules + runbooks | 5 |
| Orchestration | Kubernetes: kustomize base + overlays | 6 |
| Autoscaling | KEDA on queue depth / p95 latency; HPA as fallback | 6 |
| Secrets management | Sealed Secrets (no plaintext secrets in git) | 6 |
| GitOps | ArgoCD watches `deploy/`; rollback = `git revert` | 7 |
| Progressive delivery | Argo Rollouts canary with automatic analysis on Prometheus | 7 |
| Capacity planning | k6 load tests + scaling experiments in `docs/scaling.md` | 8 |
| Model monitoring | Prompt length, reply length and stop reason as metrics, PSI drift check against a baseline | 9 |
| Continuous training | Not built: no new training data to retrain on (ADR 13) | 9 |
| Privacy | PII scrubbed before anything is logged; set retention period | 3, 9 |
| Incident response | Runbooks, postmortem template, rollback procedure | 10 |
| Decision records | ADRs in `docs/adr/` | all |

---

## 4. Phases

Each phase ends with something working and measured. Phases 1–5 make a project you can already show people; phases 6–10 make it production-grade.

### Phase 0: Foundations (about 0.5 day)
- Repo structure (§6), `pyproject.toml` with pinned versions, `Makefile` (`make train/eval/serve/test/load`).
- pre-commit: ruff, black, mypy, detect-secrets.
- `docs/adr/0001-record-architecture-decisions.md`.

**Done when:** `make test` passes on a fresh clone and CI runs on every PR.

### Phase 1: Model and evaluation (done)
- The model is already trained: weights come from the Hugging Face Hub (`adyaanahmed/Distil_50M_SLM`) and the training code lives in the `Distil_50M_SLM` repo. Nothing is trained here.
- Golden set: `eval/golden.json`, frozen. 980 zero-shot items (ARC-Easy 250, HellaSwag 250, SciQ 230, LAMBADA 250) plus 150k characters of WikiText test for bits-per-byte.
- `eval/run_eval.py` writes `eval/baseline.json` (quality, size, latency) for the instruction-tuned model, which is the one we serve.

**Done when:** anyone can run `make eval` and get the same numbers as `baseline.json` (within noise).

### Phase 2: Optimization (done)
- `optimize/cached.py` runs the model with a KV cache (`CachedLM`). `optimize/export_onnx.py` exports it to ONNX with the cache as inputs and outputs, and `optimize/quantize.py` makes the dynamic INT8 version. `make optimize` runs everything and evaluates each file on the golden set.

Latency is the time to generate 32 tokens from a prompt of about 100 tokens, one request at a time, on 8 CPU threads of a laptop. It varies by about 25% between runs, so read the ratios, not the exact milliseconds.

| Variant | Size | p50 latency | p95 latency | WikiText bits/byte | LAMBADA acc | Δ vs FP32 |
|---|---|---|---|---|---|---|
| PyTorch FP32, no cache | 103 MB (fp16 file) | 1698 ms | 1830 ms | 1.531 | 17.6 | — |
| PyTorch FP32, KV cache | 103 MB (fp16 file) | 585 ms | 638 ms | 1.531 | 17.6 | 0 |
| **ONNX FP32, KV cache** | 223 MB | 218 ms | 221 ms | 1.531 | 17.6 | 0 |
| ONNX INT8 (dynamic), KV cache | 57 MB | 135 ms | 145 ms | 1.590 | 10.8 | +3.9% bits/byte, −6.9 points LAMBADA |

**Chosen for serving: ONNX FP32 with KV cache**, 7.8× faster than the uncached PyTorch loop with identical output. Dynamic INT8 is faster and 4× smaller but loses far more than 1% (see ADR 4).

**Done when:** the table is filled in, and the chosen variant loses ≤1% quality (or whatever threshold is recorded in an ADR).

### Phase 3: Serving (done)
- FastAPI app in `app/`: `POST /v1/generate` (streams tokens over SSE, or returns JSON with `"stream": false`), `/health`, `/ready`, `/metrics`, `/version`. Sampling options: `temperature`, `top_k`, `repetition_penalty`, `max_new_tokens`.
- It serves the ONNX FP32 model with the KV cache (ADR 4). The model is loaded once at startup, and `/ready` only returns 200 after a warm-up generation. The server needs only `onnxruntime` and `numpy`, not PyTorch.
- Concurrency: continuous batching (`app/batcher.py`, ADR 7). `WORKERS` workers (default cores / threads - 1), each with its own ONNX session of `ORT_THREADS` threads (default 2), decode up to `MAX_BATCH` (default 16) sequences together. A new request joins a running batch between two steps and a finished one leaves it. `BATCHING=0` switches back to one request per slot (`MAX_CONCURRENT` slots, default cores / threads). A request over capacity waits up to `QUEUE_WAIT_S` (default 2 s) for a free slot, at most `MAX_WAITING` requests wait, and anything else gets `503` with `Retry-After`. `generate_waiting` and `generate_in_flight` in `/metrics` are the queue depth and load for autoscaling. Each worker holds its own copy of the model in memory (about 225 MB).
- Security: `X-API-Key` header (keys from the `API_KEYS` environment variable, the server will not start without it), per-key rate limit, Pydantic validation, a 2000-character prompt limit plus a check against the 512-token context, a 16 KB body limit, and a generation timeout (`REQUEST_TIMEOUT_S`, default 30).
- Logs: JSON lines with `request_id`, `model_version` and `latency_ms`. The prompt text is never logged, only its token count.
- Graceful shutdown: on SIGTERM uvicorn stops accepting connections and lets running generations finish (up to 30 s).
- `deploy/Dockerfile` and `deploy/docker-compose.yml` run it as a non-root user, with the weights mounted from `weights/`.

**Done when:** `docker compose up` serves requests, the tests cover the happy path plus validation, auth and overload, and `/metrics` is live. All met: `make weights && make serve`, then call it with `API_KEYS` (default `dev-key` locally).

### Phase 4: Container and CI/CD (done)
- `deploy/Dockerfile`: slim, non-root, `HEALTHCHECK`, base images pinned by digest, OS packages upgraded at build time (the Trivy scan found fixable HIGH findings in the unpatched base). Built for amd64 and arm64 by the release workflow.
- `.github/workflows/ci.yml` (on every PR), three jobs:
  1. `test`: lint, type check and unit tests.
  2. `eval-gate`: downloads the pinned weights, exports the ONNX model, runs the golden set and compares it with the baseline using `eval/gate.py` (ADR 8). It fails if any benchmark drops more than 3 points, if WikiText bits-per-byte rises more than 0.02, or if p95 latency rises more than 50%.
  3. `image`: builds the image, runs Trivy (fails on fixable HIGH or CRITICAL findings) and writes an SBOM with Syft.
- `.github/workflows/release.yml` (on push to `main` and on `v*` tags): builds amd64 and arm64 and pushes to GHCR as `:<git-sha>` and `:<semver>`. The step that bumps the tag in `deploy/k8s/overlays/*` comes with Phase 6, when those files exist.
- Weights are pinned in `weights.env` (Hugging Face commit hashes). A new model version needs a PR that changes the pin and the baselines, and that PR goes through the same gate.
- `.github/dependabot.yml` updates Python packages, the Dockerfile base images and the GitHub Actions weekly.
- Baselines: `eval/baseline_ci.json` was measured on the CI runner and is used for the gate. `eval/onnx_fp32.json` and `eval/baseline.json` come from a laptop and are kept for the Phase 2 table.
- Hugging Face Space demo: postponed until we decide it is safe to expose.

**Done when:** a PR that makes the model worse is blocked automatically. Shown by the test PR that switches serving to the INT8 model (PR link in ADR 8).

### Phase 5: Observability and SLOs (done)
- `make serve` now starts the app with Prometheus (:9090), Alertmanager (:9093), Loki, Alloy (ships only this compose project's container logs to Loki) and Grafana (:3000, dashboard `distil-50m serving` provisioned from `observability/dashboards/serving.json`).
- Metrics: request rate and errors by status, time to first token, generation time, running and waiting requests, wait for a free slot, decode batch size, model call time (prefill and decode), tokens, prompt length. Tracing is not built (ADR 9).
- SLOs in `docs/slo.md`: 99.5% of `/v1/generate` requests return non-5xx over 30 days, and 95% of requests get their first token within 2 s.
- Alerts in `observability/alerts/app.yaml`: fast and slow error budget burn, high first-token latency, service down, crash loop. Each links to a runbook in `docs/runbooks/`. Alertmanager only shows them; add a receiver in `observability/alertmanager.yml` to send them anywhere.

**Done when:** you can kill a pod or inject latency and see it on the dashboard, and the alert fires. Tested on the compose stack, see ADR 9.

### Phase 6: Kubernetes and autoscaling (done locally)
- Local cluster: `kind` with `deploy/k8s/kind.yaml` (replace `WEIGHTS_DIR` with the absolute path of `./weights`; it is mounted into the node as `/models`). The Oracle k3s step needs an Oracle account and is not done.
- `deploy/k8s/base/`: Deployment (2 workers per pod, requests 2 CPU and 700Mi, limit 1Gi, startup, readiness and liveness probes, 45 s grace period), Service, PodDisruptionBudget, NetworkPolicy.
- `deploy/k8s/overlays/local/`: adds the KEDA ScaledObject (scale on `sum(generate_in_flight + generate_waiting)`, target 6 per pod, 1 to 4 replicas, 120 s scale-down stabilization) and the ServiceMonitor.
- Setup: `kind create cluster`, `kind load docker-image deploy-app:latest --name distil`, `kubectl create secret generic distil-keys --from-literal=API_KEYS=<key>`, Helm install of `kube-prometheus-stack` (release `kps`, namespace `monitoring`) and `keda`, then `kubectl apply -k deploy/k8s/overlays/local`. The API key secret is created by hand and never committed.
- Load test: `loadtest/ramp.js` (k6, run inside the cluster so the Service balances across pods). Skipped: Ingress/TLS, Sealed Secrets, the CPU HPA fallback, the image-tag bump in `release.yml` (see ADR 10).

**Done when:** during a ramp-up load test, replicas grow and shrink with traffic and p95 stays within the SLO. Seen on kind: 1 to 4 replicas in about 4 minutes, back to 1 about 10 minutes after the load dropped, first-token p95 0.41 s, 1774 requests and no errors. Whole-request p95 was 10 s for 64 tokens on a laptop under Docker, which the SLO does not cover.

### Phase 7: GitOps and progressive delivery (done on kind)
- `deploy/k8s/argocd/application.yaml`: an ArgoCD `Application` that watches `deploy/k8s/overlays/local` on `main` (polls Git every ~3 minutes, auto-sync, prune, self-heal; KEDA's replica count is ignored). Install ArgoCD with Helm (`argo/argo-cd`, namespace `argocd`) and `kubectl apply -f` the Application.
- `deploy/k8s/base/rollout.yaml`: an Argo Rollouts `Rollout` with a canary of 25%, then 50%, then 100%, split by pod count (no ingress or mesh, so with 1 to 4 pods the steps are coarse).
- `deploy/k8s/base/analysis.yaml`: the `canary-health` AnalysisTemplate checks the canary pods in Prometheus (5xx rate under 5%, first-token p95 under 2 s). It waits 60 s for data and fails when there is none.
- The image is `ghcr.io/adyaanismyname/deploy_50m`; its tag lives in `deploy/k8s/overlays/local/kustomization.yaml`. After the release workflow pushes an image from `main`, it commits the new `sha-<commit>` tag there, and ArgoCD rolls it out. The GHCR package must be public for the cluster to pull it.
- Not done: the model version as a metric label (the version is in `/version` and the pod logs).

**Done when:** a deliberately broken release is rolled back automatically. Seen on kind with ArgoCD: a commit with a 200 m CPU limit synced, its canary had a first-token p95 of 5 s, the analysis failed and the Rollout aborted while the stable pod kept serving, with no `kubectl` run. Reverting the commit in Git put the cluster back to the good version.

### Phase 8: Load testing and scaling experiments (done on a laptop)
`loadtest/scaling.sh exp1` to `exp5` runs each experiment and writes the k6 and Prometheus results to `loadtest/results/`; `loadtest/charts.py` draws the charts. Results, charts and conclusions are in `docs/scaling.md`. Everything ran on one Mac under Docker Desktop, about 3 times slower than a native Linux host, so the ratios matter more than the absolute numbers.
1. Concurrency at 1 / 3 / 10 / 50 / 100 users on one pod: it tops out at about 100 tokens/s (1.5 replies of 64 tokens per second) and refuses the excess with 503s.
2. Continuous batching against one request per slot on the same 2 CPUs: 2.4 times the throughput at 32 users and no refusals, against 97% refused.
3. 4 pods × 2 CPUs, 2 × 4 and 1 × 8: within 10% of each other, so we keep small pods.
4. Autoscaling under a ramp: 1 to 4 pods, no failed requests, first-token p95 at most 0.9 s, back to 1 pod about 2 minutes after the load dropped.
5. Cold start: about 3 s from container start to ready, 8 to 17 s for a new pod on kind. Baking the weights into the image saves 0.5 s but doubles the image.

**Done when:** every experiment has a chart and a one-paragraph conclusion. Done, except that the numbers still need a native Linux host.

### Phase 9: Model monitoring (done, slimmed down)
- The server records three things about each request, never the text: prompt length (`prompt_tokens`), reply length (`reply_tokens`) and why the generation stopped (`generate_finished_total` by `stop`, `length`, `timeout`, `error`). Two new Grafana panels show reply length and the share of each stop reason.
- `observability/drift.py` compares the last window of traffic with a saved baseline, using the population stability index (PSI) on those Prometheus histograms; 0.25 or more counts as drift and the check exits 1. `make drift-baseline WINDOW=…` saves the baseline (`observability/drift_baseline.json`), `make drift` checks the last 7 days by default. It needs only the Python standard library and the Prometheus that already runs.
- `loadtest/traffic.js` sends normal traffic (short everyday questions) or shifted traffic (code, long text to summarize, French, Urdu, a server log).
- Not built: prediction logging to a store, Evidently, the automatic Kaggle retrain and `/v1/feedback` (ADR 13).

**Done when:** sending deliberately shifted traffic produces a drift report. Shown on the compose stack, 10 minutes per window and 2 users: a second window of normal traffic scored PSI 0.011 (prompt length), 0.024 (reply length) and 0.000 (stop reason), so no false alarm. A window of shifted traffic scored 17.2 on prompt length (every prompt moved from under 32 tokens to 64–512) and the check failed. Reply length (0.050) and stop reason (0.000) did not move: with a 128-token cap the model writes about as much whatever it is given, so watching the output alone would have missed this shift.

### Phase 10: Operations (1 day)
- `docs/runbooks/`: high latency, error spike, pod crash loop, bad model rollback, Oracle VM lost.
- `docs/postmortem-template.md`, plus one real postmortem from a failure you trigger on purpose in a game-day exercise.
- `docs/cost.md`: what this costs now ($0) and what it would cost at 10× and 100× the traffic.

**Done when:** someone new can roll back a bad release using only the runbook.

---

## 5. Tech stack (all free)

| Area | Tool |
|---|---|
| Training | Kaggle notebooks (2× T4, about 30 GPU hours a week), PyTorch, `transformers`, `accelerate` |
| Registry | Hugging Face Hub |
| Inference | ONNX Runtime, `optimum` |
| API | FastAPI, Uvicorn, Pydantic |
| CI/CD | GitHub Actions, GHCR, Trivy, Syft, Dependabot |
| Orchestration | kind (local), k3s on Oracle Cloud Always Free, kustomize, Helm |
| Scaling | KEDA, HPA |
| Delivery | ArgoCD, Argo Rollouts |
| Observability | Prometheus, Grafana, Loki, Alertmanager, OpenTelemetry |
| Load testing | k6 |
| Drift | PSI on Prometheus histograms (`observability/drift.py`) |
| Secrets | Sealed Secrets |
| Public demo | Hugging Face Spaces (Docker) |

Free-tier limits change, so check them before relying on any of them.

---

## 6. Repo layout

```
training/          distill.ipynb, config.yaml
eval/              golden.jsonl, run_eval.py, baseline.json
optimize/          export_onnx.py, quantize.py, benchmark.py
app/               main.py, inference.py, batcher.py, security.py
tests/             test_api.py, test_batcher.py, test_eval_gate.py
deploy/
  Dockerfile
  docker-compose.yml          app + prometheus + grafana + loki
  k8s/base/                   deployment, service, ingress, pdb, netpol, keda, rollout
  k8s/overlays/{local,oracle}/
  argocd/app.yaml
observability/     dashboards/*.json, alerts/*.yaml
loadtest/          baseline.js, ramp.js, spike.js
docs/              adr/, runbooks/, slo.md, scaling.md, cost.md, postmortem-template.md
.github/workflows/ ci.yml, release.yml, drift.yml
Makefile
```

---

## 7. Results (filled in as the phases finish)

| Metric | Value |
|---|---|
| Model size (ONNX FP32; INT8 not used) | 223 MB (INT8: 57 MB) |
| Quality (FP32 → INT8) | WikiText bits/byte 1.531 → 1.590, LAMBADA 17.6 → 10.8 (ADR 4) |
| p95 latency for 64 tokens on one pod, 1 user / 50 users | 1.6 s / 23.1 s (laptop) |
| Max throughput, 1 pod / autoscaled to 4 pods | 1.5 / 3.3 replies of 64 tokens per second (laptop) |
| Cold start time | about 3 s per container, 8–17 s for a new pod on kind |
| Time to roll back a bad release | TBD |

---

## 8. Quickstart (once Phase 3 is done)

```bash
make setup          # install deps
make eval           # reproduce baseline.json
make serve          # docker compose up: API on :8000, Grafana on :3000
make load           # k6 baseline test
```

---

## 9. What changes at scale

- **More traffic, same model size:** more replicas, keep micro-batching, add a cache for repeated inputs, spread across regions.
- **Models of 1–13B:** move to GPU serving (vLLM or TGI) with continuous batching, and autoscale on concurrent requests or KV-cache usage instead of CPU.
- **Models of 30B and up:** split the model across GPUs (tensor parallelism), possibly across several nodes.
- Each of these gets an ADR when it becomes relevant. None of them are needed for 50M parameters.
