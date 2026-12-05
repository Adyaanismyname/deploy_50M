import argparse
import contextlib
import json
import os
import time
import types

import core
import numpy as np
import torch
from model import Config, StudentLM
from safetensors import safe_open
from tokenizers import Tokenizer

ap = argparse.ArgumentParser()
ap.add_argument("--weights", default="weights")
ap.add_argument("--model", choices=["chat", "pretrained"], default="chat")
ap.add_argument("--golden", default="eval/golden.json")
ap.add_argument("--out", default="eval/baseline.json")
args = ap.parse_args()

path = os.path.join(args.weights, f"student_{args.model}.safetensors")
with safe_open(path, "pt") as f:
    meta = f.metadata()
    tensors = {k: f.get_tensor(k).float() for k in f}
model = StudentLM(Config.from_dict(json.loads(meta["config"])))
model.load_state_dict(tensors, strict=False)  # lm_head is tied to the embedding
model.eval()

tok = Tokenizer.from_pretrained("Qwen/Qwen2.5-0.5B")
vocab = core.VocabMap(os.path.join(args.weights, "vocab.json"))
shim = types.SimpleNamespace(
    get_vocab=tok.get_vocab, added_tokens_decoder=tok.get_added_tokens_decoder()
)
vocab.set_bytes(core.teacher_token_bytes(shim, vocab.raw["teacher_vocab_size"]))

with open(args.golden) as f:
    golden = json.load(f)
T = model.cfg.max_seq_len
ids = torch.tensor(tok.encode(golden["wiki"]).ids)
windows = ids[: len(ids) // (T + 1) * (T + 1)].view(-1, T + 1)
bench = core.prep_bench(golden["bench"], lambda s: {"input_ids": tok.encode(s).ids})

result = {"model": args.model, "step": int(meta["step"]), "params": model.num_params()}
result["size_mb"] = round(os.path.getsize(path) / 1e6, 1)
result["wiki_bpb"] = core.evaluate(
    model, vocab, windows, "cpu", contextlib.nullcontext
)["bpb"]
result.update(core.run_bench(model, vocab, bench, "cpu", contextlib.nullcontext, T - 1))

prompts = [
    core.PROMPT_TEMPLATE.format(query=it["ctx"].split("\nAnswer:")[0][-300:])
    for it in golden["bench"]["arc_easy"]["items"][:10]
]
times = []
for p in prompts:
    x = torch.tensor([vocab.to_student(tok.encode(p).ids)])
    t0 = time.perf_counter()
    model.generate(x, 32, temperature=0)
    times.append((time.perf_counter() - t0) * 1000)
result["latency_ms_32_tokens_p50"] = round(float(np.percentile(times, 50)), 1)
result["latency_ms_32_tokens_p95"] = round(float(np.percentile(times, 95)), 1)
result["torch_threads"] = torch.get_num_threads()

with open(args.out, "w") as f:
    json.dump(result, f, indent=1)
print(json.dumps(result, indent=1))
