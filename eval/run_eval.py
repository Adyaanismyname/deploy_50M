import argparse
import contextlib
import json
import os
import platform
import time
import types
from collections.abc import Callable
from typing import Any

import core
import numpy as np
import onnxruntime as ort
import torch
from model import Config, StudentLM
from safetensors import safe_open
from tokenizers import Tokenizer

from optimize.cached import CachedLM, empty_cache, greedy

ap = argparse.ArgumentParser()
ap.add_argument("--weights", default="weights")
ap.add_argument("--model", choices=["chat", "pretrained"], default="chat")
ap.add_argument("--onnx", help="evaluate this ONNX file instead of the PyTorch model")
ap.add_argument("--golden", default="eval/golden.json")
ap.add_argument("--out", default="eval/baseline.json")
args = ap.parse_args()

path = os.path.join(args.weights, f"student_{args.model}.safetensors")
with safe_open(path, "pt") as f:
    meta = f.metadata()
    names = f.keys()
    tensors = {k: f.get_tensor(k).float() for k in names}
model = StudentLM(Config.from_dict(json.loads(meta["config"])))
model.load_state_dict(tensors, strict=False)  # lm_head is tied to the embedding
model.eval()
cfg = model.cfg
kv_step: Callable = CachedLM(model)
if args.onnx:
    sess = ort.InferenceSession(args.onnx, providers=["CPUExecutionProvider"])

    def onnx_step(ids, pk, pv):
        lens = np.full(len(ids), pk.shape[3], dtype=np.int64)
        feed = {
            "ids": ids.numpy(),
            "past_k": pk.numpy(),
            "past_v": pv.numpy(),
            "lens": lens,
        }
        return tuple(torch.from_numpy(a) for a in sess.run(None, feed))

    kv_step = onnx_step

    class OnnxLM:
        training = False

        def eval(self):
            return self

        def train(self, mode=True):
            pass

        def __call__(self, ids):
            return kv_step(ids, *empty_cache(cfg, len(ids)))[0]

    model_under_test: Any = OnnxLM()
else:
    model_under_test = model

tok = Tokenizer.from_pretrained("Qwen/Qwen2.5-0.5B")
vocab = core.VocabMap(os.path.join(args.weights, "vocab.json"))
shim = types.SimpleNamespace(
    get_vocab=tok.get_vocab, added_tokens_decoder=tok.get_added_tokens_decoder()
)
vocab.set_bytes(core.teacher_token_bytes(shim, vocab.raw["teacher_vocab_size"]))

with open(args.golden) as f:
    golden = json.load(f)
T = cfg.max_seq_len
ids = torch.tensor(tok.encode(golden["wiki"]).ids)
windows = ids[: len(ids) // (T + 1) * (T + 1)].view(-1, T + 1)
bench = core.prep_bench(golden["bench"], lambda s: {"input_ids": tok.encode(s).ids})

weights_file = args.onnx or path
result = {
    "variant": os.path.basename(weights_file),
    "step": int(meta["step"]),
    "params": model.num_params(),
    "size_mb": round(os.path.getsize(weights_file) / 1e6, 1),
}
with torch.no_grad():
    result["wiki_bpb"] = core.evaluate(
        model_under_test, vocab, windows, "cpu", contextlib.nullcontext
    )["bpb"]
    result.update(
        core.run_bench(
            model_under_test, vocab, bench, "cpu", contextlib.nullcontext, T - 1
        )
    )


def latency(prefix, generate):
    times = []
    for i, p in enumerate(prompts):
        x = torch.tensor([vocab.to_student(tok.encode(p).ids)])
        t0 = time.perf_counter()
        generate(x)
        if i:  # the first call only warms up
            times.append((time.perf_counter() - t0) * 1000)
    result[f"{prefix}_p50_ms"] = round(float(np.percentile(times, 50)), 1)
    result[f"{prefix}_p95_ms"] = round(float(np.percentile(times, 95)), 1)


prompts = [
    core.PROMPT_TEMPLATE.format(query=it["ctx"].split("\nAnswer:")[0][-300:])
    for it in golden["bench"]["arc_easy"]["items"][:11]
]
with torch.no_grad():
    latency("kv_32_tokens", lambda x: greedy(kv_step, x, 32, cfg))
    if not args.onnx:
        latency("nocache_32_tokens", lambda x: model.generate(x, 32, temperature=0))
result["torch_threads"] = torch.get_num_threads()
result["machine"] = f"{platform.system()} {platform.machine()} {os.cpu_count()} cpus"

with open(args.out, "w") as f:
    json.dump(result, f, indent=1)
print(json.dumps(result, indent=1))
