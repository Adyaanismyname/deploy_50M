import json
import os
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

RES = "loadtest/results"
OUT = "docs/scaling"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID = "#191919", "#666666", "#e5e5e5"

plt.rcParams.update(
    {
        "font.size": 10,
        "axes.edgecolor": GRID,
        "axes.labelcolor": MUTED,
        "axes.titlecolor": INK,
        "axes.titlesize": 11,
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "legend.frameon": False,
        "lines.linewidth": 2,
        "lines.markersize": 7,
        "figure.facecolor": "white",
    }
)


def summary(path):
    with open(path) as f:
        m = json.load(f)["metrics"]
    ok = m.get("ok_duration", {})
    return {
        "tok_s": m.get("tokens", {}).get("rate", 0),
        "p50": ok.get("p(50)", 0) / 1000,
        "p95": ok.get("p(95)", 0) / 1000,
        "p99": ok.get("p(99)", 0) / 1000,
        "rejected": m["http_req_failed"]["value"] * 100,
        "served": m.get("tokens", {}).get("count", 0) / 64,
    }


def save(fig, name):
    os.makedirs(OUT, exist_ok=True)
    fig.tight_layout()
    fig.savefig(f"{OUT}/{name}.png", dpi=150)
    plt.close(fig)


def three_panels(title, series, users):
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6))
    fig.suptitle(title, color=INK, fontsize=12, x=0.01, ha="left")
    for label, color, rows in series:
        axes[0].plot(users, [r["tok_s"] for r in rows], "-o", color=color, label=label)
        axes[1].plot(users, [r["p95"] for r in rows], "-o", color=color, label=label)
        axes[2].plot(
            users, [r["rejected"] for r in rows], "-o", color=color, label=label
        )
    for ax, t in zip(
        axes,
        [
            "Tokens per second",
            "p95 latency of served requests (s)",
            "Requests rejected (%)",
        ],
    ):
        ax.set_title(t, loc="left")
        ax.set_xscale("log")
        ax.set_xticks(users, [str(u) for u in users])
        ax.minorticks_off()
        ax.set_xlabel("Concurrent users")
        ax.set_ylim(bottom=0)
    if len(series) > 1:
        axes[0].legend(loc="upper left")
    return fig


def exp1():
    users = [1, 3, 10, 50, 100]
    rows = [summary(f"{RES}/exp1/vus{u}.json") for u in users]
    save(
        three_panels(
            "One pod (2 CPUs, 2 workers) under fixed concurrency",
            [("one pod", BLUE, rows)],
            users,
        ),
        "exp1_concurrency",
    )
    return dict(zip(users, rows))


def exp2():
    users = [1, 4, 16, 32]
    b = [summary(f"{RES}/exp2/batching_vus{u}.json") for u in users]
    t = [summary(f"{RES}/exp2/threads_vus{u}.json") for u in users]
    fig = three_panels(
        "Continuous batching vs one request per slot (same 2 CPUs)",
        [("continuous batching", BLUE, b), ("one request per slot", ORANGE, t)],
        users,
    )
    save(fig, "exp2_batching")
    return {"batching": dict(zip(users, b)), "threads": dict(zip(users, t))}


def exp3():
    shapes = ["4x2", "2x4", "1x8"]
    names = ["4 pods × 2 CPUs", "2 pods × 4 CPUs", "1 pod × 8 CPUs"]
    colors = [BLUE, ORANGE, AQUA]
    users = [32, 64]
    data = {s: [summary(f"{RES}/exp3/{s}_vus{u}.json") for u in users] for s in shapes}
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    fig.suptitle(
        "Same 8 CPUs, split into pods of different sizes",
        color=INK,
        fontsize=12,
        x=0.01,
        ha="left",
    )
    width = 0.26
    for i, (s, n, c) in enumerate(zip(shapes, names, colors)):
        xs = [j + (i - 1) * (width + 0.02) for j in range(len(users))]
        for ax, key in zip(axes, ["tok_s", "p95"]):
            vals = [r[key] for r in data[s]]
            ax.bar(xs, vals, width, color=c, label=n)
            for x, v in zip(xs, vals):
                ax.text(
                    x,
                    v,
                    f"{v:.0f}" if key == "tok_s" else f"{v:.1f}",
                    ha="center",
                    va="bottom",
                    color=INK,
                    fontsize=8,
                )
    for ax, t in zip(axes, ["Tokens per second", "p95 latency of served requests (s)"]):
        ax.set_title(t, loc="left")
        ax.set_xticks(range(len(users)), [f"{u} users" for u in users])
        ax.grid(axis="x", visible=False)
    axes[0].legend(loc="upper left", fontsize=8, ncol=3)
    axes[0].set_ylim(0, max(r["tok_s"] for v in data.values() for r in v) * 1.3)
    save(fig, "exp3_pod_shapes")
    return {s: dict(zip(users, data[s])) for s in shapes}


