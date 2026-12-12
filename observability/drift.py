"""Compares the traffic of a recent window with a saved baseline, using the
population stability index (PSI) on histograms Prometheus already keeps.

usage: drift.py baseline WINDOW   save the distributions of the last WINDOW
       drift.py check WINDOW      compare the last WINDOW with the baseline
WINDOW is a Prometheus duration such as 10m or 7d. Exits 1 when any feature drifted.
"""

import json
import math
import os
import sys
import urllib.parse
import urllib.request

PROM = os.environ.get("PROM_URL", "http://localhost:9090")
BASELINE = "observability/drift_baseline.json"
WARN, DRIFT = 0.1, 0.25
FEATURES = {
    "prompt_tokens": "sum by (le) (increase(prompt_tokens_bucket[{w}]))",
    "reply_tokens": "sum by (le) (increase(reply_tokens_bucket[{w}]))",
    "finish_reason": "sum by (reason) (increase(generate_finished_total[{w}]))",
}


def query(q):
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url) as r:
        return json.load(r)["data"]["result"]


def distribution(name, window):
    rows = query(FEATURES[name].format(w=window))
    if name == "finish_reason":
        counts = {r["metric"]["reason"]: float(r["value"][1]) for r in rows}
    else:
        cumulative = sorted(
            (float(r["metric"]["le"]), r["metric"]["le"], float(r["value"][1]))
            for r in rows
        )
        counts, prev = {}, 0.0
        for _, le, c in cumulative:
            counts["more" if le == "+Inf" else f"<={float(le):g}"] = c - prev
            prev = c
    total = sum(counts.values())
    if total == 0:
        sys.exit(f"no {name} data in the last {window}")
    return {k: v / total for k, v in counts.items()}


def psi(ref, cur):
    eps = 1e-4
    return sum(
        (cur.get(k, 0) + eps - ref.get(k, 0) - eps)
        * math.log((cur.get(k, 0) + eps) / (ref.get(k, 0) + eps))
        for k in set(ref) | set(cur)
    )


def order(k):
    if k.startswith("<="):
        return float(k[2:])
    return math.inf if k == "more" else k


def main():
    mode, window = sys.argv[1], sys.argv[2]
    current = {name: distribution(name, window) for name in FEATURES}
    if mode == "baseline":
        with open(BASELINE, "w") as f:
            json.dump(current, f, indent=1)
        print(f"saved the last {window} of traffic to {BASELINE}")
        return
    with open(BASELINE) as f:
        baseline = json.load(f)
    drifted = False
    for name in FEATURES:
        score = psi(baseline[name], current[name])
        verdict = "DRIFT" if score >= DRIFT else "watch" if score >= WARN else "ok"
        drifted |= score >= DRIFT
        print(f"\n{name}: PSI {score:.3f} {verdict}")
        for k in sorted(set(baseline[name]) | set(current[name]), key=order):
            if not baseline[name].get(k) and not current[name].get(k):
                continue
            print(
                f"  {k:>10}  baseline {baseline[name].get(k, 0):6.1%}  now {current[name].get(k, 0):6.1%}"
            )
    sys.exit(1 if drifted else 0)


if __name__ == "__main__":
    main()
