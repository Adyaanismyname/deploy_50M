import torch
from model import Config, StudentLM


def test_forward_shape():
    cfg = Config(
        vocab_size=64,
        d_model=32,
        n_layers=2,
        n_heads=4,
        n_kv_heads=2,
        ffn_hidden=64,
        max_seq_len=16,
        emb_dim=8,
    )
    out = StudentLM(cfg)(torch.zeros(2, 5, dtype=torch.long))
    assert out.shape == (2, 5, 64)
