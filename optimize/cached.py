import torch
from model import StudentLM
from torch import nn


def rope(x, cos, sin):
    """Same rotation as model.apply_rope, with a position per sequence: cos, sin are (B, 1, T, D/2)."""
    xf = x.float()
    x1, x2 = xf[..., 0::2], xf[..., 1::2]
    return (
        torch.stack((x1 * cos - x2 * sin, x1 * sin + x2 * cos), -1)
        .flatten(-2)
        .to(x.dtype)
    )


class CachedLM(nn.Module):
    """Same weights as StudentLM, with the keys/values of earlier tokens passed in and out.

    past_k, past_v: (layers, batch, kv_heads, past_len, head_dim); past_len may be 0.
    lens: (batch,) how many of the past entries are real. Sequences of different lengths are
    left-padded to past_len, so the new token always lands at the end. Default: all of them.
    """

    def __init__(self, lm: StudentLM):
        super().__init__()
        assert lm.cfg.block_repeats == 1
        self.lm = lm

    def forward(self, ids, past_k, past_v, lens=None):
        lm = self.lm
        B, T = ids.shape
        P = past_k.shape[3]
        if lens is None:
            lens = torch.full((B,), P, dtype=torch.long)
        pos = lens[:, None] + torch.arange(T)[None, :]
        cos, sin = lm.rope_cos[pos][:, None], lm.rope_sin[pos][:, None]
        j = torch.arange(P + T)
        real_past = j[None, None, :] >= (P - lens)[:, None, None]
        causal_new = (j[None, None, :] < P) | (
            j[None, None, :] - P <= torch.arange(T)[None, :, None]
        )
        mask = (real_past & causal_new)[:, None]
        x = lm.proj_in(lm.embed(ids))
        ks, vs = [], []
        for i, blk in enumerate(lm.blocks):
            a = blk.attn
            h = blk.norm1(x)
            q = a.wq(h).view(B, T, a.h, a.hd).transpose(1, 2)
            k = a.wk(h).view(B, T, a.kv, a.hd).transpose(1, 2)
            v = a.wv(h).view(B, T, a.kv, a.hd).transpose(1, 2)
            q = rope(a.q_norm(q), cos, sin)
            k = rope(a.k_norm(k), cos, sin)
            k, v = torch.cat([past_k[i], k], 2), torch.cat([past_v[i], v], 2)
            ks.append(k)
            vs.append(v)
            r = a.h // a.kv
            y = nn.functional.scaled_dot_product_attention(
                q,
                k.repeat_interleave(r, dim=1),
                v.repeat_interleave(r, dim=1),
                attn_mask=mask,
            )
            x = x + a.out(y.transpose(1, 2).reshape(B, T, a.h * a.hd))
            x = x + blk.mlp(blk.norm2(x))
        logits = lm.lm_head(lm.proj_out(lm.norm(x)))
        return logits, torch.stack(ks), torch.stack(vs)


def empty_cache(cfg, batch=1):
    shape = (cfg.n_layers, batch, cfg.n_kv_heads, 0, cfg.d_model // cfg.n_heads)
    return torch.zeros(shape), torch.zeros(shape)


def greedy(step, ids, n_new, cfg):
    """step(ids, past_k, past_v) -> (logits, k, v) on torch tensors. Returns the n_new generated ids."""
    pk, pv = empty_cache(cfg)
    out = []
    for _ in range(n_new):
        logits, pk, pv = step(ids, pk, pv)
        ids = logits[:, -1:].argmax(-1)
        out.append(int(ids))
    return out
