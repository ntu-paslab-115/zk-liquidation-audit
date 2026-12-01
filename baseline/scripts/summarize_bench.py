#!/usr/bin/env python3
"""Summarize CPU benchmark CSVs (bench_merkle_cpu / bench_witness_cpu) over rounds (member 6).

usage: python3 baseline/scripts/summarize_bench.py CSV [CSV ...] [--n 65536] [--module merkle|witness]

Each (module, variant, threads, n) has one ms_median per round (scripts/run_bench.sh repeats the sweep;
several CSVs count as more rounds). Printed: the number of rounds, the median of those per-round medians
(the number for the paper), their minimum and maximum (error bars), and max / min. CSVs from before the
`round` column count as one round each. Standard library only.
"""
import argparse
import csv
import statistics
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("csv", nargs="+")
    p.add_argument("--n", type=int, help="only this number of accounts")
    p.add_argument("--module", choices=["merkle", "witness"], help="only this module")
    a = p.parse_args()

    rows = {}  # (module, variant, threads, n) -> {(file, round): ms_median}
    for path in a.csv:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                n = int(r["n"])
                if (a.n and n != a.n) or (a.module and r["module"] != a.module):
                    continue
                key = (r["module"], r["variant"], int(r["threads"]), n)
                rows.setdefault(key, {})[(path, r.get("round", "1"))] = float(r["ms_median"])
    if not rows:
        sys.exit("summarize_bench: no matching rows")

    print("| module | variant | threads | n | rounds | median (ms) | min | max | max/min |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    variant_order = {"scalar": 0, "omp": 1, "omp_avx512": 2}
    for key in sorted(rows, key=lambda k: (k[0], k[3], variant_order.get(k[1], 9), k[2])):
        v = list(rows[key].values())
        module, variant, threads, n = key
        print(f"| {module} | {variant} | {threads} | 2^{n.bit_length() - 1} | {len(v)} | "
              f"{statistics.median(v):.5g} | {min(v):.5g} | {max(v):.5g} | {max(v) / min(v):.2f} |")


if __name__ == "__main__":
    main()
