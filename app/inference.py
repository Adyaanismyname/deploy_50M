import json
import os
import time
from collections.abc import Iterator

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

PROMPT_TEMPLATE = "### Question:\n{query}\n\n### Answer:\n"
MAX_CONTEXT = 512


def sample(logits, recent, temperature, top_k, repetition_penalty, rng):
    logits = logits.copy()
    if repetition_penalty != 1.0:
        r = np.unique(recent[-256:])
        seen = logits[r]
        logits[r] = np.where(
            seen > 0, seen / repetition_penalty, seen * repetition_penalty
        )
    if temperature <= 0:
        return int(logits.argmax())
    logits = logits / temperature
    if top_k:
        logits[logits < np.partition(logits, -top_k)[-top_k]] = -np.inf
    p = np.exp(logits - logits.max())
    return int(rng.choice(len(p), p=p / p.sum()))


class Engine:
    def __init__(self, model_dir, threads, session=True):
        with open(os.path.join(model_dir, "vocab.json")) as f:
            vocab = json.load(f)
        with open(os.path.join(model_dir, "config.json")) as f:
            cfg = json.load(f)
        self.teacher_ids = np.array(vocab["teacher_ids"])
        self.unk = len(
            self.teacher_ids
        )  # student id for every teacher token outside the vocabulary
        self.to_student = np.full(vocab["teacher_vocab_size"], self.unk)
        self.to_student[self.teacher_ids] = np.arange(self.unk)
        self.eos = int(self.to_student[vocab["eos_teacher_id"]])
        self.tok = Tokenizer.from_file(os.path.join(model_dir, "tokenizer.json"))
        self.model_path = os.path.join(model_dir, "model_fp32.onnx")
        self.threads = threads
        self.sess = self.make_session() if session else None
        self.cache_shape = (
            cfg["n_layers"],
            1,
            cfg["n_kv_heads"],
            0,
            cfg["d_model"] // cfg["n_heads"],
        )

    def make_session(self):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self.threads
        return ort.InferenceSession(
            self.model_path, opts, providers=["CPUExecutionProvider"]
        )

    def detok(self, out):
        return self.tok.decode(
            self.teacher_ids[[t for t in out if t != self.unk]].tolist()
        )

    def encode(self, query):
        ids = self.tok.encode(PROMPT_TEMPLATE.format(query=query)).ids
        return self.to_student[ids].tolist()

    def generate(
        self, ids, max_new, temperature, top_k, repetition_penalty, deadline, seed=None
    ) -> Iterator[tuple[str, int, str | None]]:
        """Yields (new text, tokens so far, finish reason); the reason is None until the last item."""
        rng = np.random.default_rng(seed)
        pk = pv = np.zeros(self.cache_shape, np.float32)
        step = np.array([ids], dtype=np.int64)
        out: list[int] = []
        shown = text = ""
        reason = "length"
        for _ in range(max_new):
            logits, pk, pv = self.sess.run(
                None,
                {
                    "ids": step,
                    "past_k": pk,
                    "past_v": pv,
                    "lens": np.array([pk.shape[3]]),
                },
            )
            nxt = sample(
                logits[0, -1],
                np.array(ids + out),
                temperature,
                top_k,
                repetition_penalty,
                rng,
            )
            if nxt == self.eos:
                reason = "stop"
                break
            out.append(nxt)
            step = np.array([[nxt]], dtype=np.int64)
            text = self.tok.decode(
                self.teacher_ids[[t for t in out if t != self.unk]].tolist()
            )
            if not text.endswith("�"):  # a multi-byte character is still incomplete
                yield text[len(shown) :], len(out), None
                shown = text
            if time.monotonic() > deadline:
                reason = "timeout"
                break
        yield text[len(shown) :], len(out), reason
