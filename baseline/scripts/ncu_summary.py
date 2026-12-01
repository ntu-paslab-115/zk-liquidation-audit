#!/usr/bin/env python3
"""Per-kernel summary of Nsight Compute raw exports, for the integer roofline (member 6).

usage: python3 baseline/scripts/ncu_summary.py results/ncu/<run>/*.raw.csv [--json out.json]
                                              [--roofline-tex fig.tex]

Input: `ncu --import X.ncu-rep --page raw --csv` (scripts/nano5_ncu_roofline.sbatch writes them). Every value
is converted to base units (byte, second, inst, cycle) with the unit row. Launches of the same kernel with the
same grid and block in one file are the same work (the benchmark repeats builds), so their median is used.

Roofline axes: Poseidon2 and the witness use integer arithmetic only, so work = integer thread instructions
(sm__sass_thread_inst_executed_op_integer_pred_on.sum); peak = its .peak_sustained (per cycle, whole GPU) times
the SM clock during profiling; memory = DRAM bytes (dram__bytes.sum), peak = dram__bytes.sum.peak_sustained times
the DRAM clock. ncu locks the clocks to base and flushes the caches before each replay pass, so the durations
are not the benchmark's times; they are consistent with the peaks they are compared with.
Standard library only.
"""
import argparse
import csv
import json
import os
import re
import statistics

PREFIX = {"": 1.0, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "m": 1e-3, "u": 1e-6, "n": 1e-9}
BASE = ("byte", "second", "inst", "cycle", "warp", "block", "register", "thread", "sector", "request")


def scale(unit):
    """Factor to base units for units such as 'Mbyte', 'usecond', 'Kbyte/cycle', 'cycle/nsecond'."""
    total = 1.0
    for k, part in enumerate(unit.split("/")):
        f = 1.0
        for base in BASE:
            if part.endswith(base) and part[: -len(base)] in PREFIX:
                f = PREFIX[part[: -len(base)]]
                break
        total = total * f if k == 0 else total / f
    return total


def load(path):
    rows = list(csv.reader(open(path, newline="")))
    hdr, units, data = rows[0], rows[1], rows[2:]
    out = []
    for r in data:
        d = {}
        for h, u, v in zip(hdr, units, r):
            try:
                d[h] = float(v.replace(",", "")) * scale(u)
            except ValueError:
                d[h] = v
        out.append(d)
    return out


def short_name(k):
    k = k.replace("<unnamed>::", "").replace("zkla::", "").replace("void ", "")
    k = k.replace("(bool)1", "1").replace("(bool)0", "0").replace(", ", ",")
    return re.sub(r"\(.*", "", k)


STALLS = ["long_scoreboard", "short_scoreboard", "wait", "math_pipe_throttle", "barrier", "not_selected",
          "mio_throttle", "lg_throttle", "dispatch_stall", "no_instruction"]


