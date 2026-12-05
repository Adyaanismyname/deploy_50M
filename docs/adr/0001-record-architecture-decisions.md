# 1. Record architecture decisions

Status: accepted

We record each significant technical decision as a short ADR in this folder: the context, the decision and its consequences.

# 2. Copy model code instead of depending on the training repo

Status: accepted

`hybrid50m/model.py` and `core.py` are copied from Distil_50M_SLM. The training repo is not a package, and copying keeps CI free of cross-repo access. Changes to the model code must be synced by hand.

# 3. Golden set and eval gate metrics

Status: accepted

`eval/golden.json` was built once with the training repo's `prepare_bench` (seed 0, 250 items per task) and `wikitext_test()` (first 150k characters), and is never regenerated. Quality is zero-shot accuracy on four benchmarks plus WikiText bits-per-byte. Quality numbers are deterministic on CPU. Latency is not (about 25% spread between runs on one laptop), so the latency part of the gate needs a wide tolerance or a baseline measured on the CI runner.
