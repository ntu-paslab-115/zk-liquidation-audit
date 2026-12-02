#!/usr/bin/env python3
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
BLOCK_LIMIT = 30_000_000
BLOCKS_PER_EPOCH = 4
K = 3


def load_ops():
    with open(os.path.join(ROOT, "results", "gas_ops.csv")) as f:
        return {r["item"]: r for r in csv.DictReader(f)}


def main():
    ops = load_ops()
    tx = lambda k: int(ops[k]["tx_gas"])
    ex = lambda k: int(ops[k]["exec_gas"])
    liq_tx, liq_ex = tx("liquidate_typical"), ex("liquidate_typical")
    scan_base = tx("scanAll_no_positions")
    per_open, per_closed = ex("scanAll_per_open_position"), ex("scanAll_per_closed_position")
    zk_epoch = tx("commitSnapshot") + tx("submitAudit")

    def scan(n_open, n_closed=0):
        return scan_base + per_open * n_open + per_closed * n_closed

    out = []
    fmt = lambda x: f"{x:,.0f}"

    print(f"單位：Gas（整筆交易）。liquidate {liq_tx:,}；ZK 每期 {zk_epoch:,}（commitSnapshot + submitAudit）；"
          f"scanAll = {scan_base:,} + {per_open:,} × 倉位數\n")
    print(f"表一：一次價格更新，其中 {K} 人要清算")
    print("| 倉位數 N | 合約自己算 | keeper 鏈外算 | 省幾倍 | 合約自己算塞得進一個區塊嗎 |")
    print("|---|---|---|---|---|")
    for k in range(4, 17, 2):
        n = 1 << k
        onchain = scan(n) + K * liq_ex
        keeper = K * liq_tx
        fits = "可以" if onchain <= BLOCK_LIMIT else f"不行（要 {onchain / BLOCK_LIMIT:.0f} 個區塊）"
        print(f"| {n:,} | {fmt(onchain)} | {fmt(keeper)} | {onchain / keeper:,.0f} 倍 | {fits} |")
        out.append({"table": "per_update_3_liquidations", "n": n, "onchain": onchain, "keeper": keeper,
                    "keeper_zk": "", "note": fits})

    print("\n表二：每 1 秒（4 次價格更新、1 期 ZK），市場平靜沒人要清算")
    print("| 倉位數 N | 合約自己算 | keeper 鏈外算 | keeper + ZK |")
    print("|---|---|---|---|")
    for k in range(4, 17, 2):
        n = 1 << k
        onchain = BLOCKS_PER_EPOCH * scan(n)
        print(f"| {n:,} | {fmt(onchain)} | 0 | {fmt(zk_epoch)} |")
        out.append({"table": "per_second_calm", "n": n, "onchain": onchain, "keeper": 0, "keeper_zk": zk_epoch,
                    "note": ""})

    d = os.path.join(ROOT, "epochs_normal")
    with open(os.path.join(d, "liquidations_all.json")) as f:
        liqs = json.load(f)["liquidations"]
    opened = {lq["position_id"]: lq["opened_block"] for lq in liqs}
    liq_block = {lq["position_id"]: lq["liquidated_block"] for lq in liqs}
    with open(os.path.join(d, "epochs.csv")) as f:
        epochs = list(csv.DictReader(f))
    for e in epochs:
        with open(os.path.join(d, f"epoch_{int(e['epoch']):05d}", "accounts.json")) as f:
            for a in json.load(f)["accounts"]:
                opened.setdefault(a["position_id"], int(e["snapshot_block"]))
    first = min(opened.values())
    last = max(int(e["resolved_block"]) for e in epochs)
    tot = {"onchain": 0, "keeper": 0, "keeper_zk": 0}
    peak = {"onchain": 0, "keeper": 0}
    commits = {int(e["commit_block"]) for e in epochs}
    resolves = {int(e["resolved_block"]) for e in epochs}
    for b in range(first + 1, last + 1):
        n_open = sum(1 for p, ob in opened.items() if ob < b and liq_block.get(p, 10**9) >= b)
        n_closed = sum(1 for lb in liq_block.values() if lb < b)
        k = sum(1 for lb in liq_block.values() if lb == b)
        onchain = scan(n_open, n_closed) + k * liq_ex
        keeper = k * liq_tx
        zk = (tx("commitSnapshot") if b in commits else 0) + (tx("submitAudit") if b in resolves else 0)
        tot["onchain"] += onchain
        tot["keeper"] += keeper
        tot["keeper_zk"] += keeper + zk
        peak["onchain"] = max(peak["onchain"], onchain)
        peak["keeper"] = max(peak["keeper"], keeper + zk)
    n_blocks = last - first
    print(f"\n表三：整段正常模擬（{n_blocks} 個區塊 ≈ {n_blocks / 4:.0f} 秒、最多 {len(opened):,} 個倉位、"
          f"{len(liqs)} 人被清算、{len(epochs)} 期 ZK）")
    print("| 做法 | 總 Gas | 單一區塊最多 | 相對 keeper + ZK |")
    print("|---|---|---|---|")
    rows3 = [("合約自己算", tot["onchain"], peak["onchain"]),
             ("keeper 鏈外算", tot["keeper"], None),
             ("keeper + ZK", tot["keeper_zk"], peak["keeper"])]
    for name, t, pk in rows3:
        print(f"| {name} | {fmt(t)} | {fmt(pk) if pk else '—'} | {t / tot['keeper_zk']:.1f} 倍 |")
    out.append({"table": "normal_simulation_total", "n": len(opened), "onchain": tot["onchain"],
                "keeper": tot["keeper"], "keeper_zk": tot["keeper_zk"],
                "note": f"{n_blocks} blocks, {len(liqs)} liquidations, {len(epochs)} epochs; "
                        f"peak block onchain {peak['onchain']}, keeper+zk {peak['keeper']}"})

    path = os.path.join(ROOT, "results", "gas_compare.csv")
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["table", "n", "onchain", "keeper", "keeper_zk", "note"])
        w.writeheader()
        w.writerows(out)
    print("\n寫入", os.path.relpath(path))


if __name__ == "__main__":
    main()
