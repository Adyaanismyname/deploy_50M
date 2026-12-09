import queue
import threading
import time

import numpy as np
from prometheus_client import Histogram

from app.inference import Engine, sample

INFERENCE_SECONDS = Histogram(
    "inference_seconds",
    "One model call",
    ["kind"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1),
)
BATCH_SIZE = Histogram(
    "decode_batch_size",
    "Sequences decoded together in one step",
    buckets=(1, 2, 4, 8, 12, 16, 24, 32),
)


class Seq:
    def __init__(
        self, ids, max_new, temperature, top_k, repetition_penalty, deadline, seed
    ):
        self.ids, self.max_new, self.deadline = ids, max_new, deadline
        self.params = (temperature, top_k, repetition_penalty)
        self.rng = np.random.default_rng(seed)
        self.out: queue.Queue = queue.Queue()
        self.tokens: list[int] = []
        self.text = self.shown = ""
        self.cache_len = 0
        self.done = self.cancelled = False


class BatchWorker(threading.Thread):
    """Decodes up to max_batch sequences together with one session; sequences join and leave between steps.

    The batch cache is (layers, batch, kv_heads, width, head_dim) with every sequence right-aligned (left-padded),
    so the token a step adds always goes at the end, whatever the lengths.
    """

    def __init__(self, eng, max_batch):
        super().__init__(daemon=True)
        self.eng, self.max_batch = eng, max_batch
        self.sess = eng.make_session()
        self.inbox: queue.Queue = queue.Queue()
        self.active: list[Seq] = []
        self.pk = self.pv = np.zeros(
            (*eng.cache_shape[:1], 0, *eng.cache_shape[2:]), np.float32
        )

    def load(self):
        return len(self.active) + self.inbox.qsize()

    def run(self):
        while True:
            try:
                if not self.active:
                    seq = self.inbox.get()
                    self._admit(seq)
                elif len(self.active) < self.max_batch and not self.inbox.empty():
                    self._admit(
                        self.inbox.get_nowait()
                    )  # one prefill per step keeps the others moving
                self._drop_finished()
                if self.active:
                    self._step()
                    self._drop_finished()
            # a crash must not leave requests waiting forever
            except Exception as e:  # noqa: BLE001
                for s in self.active:
                    s.out.put(e)
                self.active = []
                self.pk, self.pv = self.pk[:, :0], self.pv[:, :0]

    def _run(self, kind, ids, pk, pv, lens):
        feed = {"ids": ids, "past_k": pk, "past_v": pv, "lens": lens}
        with INFERENCE_SECONDS.labels(kind).time():
            return self.sess.run(None, feed)

    def _admit(self, s):
        if s.cancelled:
            return
        ids = np.array([s.ids], np.int64)
        shape = self.eng.cache_shape
        empty = np.zeros((shape[0], 1, shape[2], 0, shape[4]), np.float32)
        try:
            logits, ck, cv = self._run(
                "prefill", ids, empty, empty, np.zeros(1, np.int64)
            )
        # only this request fails, the running batch is untouched
        except Exception as e:  # noqa: BLE001
            s.out.put(e)
            return
        s.cache_len = len(s.ids)
        self._emit(s, logits[0, -1])
        if s.done:
            return
        width = max(self.pk.shape[3], s.cache_len)
        self.pk = np.concatenate(
            [self._pad(self.pk, width), self._pad(ck, width)], axis=1
        )
        self.pv = np.concatenate(
            [self._pad(self.pv, width), self._pad(cv, width)], axis=1
        )
        self.active.append(s)

    @staticmethod
    def _pad(a, width):
        pad = width - a.shape[3]
        return np.pad(a, ((0, 0), (0, 0), (0, 0), (pad, 0), (0, 0))) if pad else a

    def _step(self):
        ids = np.array([[s.tokens[-1]] for s in self.active], np.int64)
        lens = np.array([s.cache_len for s in self.active], np.int64)
        BATCH_SIZE.observe(len(self.active))
        logits, self.pk, self.pv = self._run("decode", ids, self.pk, self.pv, lens)
        for b, s in enumerate(self.active):
            s.cache_len += 1
            self._emit(s, logits[b, -1])

    def _emit(self, s, logits):
        temperature, top_k, rep = s.params
        recent = np.array((s.ids + s.tokens)[-256:])
        tok = sample(logits, recent, temperature, top_k, rep, s.rng)
        if tok == self.eng.eos:
            return self._finish(s, "stop")
        s.tokens.append(tok)
        s.text = self.eng.detok(s.tokens)
        if not s.text.endswith("�"):  # a multi-byte character is still incomplete
            s.out.put((s.text[len(s.shown) :], len(s.tokens), None))
            s.shown = s.text
        if len(s.tokens) >= s.max_new:
            self._finish(s, "length")
        elif time.monotonic() > s.deadline:
            self._finish(s, "timeout")

    def _finish(self, s, reason):
        s.out.put((s.text[len(s.shown) :], len(s.tokens), reason))
        s.done = True

    def _drop_finished(self):
        keep = [i for i, s in enumerate(self.active) if not (s.done or s.cancelled)]
        if len(keep) == len(self.active):
            return
        self.active = [self.active[i] for i in keep]
        self.pk, self.pv = self.pk[:, keep], self.pv[:, keep]
        if not self.active:
            self.pk, self.pv = self.pk[:, :, :, :0], self.pv[:, :, :, :0]
        else:  # left padding nobody needs any more
            trim = self.pk.shape[3] - max(s.cache_len for s in self.active)
            if trim > 0:
                self.pk = np.ascontiguousarray(self.pk[:, :, :, trim:])
                self.pv = np.ascontiguousarray(self.pv[:, :, :, trim:])


class BatchedEngine(Engine):
    def __init__(self, model_dir, threads, workers, max_batch):
        super().__init__(model_dir, threads, session=False)
        self.workers = [BatchWorker(self, max_batch) for _ in range(workers)]
        for w in self.workers:
            w.start()

    def generate(
        self, ids, max_new, temperature, top_k, repetition_penalty, deadline, seed=None
    ):
        s = Seq(ids, max_new, temperature, top_k, repetition_penalty, deadline, seed)
        min(self.workers, key=BatchWorker.load).inbox.put(s)
        try:
            while True:
                item = s.out.get()
                if isinstance(item, Exception):
                    raise item
                yield item
                if item[2] is not None:
                    return
        finally:
            s.cancelled = (
                True  # the client left or the stream ended: free the batch slot
            )
