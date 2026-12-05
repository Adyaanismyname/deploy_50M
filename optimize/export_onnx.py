import json
import sys

import torch
from model import Config, StudentLM
from safetensors import safe_open

from optimize.cached import CachedLM


def export(lm, out):
    cfg = lm.cfg
    kv = (cfg.n_layers, 2, cfg.n_kv_heads, 3, cfg.d_model // cfg.n_heads)
    torch.onnx.export(
        CachedLM(lm.eval()),
        (
            torch.zeros(2, 5, dtype=torch.long),
            torch.zeros(kv),
            torch.zeros(kv),
            torch.tensor([3, 2]),
        ),
        out,
        input_names=["ids", "past_k", "past_v", "lens"],
        output_names=["logits", "present_k", "present_v"],
        dynamic_axes={
            "ids": {0: "batch", 1: "new"},
            "past_k": {1: "batch", 3: "past"},
            "past_v": {1: "batch", 3: "past"},
            "lens": {0: "batch"},
            "logits": {0: "batch", 1: "new"},
            "present_k": {1: "batch", 3: "total"},
            "present_v": {1: "batch", 3: "total"},
        },
        opset_version=17,
        dynamo=False,
    )


if __name__ == "__main__":
    with safe_open(sys.argv[1], "pt") as f:
        meta = f.metadata()
        names = f.keys()
        tensors = {k: f.get_tensor(k).float() for k in names}
    lm = StudentLM(Config.from_dict(json.loads(meta["config"])))
    lm.load_state_dict(tensors, strict=False)
    export(lm, sys.argv[2])
