#!/usr/bin/env python3
"""Plot bench_merkle CSVs: kernel time vs N per variant, and speedup over the naive GPU version.

usage: plot_speedup.py results/merkle/<run>.csv [more.csv ...] [--out fig.pdf] [--metric kernel|total|wall]
                       [--tile 256] [--layout soa]
  Several CSVs (e.g. different GPUs) are drawn on the same axes, one line style per GPU.
  fused / fused_strided rows are filtered to one tile size (--tile, default 256), and all rows to one
  account layout (--layout, default soa = what the pipeline uses; CSVs from before the layout column are aos).

Needs matplotlib (not pinned in requirements.txt yet: member 6 owns that file).

TODO(待確認: 成員 6 的 CPU baseline CSV 格式): the CPU speedup plot (GPU vs OpenMP + AVX-512) needs
member 6's CSV. Once the format is fixed, add a --cpu option that reads it and divides.
"""
import argparse
import csv
import sys
from collections import defaultdict

METRIC_COL = {"kernel": "kernel_ms_median", "total": "total_ms_median", "wall": "wall_ms_median"}
LABEL = {"naive": "naive (1 kernel / level)", "naive_graph": "naive + CUDA Graph",
         "fused": "fused (shared-memory subtree)", "fused_strided": "fused, strided (divergent)"}
COLOR = {"naive": "C0", "naive_graph": "C1", "fused": "C2", "fused_strided": "C3"}  # same color in both panels


def load(path, tile, layout):
    rows = list(csv.DictReader(open(path)))
    if not rows:
        sys.exit(f"{path}: empty")
    gpu = rows[0]["gpu"]
    data = defaultdict(dict)  # variant -> n -> row
    for r in rows:
        if r["variant"].startswith("fused") and int(r["tile"]) != tile:
            continue
        if r.get("layout", "aos") != layout:
            continue
        data[r["variant"]][int(r["n"])] = r
    return gpu, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--out", default="merkle_speedup.pdf")
    ap.add_argument("--metric", choices=METRIC_COL, default="kernel")
    ap.add_argument("--tile", type=int, default=256)
    ap.add_argument("--layout", choices=["aos", "soa"], default="soa")
    a = ap.parse_args()
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        sys.exit("plot_speedup: needs matplotlib (pip install matplotlib)")

    col = METRIC_COL[a.metric]
    fig, (ax_t, ax_s) = plt.subplots(1, 2, figsize=(10, 4))
    styles = ["-", "--", ":", "-."]
    for k, path in enumerate(a.csv):
        gpu, data = load(path, a.tile, a.layout)
        ls = styles[k % len(styles)]
        base = data.get("naive", {})
        for v, by_n in data.items():
            ns = sorted(by_n)
            t = [float(by_n[n][col]) for n in ns]
            ax_t.plot(ns, t, ls, marker="o", color=COLOR.get(v), label=f"{LABEL.get(v, v)} [{gpu}]")
            if base and v != "naive":
                common = [n for n in ns if n in base]
                ax_s.plot(common, [float(base[n][col]) / float(by_n[n][col]) for n in common], ls, marker="o", color=COLOR.get(v),
                          label=f"{LABEL.get(v, v)} [{gpu}]")
    for ax in (ax_t, ax_s):
        ax.set_xscale("log", base=2)
        ax.set_xlabel("N (accounts)")
        ax.grid(True, alpha=0.3)
    ax_t.set_ylabel(f"{a.metric} time, median (ms)")
    ax_s.set_ylabel("speedup over naive GPU")
    ax_s.axhline(1.0, color="gray", lw=0.8)
    ax_t.legend(fontsize=7)
    ax_s.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(a.out)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
