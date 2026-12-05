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

Status: accepted

The README planned an asyncio micro-batcher (`max_batch=16`, `max_wait=5ms`). That fits a model that answers in one pass. This model generates token by token with a KV cache, so batching means padding prompts, a cache per sequence and requests joining and leaving a running batch. The model is small, so we scale with more pods instead (Phase 6). Each request runs alone with `ORT_THREADS` threads, and Phase 8 compares threads per request against pods. We revisit this only if those load tests show a CPU limit that more pods cannot fix.

# 6. A bounded wait for a free slot instead of failing at once

Status: accepted

Only `MAX_CONCURRENT` generations run at once, because each uses the CPU for the whole request. Failing every extra request immediately made bursts fail with 503 even when a slot would free up in a fraction of a second. A request now waits up to `QUEUE_WAIT_S` (2 s) for a slot, and at most `MAX_WAITING` (4 × slots) requests wait, because each waiter holds a thread-pool thread (about 40). The health, ready, version and metrics endpoints are `async` so waiters cannot starve them. Measured on one laptop (5 slots, 64 tokens per request): 8 simultaneous requests all succeed in 1.45 s at worst, 32 simultaneous requests give 15 successes and 17 rejections, and throughput stays near 380 tokens/s throughout. Waiting longer would raise latency for everyone without adding capacity, so the way to serve more is more pods.
