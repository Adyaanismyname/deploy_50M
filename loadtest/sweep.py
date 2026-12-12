"""Steady load at several user counts; prints one markdown row per level."""

import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://localhost:8001"


def scrape():
    text = urllib.request.urlopen(BASE + "/metrics").read().decode()
    buckets = {}
    for le, v in re.findall(
        r'generate_first_token_seconds_bucket\{le="([^"]+)"\} (\S+)', text
    ):
        buckets[float(le)] = float(v)
    tokens = float(
        re.search(r"^generated_tokens_total (\S+)", text, re.MULTILINE).group(1)
    )
    return buckets, tokens


def first_token_p95(a, b):
    delta = {le: b[le] - a[le] for le in b}
    total = delta[float("inf")]
    return next((le for le in sorted(delta) if delta[le] >= 0.95 * total), None)


levels = [int(x) for x in sys.argv[1].split(",")]
duration = sys.argv[2] if len(sys.argv) > 2 else "40s"
print(
    "| users | req/s | tokens/s | p50 s | p95 s | p99 s | failed | first token p95 (bucket) |"
)
print("|---|---|---|---|---|---|---|---|")
for n in levels:
    a, t0 = scrape()
    start = time.time()
    subprocess.run(
        [
            "k6",
            "run",
            "-q",
            "-e",
            f"VUS={n}",
            "-e",
            f"DURATION={duration}",
            "--summary-trend-stats=med,p(95),p(99)",
            "--summary-export=/tmp/k6-sweep.json",
            "loadtest/steady.js",
        ],
        check=True,
        capture_output=True,
    )
    elapsed = time.time() - start
    b, t1 = scrape()
    m = json.loads(Path("/tmp/k6-sweep.json").read_text())["metrics"]
    d = m["http_req_duration"]
    print(
        f"| {n} | {m['http_reqs']['count'] / elapsed:.2f} | {(t1 - t0) / elapsed:.0f} | "
        f"{d['med'] / 1000:.2f} | {d['p(95)'] / 1000:.2f} | {d['p(99)'] / 1000:.2f} | "
        f"{m['http_req_failed']['value'] * 100:.1f}% | <= {first_token_p95(a, b)} s |",
        flush=True,
    )
    time.sleep(5)
