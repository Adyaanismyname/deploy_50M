import json
import sys

SCORES = ["arc_easy_norm", "hellaswag_norm", "sciq", "lambada_acc"]
MAX_SCORE_DROP = 3.0  # points; about the noise of 250 items per task
MAX_BPB_RISE = 0.02  # bits per byte, about 1.3%
MAX_LATENCY_RISE = 1.5  # p95 may be at most 50% above the baseline
LATENCY = "kv_32_tokens_p95_ms"


def check(base, new):
    """Returns the reasons the new result is worse than the baseline; empty means it passes."""
    fails = []
    for k in SCORES:
        if base[k] - new[k] > MAX_SCORE_DROP:
            fails.append(
                f"{k} fell from {base[k]:.1f} to {new[k]:.1f} (allowed drop {MAX_SCORE_DROP})"
            )
    if new["wiki_bpb"] - base["wiki_bpb"] > MAX_BPB_RISE:
        fails.append(
            f"wiki_bpb rose from {base['wiki_bpb']:.3f} to {new['wiki_bpb']:.3f} (allowed rise {MAX_BPB_RISE})"
        )
    # latency only means something on the machine that produced the baseline
    if base.get("machine") != new.get("machine"):
        print(
            f"latency not compared: baseline from {base.get('machine')!r}, this run on {new.get('machine')!r}"
        )
    elif new[LATENCY] > base[LATENCY] * MAX_LATENCY_RISE:
        fails.append(
            f"{LATENCY} rose from {base[LATENCY]} to {new[LATENCY]} ms (allowed x{MAX_LATENCY_RISE})"
        )
    return fails


if __name__ == "__main__":
    with open(sys.argv[1]) as f, open(sys.argv[2]) as g:
        base, new = json.load(f), json.load(g)
    for k in [*SCORES, "wiki_bpb", LATENCY]:
        print(f"{k:22} baseline {base.get(k, float('nan')):9.3f}   new {new[k]:9.3f}")
    problems = check(base, new)
    for p in problems:
        print("FAIL:", p)
    print("eval gate:", "FAILED" if problems else "passed")
    sys.exit(1 if problems else 0)