def summarize(path):
    groups = {}
    for d in load(path):
        key = (short_name(d["Kernel Name"]), d["Grid Size"], d["Block Size"])
        groups.setdefault(key, []).append(d)
    res = []
    for (name, grid, block), ds in groups.items():
        m = lambda col: statistics.median(x[col] for x in ds)  # noqa: E731
        t = m("gpu__time_duration.sum")
        ints = m("sm__sass_thread_inst_executed_op_integer_pred_on.sum")
        int_peak = m("sm__sass_thread_inst_executed_op_integer_pred_on.sum.peak_sustained") * m(
            "sm__cycles_elapsed.avg.per_second")
        dram = m("dram__bytes.sum")
        dram_peak = m("dram__bytes.sum.peak_sustained") * m("dram__cycles_elapsed.avg.per_second")
        l2 = m("lts__t_bytes.sum")
        l2_peak = m("lts__t_bytes.sum.peak_sustained") * m("lts__cycles_elapsed.avg") / t
        stalls = {s: m(f"smsp__average_warps_issue_stalled_{s}_per_issue_active.ratio") for s in STALLS}
        res.append({
            "file": os.path.basename(path).replace(".raw.csv", ""), "kernel": name, "grid": grid, "block": block,
            "launches": len(ds), "time_us": t * 1e6,
            "int_inst": ints, "int_rate": ints / t, "int_peak": int_peak, "int_pct": 100 * ints / t / int_peak,
            "dram_bytes": dram, "dram_rate": dram / t, "dram_peak": dram_peak, "dram_pct": 100 * dram / t / dram_peak,
            "l2_bytes": l2, "l2_peak": l2_peak, "l2_pct": 100 * l2 / t / l2_peak,
            "l2_throughput_pct": m("lts__throughput.avg.pct_of_peak_sustained_elapsed"),
            "l1_throughput_pct": m("l1tex__throughput.avg.pct_of_peak_sustained_active"), "ai_dram": ints / dram if dram else float("inf"), "ai_l2": ints / l2 if l2 else float("inf"),
            "ridge": int_peak / dram_peak,
            "sol_compute": m("sm__throughput.avg.pct_of_peak_sustained_elapsed"),
            "sol_memory": m("gpu__compute_memory_throughput.avg.pct_of_peak_sustained_elapsed"),
            "issue_active": m("smsp__issue_active.avg.pct_of_peak_sustained_active"),
            "pipe_fma": m("sm__pipe_fma_cycles_active.avg.pct_of_peak_sustained_active"),
            "pipe_alu": m("sm__pipe_alu_cycles_active.avg.pct_of_peak_sustained_active"),
            "occ_achieved": m("sm__warps_active.avg.pct_of_peak_sustained_active"),
            "occ_theoretical": m("sm__maximum_warps_per_active_cycle_pct"),
            "regs": m("launch__registers_per_thread"), "sms": m("device__attribute_multiprocessor_count"),
            "sm_clock_ghz": m("sm__cycles_elapsed.avg.per_second") / 1e9,
            "stalls": dict(sorted(stalls.items(), key=lambda kv: -kv[1])[:3]),
        })
    return res


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("csv", nargs="+")
    p.add_argument("--json", help="also write all fields as JSON")
    p.add_argument("--roofline-tex", help="also write a standalone pgfplots roofline figure (compile with pdflatex)")
    a = p.parse_args()
    allres = [r for f in sorted(a.csv) for r in summarize(f)]
    r0 = allres[0]
    print(f"peaks during profiling: integer {r0['int_peak'] / 1e12:.2f} Tinst/s at {r0['sm_clock_ghz']:.3f} GHz "
          f"({r0['sms']:.0f} SMs), DRAM {r0['dram_peak'] / 1e12:.2f} TB/s (ridge {r0['ridge']:.1f} inst/byte), "
          f"L2 {r0['l2_peak'] / 1e12:.2f} TB/s (ridge {r0['int_peak'] / r0['l2_peak']:.1f} inst/byte)\n")
    print("| file | kernel | grid | launches | time (us) | int % peak | DRAM % peak | inst/DRAM byte | L2 % peak | inst/L2 byte | "
          "SOL compute % | SOL memory % | issue active % | FMA pipe % | ALU pipe % | occupancy ach./theor. % | regs | top stalls |")
    print("| " + " | ".join(["---"] * 18) + " |")
    for r in allres:
        st = ", ".join(f"{k} {v:.1f}" for k, v in r["stalls"].items())
        print(f"| {r['file']} | {r['kernel']} | {r['grid']} | {r['launches']} | {r['time_us']:.1f} | {r['int_pct']:.1f} | "
              f"{r['dram_pct']:.2f} | {r['ai_dram']:.0f} | {r['l2_pct']:.2f} | {r['ai_l2']:.1f} | {r['sol_compute']:.1f} | {r['sol_memory']:.1f} | "
              f"{r['issue_active']:.1f} | {r['pipe_fma']:.1f} | {r['pipe_alu']:.1f} | "
              f"{r['occ_achieved']:.1f} / {r['occ_theoretical']:.1f} | {r['regs']:.0f} | {st} |")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(allres, f, indent=1)
    if a.roofline_tex:
        write_roofline_tex(allres, a.roofline_tex)


# Kernels drawn in the roofline figure: (label, file, kernel, grid). The file names are those written by
# scripts/nano5_ncu_roofline.sbatch; kernels missing from the inputs are skipped.
ROOFLINE_POINTS = [
    ("Merkle fused: subtrees", "merkle_fused_soa_2p16", "k_subtree<1,1>", "(256, 1, 1)", "big"),
    ("Merkle fused: top 8 levels", "merkle_fused_soa_2p16", "k_subtree<0,1>", "(1, 1, 1)", "big"),
    ("Merkle naive: leaves", "merkle_naive_soa_2p16", "k_leaves", "(256, 1, 1)", "big"),
    ("Witness staged", "witness_2p16", "staged_kernel", "(512, 1, 1)", "big"),
    ("Witness naive", "witness_2p16", "naive_kernel", "(256, 1, 1)", "big"),
    ("Merkle fused: subtrees, $2^{10}$", "merkle_fused_soa_2p10", "k_subtree<1,1>", "(4, 1, 1)", "small"),
    ("Witness staged, $2^{10}$", "witness_2p10", "staged_kernel", "(8, 1, 1)", "small"),
]


