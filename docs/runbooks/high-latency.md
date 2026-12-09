# High first-token latency (HighFirstTokenLatency)

p95 time to first token is above the SLO.

1. Dashboard panel "Wait for a free slot, p95": if high, requests are queueing. Capacity is full, add pods or workers.
2. Panel "Model call time, p95", kind `prefill`: if high, prompts are long (check "Prompt length in tokens") or the CPU is starved.
3. Panel "Average decode batch size": a batch near `MAX_BATCH` means the workers are saturated.
4. Check the host: other processes using the CPU, or the pod CPU limit being too low.
