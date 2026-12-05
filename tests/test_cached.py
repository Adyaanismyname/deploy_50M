import torch
from model import Config, StudentLM

from optimize.cached import CachedLM, empty_cache, greedy


def test_cache_matches_full_forward():
    torch.manual_seed(0)
    cfg = Config(
        vocab_size=64,
        d_model=32,
        n_layers=2,
        n_heads=4,
        n_kv_heads=2,
        ffn_hidden=64,
        max_seq_len=32,
        emb_dim=8,
    )
    lm = StudentLM(cfg).eval()
    cached = CachedLM(lm)
    ids = torch.randint(0, 64, (2, 10))
    with torch.no_grad():
        full = lm(ids)
        _, k, v = cached(ids[:, :6], *empty_cache(cfg, 2))
        step, _, _ = cached(ids[:, 6:], k, v)
        assert torch.allclose(step, full[:, 6:], atol=1e-4)
        prompt = ids[:1]
        assert (
            greedy(cached, prompt, 8, cfg)
            == lm.generate(prompt.clone(), 8, temperature=0)[0, 10:].tolist()
        )
