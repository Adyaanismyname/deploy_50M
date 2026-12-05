import time
from types import SimpleNamespace

import onnxruntime as ort
import pytest
import torch
from model import Config, StudentLM

from app.batcher import BatchWorker, Seq
from optimize.export_onnx import export

CFG = Config(
    vocab_size=64,
    d_model=32,
    n_layers=2,
    n_heads=4,
    n_kv_heads=2,
    ffn_hidden=64,
    max_seq_len=64,
    emb_dim=8,
)


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    torch.manual_seed(0)
    lm = StudentLM(CFG).eval()
    path = str(tmp_path_factory.mktemp("onnx") / "model.onnx")
    export(lm, path)
    eng = SimpleNamespace(
        make_session=lambda: ort.InferenceSession(
            path, providers=["CPUExecutionProvider"]
        ),
        cache_shape=(CFG.n_layers, 1, CFG.n_kv_heads, 0, CFG.d_model // CFG.n_heads),
        eos=-1,
        detok=lambda ids: "".join(f"{t} " for t in ids),
    )
    return lm, eng


def collect(seq):
    text = ""
    while True:
        piece, _, reason = seq.out.get(timeout=10)
        text += piece
        if reason:
            return [int(t) for t in text.split()], reason


def test_batched_output_equals_unbatched(setup):
    lm, eng = setup
    worker = BatchWorker(eng, max_batch=3)
    torch.manual_seed(1)
    jobs = [
        (torch.randint(0, 63, (n,)).tolist(), m)
        for n, m in [(3, 30), (12, 8), (7, 25), (5, 12), (9, 20)]
    ]
    seqs = []
    # all queued before the worker starts, so they join a running batch one by one
    for ids, max_new in jobs:
        seqs.append(Seq(ids, max_new, 0, 0, 1.0, time.monotonic() + 60, None))
        worker.inbox.put(seqs[-1])
    worker.start()
    for (ids, max_new), seq in zip(jobs, seqs, strict=True):
        with torch.no_grad():
            want = lm.generate(torch.tensor([ids]), max_new, temperature=0)[
                0, len(ids) :
            ].tolist()
        assert collect(seq) == (want, "length")
    assert worker.active == []


def test_cancelled_sequence_frees_its_slot(setup):
    _, eng = setup
    worker = BatchWorker(eng, max_batch=2)
    worker.start()
    seq = Seq([1, 2, 3], 50, 0, 0, 1.0, time.monotonic() + 60, None)
    worker.inbox.put(seq)
    seq.out.get(timeout=10)
    seq.cancelled = True
    for _ in range(100):
        if not worker.active:
            break
        time.sleep(0.02)
    assert worker.active == []
