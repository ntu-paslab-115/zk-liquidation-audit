#!/usr/bin/env python3
import csv
import json
import math
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import poseidon2_root as p2

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
CONTRACTS = os.path.join(ROOT_DIR, "contracts")

SCALE = 10**6
BPS = 10_000
MMR_BPS = 500
REWARD_BPS = 1000
USER_OFFSET = 10
GWEI = 10**9


def env(name, default):
    v = os.environ.get(name)
    return type(default)(v) if v not in (None, "") else default

CFG = {
    "rpc": env("RPC", "http://127.0.0.1:8545"),
    "n": env("N", 1024),
    "seed": env("SEED", 42),
    "block_ms": env("BLOCK_MS", 250),
    "epoch_ms": env("EPOCH_MS", 1000),
    "proof_ms": env("PROOF_MS", 300),
    "deadline_blocks": env("DEADLINE_BLOCKS", 12),
    "snapshot_n": env("SNAPSHOT_N", 1024),
    "open_min": env("OPEN_MIN", 5),
    "open_max": env("OPEN_MAX", 12),
    "step_bps": env("STEP_BPS", 10),
    "min_price": env("MIN_PRICE", 2940 * SCALE),
    "max_price": env("MAX_PRICE", 3060 * SCALE),
    "crash_price": env("CRASH_PRICE", 2700 * SCALE),
    "crash_step_bps": env("CRASH_STEP_BPS", 25),
    "skip_id": os.environ.get("SKIP_ID", ""),
    "tag": env("TAG", ""),
}

_rpc_id = 0