def write_roofline_tex(res, path):
    """Standalone pgfplots figure: integer roofline with DRAM (filled) and L2 (hollow) points per kernel."""
    r0 = res[0]
    peak = r0["int_peak"] / 1e12  # Tinst/s
    dram, l2 = r0["dram_peak"] / 1e12, r0["l2_peak"] / 1e12  # TB/s
    find = {(r["file"], r["kernel"], r["grid"]): r for r in res}
    marks = ["*", "square*", "triangle*", "diamond*", "pentagon*", "*", "diamond*"]
    plots = []
    for (label, f, k, g, size), mk in zip(ROOFLINE_POINTS, marks):
        r = find.get((f, k, g))
        if not r:
            continue
        y = r["int_rate"] / 1e12
        color = "black" if size == "big" else "gray"
        hollow = mk.rstrip("*") if mk != "*" else "o"
        plots.append(
            f"\\addplot[{color}, thin, dotted, mark={hollow}, mark options={{solid, fill=white}}, mark size=2.2pt, "
            f"forget plot] coordinates {{({r['ai_l2']:.4g},{y:.4g}) ({r['ai_dram']:.4g},{y:.4g})}};\n"
            f"\\addplot[{color}, only marks, mark={mk}, mark size=2.2pt] coordinates {{({r['ai_dram']:.4g},{y:.4g})}};\n"
            f"\\addlegendentry{{{label}}}\n")
    xmin, xmax = 0.05, 3e4
    rd, rl = peak / dram, peak / l2  # ridge points
    tex = rf"""% Integer roofline of the H100 (generated by baseline/scripts/ncu_summary.py --roofline-tex; do not edit).
% Peaks during profiling (clocks locked to base by ncu): integer {peak:.2f} Tinst/s, DRAM {dram:.2f} TB/s,
% L2 {l2:.2f} TB/s. Filled marker: integer instructions per DRAM byte; hollow marker on the same height: per L2
% byte. Compile: pdflatex {os.path.basename(path)}
\documentclass[border=2pt]{{standalone}}
\usepackage{{pgfplots}}
\pgfplotsset{{compat=1.16}}
\begin{{document}}
\begin{{tikzpicture}}
\begin{{loglogaxis}}[
  width=9cm, height=6.2cm, xmin={xmin}, xmax={xmax}, ymin=0.01, ymax=60,
  xlabel={{Integer instructions per byte}}, ylabel={{Integer instructions (T/s)}},
  legend pos=outer north east, legend style={{font=\scriptsize, draw=none}}, tick label style={{font=\scriptsize}},
  label style={{font=\small}}, log basis x=10, log basis y=10]
\addplot[black, thick, forget plot] coordinates {{({xmin},{dram * xmin:.4g}) ({rd:.4g},{peak:.4g}) ({xmax},{peak:.4g})}};
\addplot[black, dashed, forget plot] coordinates {{({xmin},{l2 * xmin:.4g}) ({rl:.4g},{peak:.4g})}};
\draw[black, thick] (axis cs:{xmin},{dram * xmin:.4g}) -- (axis cs:{rd:.4g},{peak:.4g})
  node[pos=0.86, sloped, below, font=\scriptsize] {{DRAM {dram:.2f} TB/s}};
\draw[black, dashed] (axis cs:{xmin},{l2 * xmin:.4g}) -- (axis cs:{rl:.4g},{peak:.4g})
  node[pos=0.5, sloped, above, font=\scriptsize] {{L2 {l2:.1f} TB/s}};
\node[font=\scriptsize, anchor=south east] at (axis cs:{xmax},{peak:.4g}) {{integer peak {peak:.1f} T/s}};
{"".join(plots)}\end{{loglogaxis}}
\end{{tikzpicture}}
\end{{document}}
"""
    with open(path, "w") as f:
        f.write(tex)


if __name__ == "__main__":
    main()
