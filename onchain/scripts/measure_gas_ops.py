#!/usr/bin/env python3
import csv
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONTRACTS = os.path.join(HERE, "..", "contracts")
OUT = os.path.join(HERE, "..", "results", "gas_ops.csv")
PORT = os.environ.get("PORT", "8771")
RPC = f"http://127.0.0.1:{PORT}"
ADMIN = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
KEEPER = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True, cwd=CONTRACTS).stdout.strip()


def deploy(name, *ctor):
    args = ["forge", "create", "--broadcast", "--rpc-url", RPC, "--private-key", ADMIN, name]
    if ctor:
        args += ["--constructor-args", *map(str, ctor)]
    for line in run(*args).splitlines():
        if line.startswith("Deployed to:"):
            return line.split()[-1]
    raise RuntimeError(f"部署失敗：{name}")


def calldata_gas(data):
    b = bytes.fromhex(data[2:])
    return sum(4 if x == 0 else 16 for x in b)


def send(to, sig, *args, key=ADMIN):
    r = json.loads(run("cast", "send", "--json", "--rpc-url", RPC, "--private-key", key, to, sig, *map(str, args)))
    if int(r["status"], 16) != 1:
        raise RuntimeError(f"交易失敗：{sig}")
    tx = int(r["gasUsed"], 16)
    cd = calldata_gas(run("cast", "calldata", sig, *map(str, args)))
    return tx, cd, tx - 21000 - cd


def main():
    anvil = subprocess.Popen(["anvil", "--port", PORT, "--silent", "--gas-limit", "1000000000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows = []
    try:
        for _ in range(50):
            try:
                run("cast", "block-number", "--rpc-url", RPC)
                break
            except subprocess.CalledProcessError:
                time.sleep(0.2)
        admin = run("cast", "wallet", "address", ADMIN)
        run("forge", "build", "-q")

        oracle = deploy("src/MockOracle.sol:MockOracle", 3000_000000)
        usdc = deploy("src/MockUSDC.sol:MockUSDC")
        market = deploy("src/PerpMarket.sol:PerpMarket", oracle, usdc, 500, 1000)
        empty = deploy("src/PerpMarket.sol:PerpMarket", oracle, usdc, 500, 1000)
        send(usdc, "mint(address,uint256)", market, 10**12)
        send(usdc, "mint(address,uint256)", admin, 10**15)
        send(usdc, "approve(address,uint256)", market, 2**255)

        def rec(item, r, note=""):
            rows.append({"item": item, "tx_gas": r[0], "calldata_gas": r[1], "exec_gas": r[2], "note": note})
            print(f"{item:32s} tx={r[0]:>9,} exec={r[2]:>9,}  {note}")

        for _ in range(4):
            send(market, "openPosition(uint256,uint256,bool)", 300_000000, 1_000000, "true")
        send(oracle, "setPrice(uint256)", 2750_000000)
        rec("liquidate_first_reward", send(market, "liquidate(uint256)", 0, key=KEEPER), "keeper 第一次領獎金（餘額 0 → 非 0）")
        rec("liquidate_typical", send(market, "liquidate(uint256)", 1, key=KEEPER), "一般情況：有獎金、keeper 已有餘額")
        send(oracle, "setPrice(uint256)", 2600_000000)
        rec("liquidate_first_bad_debt", send(market, "liquidate(uint256)", 2, key=KEEPER), "沒有獎金、合約第一次記壞帳")
        rec("liquidate_bad_debt", send(market, "liquidate(uint256)", 3, key=KEEPER), "沒有獎金、記壞帳")
        send(oracle, "setPrice(uint256)", 3000_000000)

        s0 = send(empty, "scanAll()")
        s4 = send(market, "scanAll()")
        rec("scanAll_no_positions", s0)
        rnd = random.Random(42)
        opened, scans = 0, {}
        for target in (64, 256):
            while opened < target:
                c = (100 + rnd.randrange(9901)) * 10**6
                lev = 2 + rnd.randrange(14)
                send(market, "openPosition(uint256,uint256,bool)", c, c * lev * 10**6 // 3000_000000,
                     str(rnd.random() < 0.5).lower())
                opened += 1
            scans[target] = send(market, "scanAll()")
            rec(f"scanAll_{target}_open_4_closed", scans[target])
        per_open = (scans[256][2] - scans[64][2]) / (256 - 64)
        per_closed = (s4[2] - s0[2]) / 4
        rows.append({"item": "scanAll_per_open_position", "tx_gas": "", "calldata_gas": "",
                     "exec_gas": round(per_open), "note": "(256 個 − 64 個) / 192"})
        rows.append({"item": "scanAll_per_closed_position", "tx_gas": "", "calldata_gas": "",
                     "exec_gas": round(per_closed), "note": "(4 個已平倉 − 沒有倉位) / 4"})
        print(f"scanAll 每個未平倉 {per_open:,.0f}、每個已平倉 {per_closed:,.0f}")

        verifier = deploy("src/Verifier.sol:Verifier")
        adapter = deploy("src/GnarkVerifierAdapter.sol:GnarkVerifierAdapter", verifier)
        registry = deploy("src/AuditRegistry.sol:AuditRegistry", adapter, admin, 12)
        run("cast", "rpc", "--rpc-url", RPC, "anvil_mine", "300")
        with open(os.path.join(CONTRACTS, "test", "fixtures", "proofs_normal.json")) as f:
            p = json.load(f)["proofs"][32]
        root = int(p["root"], 16)
        rec("commitSnapshot", send(registry, "commitSnapshot(uint256,uint256,uint256,uint256)",
                                   1, root, p["price"], p["block_number"]))
        rec("submitAudit", send(registry, "submitAudit(uint256,bytes)", 1, p["proof"]), "真證明（第 33 期）")
        words = [int(p["proof"][2 + 64 * i: 2 + 64 * (i + 1)], 16) for i in range(8)]
        rec("Verifier.verifyProof", send(verifier, "verifyProof(uint256[8],uint256[3])",
                                         "[" + ",".join(map(str, words)) + "]",
                                         f"[{root},{p['price']},{p['block_number']}]"), "直接呼叫 gnark 檢查員")
    finally:
        anvil.terminate()
        anvil.wait()

    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["item", "tx_gas", "calldata_gas", "exec_gas", "note"])
        w.writeheader()
        w.writerows(rows)
    print("寫入", os.path.relpath(OUT))


if __name__ == "__main__":
    sys.exit(main())