def rpc(method, params=None):
    global _rpc_id
    _rpc_id += 1
    body = json.dumps({"jsonrpc": "2.0", "id": _rpc_id, "method": method, "params": params or []}).encode()
    req = urllib.request.Request(CFG["rpc"], body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.load(r)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def rpc_batch(calls):
    global _rpc_id
    if not calls:
        return []
    reqs = []
    for m, p in calls:
        _rpc_id += 1
        reqs.append({"jsonrpc": "2.0", "id": _rpc_id, "method": m, "params": p})
    req = urllib.request.Request(CFG["rpc"], json.dumps(reqs).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        outs = json.load(r)
    outs.sort(key=lambda o: o["id"])
    res = []
    for (m, _), o in zip(calls, outs):
        if "error" in o:
            raise RuntimeError(f"{m}: {o['error']}")
        res.append(o["result"])
    return res

_keccak_cache = {}


def keccak_hex(text):
    if text not in _keccak_cache:
        out = subprocess.run(["cast", "keccak", text], capture_output=True, text=True, check=True).stdout.strip()
        _keccak_cache[text] = out
    return _keccak_cache[text]


def selector(sig):
    return keccak_hex(sig)[:10]


def w(x):
    if isinstance(x, bool):
        x = int(x)
    if isinstance(x, str):
        x = int(x, 16)
    return f"{x:064x}"


def calldata(sig, *args):
    return selector(sig) + "".join(w(a) for a in args)


def calldata_bytes(sig, word_args, blob):
    head = "".join(w(a) for a in word_args)
    offset = 32 * (len(word_args) + 1)
    data = blob.hex()
    pad = (64 - len(data) % 64) % 64
    return selector(sig) + head + w(offset) + w(len(blob)) + data + "0" * pad

PRIO_ORACLE, PRIO_KEEPER, PRIO_OTHER = 30 * GWEI, 20 * GWEI, 1 * GWEI


class Chain:
    def __init__(self):
        dep = json.load(open(os.path.join(CONTRACTS, "deployments", "local.json")))
        self.oracle, self.usdc, self.market, self.registry = dep["oracle"], dep["usdc"], dep["market"], dep["registry"]
        self.accounts = rpc("eth_accounts")
        self.admin, self.sequencer, self.keeper, self.auditor = self.accounts[0:4]
        self.chain_id = int(rpc("eth_chainId"), 16)
        self.pending = []
        self.nonces = {}
        self.block = int(rpc("eth_blockNumber"), 16)
        self.base_ts = int(rpc("eth_getBlockByNumber", ["latest", False])["timestamp"], 16) + 1
        self.t_ms = 0
        self.topic_opened = keccak_hex("PositionOpened(uint256,address,uint256,uint256,bool,uint256)")

    def ts(self):
        return self.base_ts + self.t_ms // 1000

    def user(self, i):
        return self.accounts[USER_OFFSET + i]

    def queue(self, desc, frm, to, data, gas=1_000_000, prio=PRIO_OTHER):
        if frm not in self.nonces:
            self.nonces[frm] = int(rpc("eth_getTransactionCount", [frm, "pending"]), 16)
        tx = {"from": frm, "to": to, "data": data, "gas": hex(gas), "nonce": hex(self.nonces[frm]),
              "maxFeePerGas": hex(200 * GWEI), "maxPriorityFeePerGas": hex(prio)}
        self.nonces[frm] += 1
        self.pending.append((desc, tx))

    def mine(self):
        hashes = rpc_batch([("eth_sendTransaction", [tx]) for _, tx in self.pending]) if self.pending else []
        self.t_ms += CFG["block_ms"]
        rpc("evm_mine", [self.ts()])
        self.block += 1
        receipts = rpc_batch([("eth_getTransactionReceipt", [h]) for h in hashes])
        for (desc, _), rc in zip(self.pending, receipts):
            if rc is None or rc["status"] != "0x1":
                raise RuntimeError(f"交易失敗：{desc}（區塊 {self.block}）")
        self.pending = []
        return receipts

    def call(self, to, data):
        return rpc("eth_call", [{"to": to, "data": data}, "latest"])


def health_margin(acc, price):
    eq = acc["collateral"] * SCALE + acc["size"] * (price - acc["entry_price"])
    return eq, eq * BPS - abs(acc["size"]) * price * MMR_BPS


def user_params(seed, i):
    r = random.Random(f"{seed}-user-{i}")
    collateral = r.randint(100, 10_000) * SCALE
    leverage = r.randint(2, 15)
    is_long = r.random() < 0.5
    wallet_extra = r.randint(0, 5000)
    return collateral, leverage, is_long, collateral + collateral * wallet_extra // BPS


class Sim:
    def __init__(self):
        self.c = Chain()
        self.price_rng = random.Random(f"{CFG['seed']}-price")
        self.open_rng = random.Random(f"{CFG['seed']}-open")
        self.price = int(self.c.call(self.c.oracle, selector("price()")), 16)
        self.proof_blocks = max(1, math.ceil(CFG["proof_ms"] / CFG["block_ms"]))
        self.positions = {}
        self.liquidations = []
        self.epochs = []
        self.epoch_queue = []
        self.last_snapshot_ms = None
        self.last_snapshot_block = 0
        self.skip_id = None if CFG["skip_id"] in ("", "auto") else int(CFG["skip_id"])
        self.skip_auto = CFG["skip_id"] == "auto"
        self.skip_first = None
        iface = os.path.join(ROOT_DIR, "..", "interfaces", "zk_interface.json")
        self.h = p2.Poseidon2(json.load(open(iface))["params"])
        self.epoch_dir = os.path.join(ROOT_DIR, "epochs_" + (CFG["tag"] or "run"))
        if os.path.isdir(self.epoch_dir):
            shutil.rmtree(self.epoch_dir)
        os.makedirs(self.epoch_dir)
        self.snapshots_enabled = True
        self.timing = {}

    def set_price(self, p):
        self.price = p
        self.c.queue(f"setPrice {p}", self.c.admin, self.c.oracle, calldata("setPrice(uint256)", p),
                     prio=PRIO_ORACLE)

    def keeper_sweep(self):
        todo = []
        for pid, acc in self.positions.items():
            if not acc["open"] or health_margin(acc, self.price)[1] >= 0:
                continue
            if self.skip_auto and self.skip_id is None:
                self.skip_id = pid
                print(f"   （keeper 會一直故意漏掉 position {pid}）")
            if pid == self.skip_id:
                if self.skip_first is None:
                    self.skip_first = (self.c.block + 1, self.c.t_ms + CFG["block_ms"])
                continue
            todo.append(pid)
            self.c.queue(f"liquidate {pid}", self.c.keeper, self.c.market, calldata("liquidate(uint256)", pid),
                         prio=PRIO_KEEPER)
        return todo

    def open_position(self, i):
        collateral, leverage, is_long, _ = user_params(CFG["seed"], i)
        size = collateral * leverage * SCALE // self.price
        user = self.c.user(i)
        deadline = self.c.ts() + 86400
        typed = {
            "types": {
                "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                 {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
                "Permit": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"},
                           {"name": "value", "type": "uint256"}, {"name": "nonce", "type": "uint256"},
                           {"name": "deadline", "type": "uint256"}],
            },
            "primaryType": "Permit",
            "domain": {"name": "Mock USD Coin", "version": "1", "chainId": self.c.chain_id,
                       "verifyingContract": self.c.usdc},
            "message": {"owner": user, "spender": self.c.market, "value": collateral, "nonce": 0, "deadline": deadline},
        }
        sig = rpc("eth_signTypedData_v4", [user, json.dumps(typed)])[2:]
        r_, s_, v_ = int(sig[:64], 16), int(sig[64:128], 16), int(sig[128:130], 16)
        data = calldata("openPositionWithPermit(uint256,uint256,bool,uint256,uint8,bytes32,bytes32)",
                        collateral, size, is_long, deadline, v_, r_, s_)
        self.c.queue(f"open user {i}", user, self.c.market, data)

    def record_opens(self):
        logs = rpc("eth_getLogs", [{"fromBlock": hex(self.c.block), "toBlock": hex(self.c.block),
                                    "address": self.c.market, "topics": [self.c.topic_opened]}])
        for lg in logs:
            pid = int(lg["topics"][1], 16)
            d = lg["data"][2:]
            collateral, size, is_long, entry = (int(d[i:i + 64], 16) for i in range(0, 256, 64))
            self.positions[pid] = {"id": pid, "owner": "0x" + lg["topics"][2][-40:], "collateral": collateral,
                                   "size": size if is_long else -size, "entry_price": entry, "open": True,
                                   "opened_block": self.c.block, "opened_timestamp": self.c.ts(),
                                   "opened_time_ms": self.c.t_ms}

    def record_liquidations(self, pids):
        for pid in pids:
            acc = self.positions[pid]
            eq, _ = health_margin(acc, self.price)
            left = eq // SCALE if eq > 0 else 0
            reward = min(acc["collateral"] * REWARD_BPS // BPS, left)
            bad = (-eq + SCALE - 1) // SCALE if eq < 0 else 0
            acc["open"] = False
            self.liquidations.append({
                "position_id": pid, "owner": acc["owner"],
                "collateral": str(acc["collateral"]), "size": str(acc["size"]), "entry_price": str(acc["entry_price"]),
                "opened_block": acc["opened_block"], "opened_timestamp": acc["opened_timestamp"],
                "opened_time_ms": acc["opened_time_ms"],
                "liquidated_block": self.c.block, "liquidated_timestamp": self.c.ts(),
                "liquidated_time_ms": self.c.t_ms, "liquidated_price": str(self.price), "keeper": self.c.keeper,
                "reward": str(reward), "equity_at_liquidation": str(eq // SCALE), "bad_debt": str(bad),
                "epoch": len(self.epochs) + 1,
            })

    def snapshot(self):
        price, block = self.price, self.c.block
        open_ids = sorted(pid for pid, a in self.positions.items() if a["open"])
        n = CFG["snapshot_n"]
        if len(open_ids) > n:
            raise RuntimeError(f"還開著 {len(open_ids)} 個倉位，超過快照的 n = {n}")
        accounts, leaves, unhealthy = [], [], 0
        for idx, pid in enumerate(open_ids):
            a = self.positions[pid]
            accounts.append({"id": idx, "position_id": pid, "collateral": str(a["collateral"]),
                             "size": str(a["size"]), "entry_price": str(a["entry_price"])})
            leaves.append({"id": idx, "collateral": a["collateral"], "size_abs": abs(a["size"]),
                           "entry_price": a["entry_price"], "is_short": 1 if a["size"] < 0 else 0})
            if health_margin(a, price)[1] < 0:
                unhealthy += 1
        leaves += [{"id": i, "collateral": 0, "size_abs": 0, "entry_price": 0, "is_short": 0}
                   for i in range(len(leaves), n)]
        root = p2.merkle_root(self.h, leaves)
        epoch = len(self.epochs) + 1

        d = os.path.join(self.epoch_dir, f"epoch_{epoch:05d}")
        os.makedirs(d)
        snap = {"block_number": block, "price": str(price), "n": n, "accounts": accounts}
        with open(os.path.join(d, "accounts.json"), "w") as f:
            f.write(format_snapshot(snap))
        liqs = [lq for lq in self.liquidations if lq["epoch"] == epoch]
        with open(os.path.join(d, "liquidations.json"), "w") as f:
            f.write(format_liquidations(liqs, epoch=epoch, from_block=self.last_snapshot_block + 1, to_block=block))

        e = {"epoch": epoch, "snapshot_block": block, "snapshot_timestamp": self.c.ts(), "snapshot_time_ms": self.c.t_ms,
             "price": price, "accounts": len(open_ids), "unhealthy": unhealthy, "root": f"{root:064x}",
             "liquidated": len(liqs), "commit_block": self.c.block + 1, "resolved_block": None, "status": "Pending",
             "dir": d}
        e["deadline"] = e["commit_block"] + CFG["deadline_blocks"]
        self.epochs.append(e)
        self.epoch_queue.append(e)
        self.last_snapshot_ms, self.last_snapshot_block = self.c.t_ms, block
        self.c.queue(f"commit epoch {epoch}", self.c.sequencer, self.c.registry,
                     calldata("commitSnapshot(uint256,uint256,uint256,uint256)", epoch, root, price, block))

    def audit_actions(self):
        nxt = self.c.block + 1
        still = []
        for e in self.epoch_queue:
            if e["unhealthy"] == 0 and nxt >= e["commit_block"] + self.proof_blocks:
                self.c.queue(f"submit epoch {e['epoch']}", self.c.auditor, self.c.registry,
                             calldata_bytes("submitAudit(uint256,bytes)", [e["epoch"]], bytes(256)))
                e["status"], e["resolved_block"] = "Verified", nxt
            elif e["unhealthy"] > 0 and nxt > e["deadline"]:
                self.c.queue(f"mark epoch {e['epoch']}", self.c.auditor, self.c.registry,
                             calldata("markUnhealthy(uint256)", e["epoch"]))
                e["status"], e["resolved_block"] = "Unhealthy", nxt
            else:
                still.append(e)
        self.epoch_queue = still

    def block_step(self, new_price, open_users=()):
        self.set_price(new_price)
        liq = self.keeper_sweep()
        for u in open_users:
            self.open_position(u)
        self.audit_actions()
        self.c.mine()
        if liq:
            self.record_liquidations(liq)
        if open_users:
            self.record_opens()
        if self.snapshots_enabled and self.positions and (
                self.last_snapshot_ms is None or self.c.t_ms - self.last_snapshot_ms >= CFG["epoch_ms"]):
            self.snapshot()
        return liq

    def step_price(self):
        move = self.price * self.price_rng.randint(0, CFG["step_bps"]) // BPS
        up = self.price_rng.random() < 0.5
        if up and self.price + move > CFG["max_price"]:
            up = False
        if not up and self.price < CFG["min_price"] + move:
            up = True
        return self.price + move if up else self.price - move

    def run(self):
        n = CFG["n"]
        t0 = time.time()
        rpc("evm_setAutomine", [False])

        for i in range(n):
            amount = user_params(CFG["seed"], i)[3]
            self.c.queue(f"mint user {i}", self.c.admin, self.c.usdc,
                         calldata("mint(address,uint256)", self.c.user(i), amount), gas=150_000)
        self.c.mine()
        self.c.t_ms = 0
        self.timing["fund_s"] = time.time() - t0

        t1 = time.time()
        liq_open, i = 0, 0
        while i < n:
            k = min(self.open_rng.randint(CFG["open_min"], CFG["open_max"]), n - i)
            liq_open += len(self.block_step(self.step_price(), open_users=range(i, i + k)))
            i += k
            if self.c.t_ms % 5000 == 0 or i == n:
                print(f"   {self.c.t_ms / 1000:5.1f} 秒：價格 {self.price / SCALE:8.2f}，累計開倉 {i} / {n}，"
                      f"第 {len(self.epochs)} 期", flush=True)
        self.timing["open_s"] = time.time() - t1
        open_before_crash = sum(1 for a in self.positions.values() if a["open"])
        crash_start = (self.c.t_ms, self.price)
        print(f"   開倉期間 keeper 清算 {liq_open} 個；崩盤前還開著 {open_before_crash} 個")

        t2 = time.time()
        liq_crash = 0
        while self.price > CFG["crash_price"]:
            p = max(self.price * (BPS - CFG["crash_step_bps"]) // BPS, CFG["crash_price"])
            liq_crash += len(self.block_step(p))
            if self.c.t_ms % 2000 == 0 or self.price == CFG["crash_price"]:
                print(f"   {self.c.t_ms / 1000:5.1f} 秒：價格 {self.price / SCALE:8.2f}，崩盤期間累計清算 {liq_crash}，"
                      f"第 {len(self.epochs)} 期", flush=True)
        crash_end_ms = self.c.t_ms
        self.snapshots_enabled = False
        while self.epoch_queue:
            self.block_step(self.price)
        self.timing["crash_s"] = time.time() - t2
        self.timing["total_s"] = time.time() - t0
        return {"liq_open": liq_open, "liq_crash": liq_crash, "open_before_crash": open_before_crash,
                "crash_start": crash_start, "crash_end_ms": crash_end_ms}

    def write_outputs(self, r):
        tag = CFG["tag"] or ("skip" if CFG["skip_id"] else "normal")
        os.makedirs(os.path.join(ROOT_DIR, "results"), exist_ok=True)
        csv_path = os.path.join(ROOT_DIR, "results", f"epochs_{tag}.csv")
        cols = ["epoch", "snapshot_block", "snapshot_time_ms", "snapshot_timestamp", "price", "accounts", "unhealthy",
                "liquidated", "root", "commit_block", "resolved_block", "status"]
        with open(csv_path, "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(cols)
            for e in self.epochs:
                wr.writerow([e[c] for c in cols])
        shutil.copy(csv_path, os.path.join(self.epoch_dir, "epochs.csv"))

        with open(os.path.join(self.epoch_dir, "liquidations_all.json"), "w") as f:
            f.write(format_liquidations(self.liquidations))

        open_onchain = int(self.c.call(self.c.market, selector("openCount()")), 16)
        open_mirror = sum(1 for a in self.positions.values() if a["open"])
        if open_onchain != open_mirror:
            raise RuntimeError(f"還開著的倉位：合約 {open_onchain}、模擬 {open_mirror}，對不上")
        bad_debt = int(self.c.call(self.c.market, selector("totalBadDebt()")), 16)
        reward = int(self.c.call(self.c.usdc, calldata("balanceOf(address)", self.c.keeper)), 16)
        hidden = sum(-health_margin(a, self.price)[0] for a in self.positions.values()
                     if a["open"] and health_margin(a, self.price)[0] < 0) // SCALE
        verified = sum(1 for e in self.epochs if e["status"] == "Verified")
        unhealthy = [e for e in self.epochs if e["status"] == "Unhealthy"]
        bms = CFG["block_ms"]

        print("== 結果")
        print(f"   設定：每個區塊 {bms / 1000:g} 秒、每 {CFG['epoch_ms'] / 1000:g} 秒拍一次快照、"
              f"證明延遲 {self.proof_blocks} 個區塊、deadline {CFG['deadline_blocks']} 個區塊")
        print(f"   模擬時間：開倉 {r['crash_start'][0] / 1000:.1f} 秒、崩盤 {(r['crash_end_ms'] - r['crash_start'][0]) / 1000:.1f} 秒"
              f"（{r['crash_start'][1] / SCALE:.2f} → {CFG['crash_price'] / SCALE:.2f}），共 {self.c.block} 個區塊")
        print(f"   開倉 {CFG['n']}；開倉期間清算 {r['liq_open']}；崩盤前還開著 {r['open_before_crash']}；"
              f"崩盤期間清算 {r['liq_crash']}；最後還開著 {open_mirror}")
        print(f"   稽核 {len(self.epochs)} 期：Verified {verified}、Unhealthy {len(unhealthy)}")
        print(f"   keeper 賺到的清算獎金 = {reward / SCALE:,.2f} USDC")
        print(f"   累計壞帳（已清算的）  = {bad_debt / SCALE:,.2f} USDC")
        print(f"   潛在壞帳（還開著但已虧光的人）= {hidden / SCALE:,.2f} USDC")
        if unhealthy and self.skip_first:
            b0, ms0 = self.skip_first
            first = unhealthy[0]
            delay_blocks = first["resolved_block"] - b0
            print(f"   被漏掉的 position {self.skip_id}：{ms0 / 1000:.2f} 秒（區塊 {b0}）起該清算；"
                  f"第 {first['epoch']} 期（{first['snapshot_time_ms'] / 1000:.2f} 秒的快照）拍到，"
                  f"區塊 {first['resolved_block']} 標記 Unhealthy")
            print(f"   從該清算到被標記：{delay_blocks} 個區塊 ≈ {delay_blocks * bms / 1000:.2f} 秒")
        tm = self.timing
        print(f"   實際耗時：發錢 {tm['fund_s']:.1f} 秒、開倉階段 {tm['open_s']:.1f} 秒、"
              f"崩盤與收尾 {tm['crash_s']:.1f} 秒、合計 {tm['total_s']:.1f} 秒")
        print(f"   每期檔案：{self.epoch_dir}")


def format_snapshot(snap):
    lines = ["{", '  "version": 1,', f'  "block_number": {snap["block_number"]},', f'  "price": "{snap["price"]}",',
             '  "maintenance_margin_bps": 500,', '  "decimals": { "collateral": 6, "size": 6, "price": 6 },',
             f'  "n": {snap["n"]},', '  "accounts": [']
    accs = snap["accounts"]
    for i, a in enumerate(accs):
        comma = "," if i < len(accs) - 1 else ""
        lines.append(f'    {{ "id": {a["id"]}, "position_id": {a["position_id"]}, "collateral": "{a["collateral"]}", '
                     f'"size": "{a["size"]}", "entry_price": "{a["entry_price"]}" }}{comma}')
    lines += ["  ]", "}"]
    return "\n".join(lines) + "\n"


def format_liquidations(liqs, epoch=None, from_block=None, to_block=None):
    head = ["{", '  "version": 1,']
    if epoch is not None:
        head += [f'  "epoch": {epoch},', f'  "from_block": {from_block},', f'  "to_block": {to_block},']
    head += ['  "maintenance_margin_bps": 500,', '  "decimals": { "collateral": 6, "size": 6, "price": 6 },',
             f'  "n": {len(liqs)},', '  "liquidations": [']
    rows = [json.dumps(lq, ensure_ascii=False) for lq in liqs]
    body = [f"    {r}{',' if i < len(rows) - 1 else ''}" for i, r in enumerate(rows)]
    return "\n".join(head + body + ["  ]", "}"]) + "\n"


def main():
    sim = Sim()
    print(f"   設定：N={CFG['n']}、每個區塊 {CFG['block_ms'] / 1000:g} 秒、每 {CFG['epoch_ms'] / 1000:g} 秒拍一次快照、"
          f"證明延遲 {sim.proof_blocks} 個區塊（{CFG['proof_ms']} 毫秒）、deadline {CFG['deadline_blocks']} 個區塊")
    sim.write_outputs(sim.run())


if __name__ == "__main__":
    main()