def series(name):
    path = f"{RES}/exp4/{name}.json"
    with open(path) as f:
        result = json.load(f)["data"]["result"]
    if not result:
        return [], []
    vals = result[0]["values"]
    return [float(t) for t, _ in vals], [float(v) for _, v in vals]


def exp4():
    if not os.path.exists(f"{RES}/exp4/replicas.json"):
        return None
    t_rep, _ = series("replicas")
    t0 = t_rep[0]
    panels = [
        ("Ready pods", "replicas", BLUE, None),
        ("Requests in flight + waiting (KEDA target: 6 per pod)", "load", BLUE, None),
        ("Successful requests per second", "rps", BLUE, None),
        ("First-token p95 (s), SLO 2 s", "ttft_p95", BLUE, 2),
    ]
    fig, axes = plt.subplots(len(panels), 1, figsize=(10, 9), sharex=True)
    fig.suptitle(
        "Autoscaling under the ramp test (KEDA, 1 to 4 pods)",
        color=INK,
        fontsize=12,
        x=0.01,
        ha="left",
    )
    out = {}
    for ax, (title, name, color, slo) in zip(axes, panels):
        ts, vs = series(name)
        ax.plot([(t - t0) / 60 for t in ts], vs, color=color)
        ax.set_title(title, loc="left")
        ax.set_ylim(bottom=0)
        if slo:
            ax.axhline(slo, color=MUTED, linestyle="--", linewidth=1)
            ax.set_ylim(0, slo * 1.15)
        out[name] = vs
    axes[0].yaxis.get_major_locator().set_params(integer=True)
    axes[-1].set_xlabel("Minutes since the test started")
    save(fig, "exp4_autoscaling")
    starts = []
    seen = set()
    with open(f"{RES}/exp4/pods.txt") as f:
        lines = f.readlines()
    for line in lines:
        parts = line.split()
        if len(parts) == 4 and parts[2] == "True" and parts[0] not in seen:
            created = datetime.fromisoformat(parts[1]).timestamp()
            ready = datetime.fromisoformat(parts[3]).timestamp()
            if created >= t0:
                seen.add(parts[0])
                starts.append(ready - created)
    out["pod_start_s"] = starts
    return out


def exp5():
    with open(f"{RES}/exp5/cold_start.csv") as f:
        rows = [line.strip().split(",") for line in f][1:]
    with open(f"{RES}/exp5/image_sizes.txt") as f:
        sizes = [int(x) / 1e6 for x in f.read().split()]
    data = {
        v: [float(s) for var, _, s in rows if var == v] for v in ["mounted", "baked"]
    }
    fig, ax = plt.subplots(figsize=(7, 2.6))
    labels = [
        f"weights mounted\n(image {sizes[0]:.0f} MB)",
        f"weights baked in\n(image {sizes[1]:.0f} MB)",
    ]
    for i, (v, c) in enumerate(zip(data, [BLUE, ORANGE])):
        ax.plot(data[v], [i] * len(data[v]), "o", color=c, alpha=0.8)
        med = sorted(data[v])[len(data[v]) // 2]
        ax.text(
            max(data[v]) + 0.08,
            i,
            f"median {med:.2f} s",
            va="center",
            color=INK,
            fontsize=9,
        )
    ax.set_yticks([0, 1], labels)
    ax.set_ylim(-0.6, 1.6)
    ax.set_xlim(0, max(max(v) for v in data.values()) + 1)
    ax.set_xlabel("Seconds from docker run to /ready (5 runs each)")
    ax.set_title("Cold start of one container", loc="left")
    ax.grid(axis="y", visible=False)
    save(fig, "exp5_cold_start")
    return {"times": data, "image_mb": sizes}


if __name__ == "__main__":
    print(
        json.dumps(
            {
                "exp1": exp1(),
                "exp2": exp2(),
                "exp3": exp3(),
                "exp4": exp4(),
                "exp5": exp5(),
            },
            indent=1,
            default=lambda x: round(x, 2),
        )
    )
