from eval.gate import check

BASE = {
    "arc_easy_norm": 42.0,
    "hellaswag_norm": 26.4,
    "sciq": 57.8,
    "lambada_acc": 17.6,
    "wiki_bpb": 1.531,
    "kv_32_tokens_p95_ms": 200.0,
    "machine": "ci",
}


def test_same_or_slightly_different_passes():
    assert check(BASE, BASE) == []
    noisy = {**BASE, "sciq": 55.0, "wiki_bpb": 1.540, "kv_32_tokens_p95_ms": 290.0}
    assert check(BASE, noisy) == []


def test_each_kind_of_regression_fails():
    assert len(check(BASE, {**BASE, "lambada_acc": 10.8})) == 1
    assert len(check(BASE, {**BASE, "wiki_bpb": 1.59})) == 1
    assert len(check(BASE, {**BASE, "kv_32_tokens_p95_ms": 310.0})) == 1


def test_latency_is_skipped_on_a_different_machine():
    assert (
        check(BASE, {**BASE, "machine": "laptop", "kv_32_tokens_p95_ms": 900.0}) == []
    )
