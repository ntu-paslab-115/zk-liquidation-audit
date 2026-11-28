#!/usr/bin/env python3
import json
import re
import sys

SCALE = 10**6
BPS = 10_000
MMR_BPS = 500
U64 = 1 << 64
DEC = re.compile(r"^-?[0-9]+$")


class FormatError(Exception):
    pass


def need(cond, msg):
    if not cond:
        raise FormatError(msg)


def parse_u64(name, v, allow_neg=False):
    need(isinstance(v, str) and DEC.match(v), f"{name} 必須是十進位字串，收到 {v!r}")
    neg = v.startswith("-")
    need(allow_neg or not neg, f"{name} 不能是負數")
    x = int(v[1:] if neg else v)
    need(x < U64, f"{name} 必須 < 2^64")
    return -x if neg else x


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def load(path):
    with open(path) as f:
        snap = json.load(f)
    need(snap.get("version") == 1, f"version 必須是 1，收到 {snap.get('version')}")
    need(snap.get("decimals") == {"collateral": 6, "size": 6, "price": 6}, f"decimals 必須都是 6：{snap.get('decimals')}")
    need(snap.get("maintenance_margin_bps") == MMR_BPS, "maintenance_margin_bps 必須是 500")
    n = snap.get("n")
    need(is_int(n) and 1 <= n <= 65536 and n & (n - 1) == 0, f"n 必須是 2 的冪且 ≤ 65536，收到 {n}")
    need(is_int(snap.get("block_number")) and 0 <= snap["block_number"] < U64, "block_number 必須是 uint64 整數")
    price = parse_u64("price", snap.get("price"))
    raw = snap.get("accounts")
    need(isinstance(raw, list) and len(raw) <= n, f"accounts 數量 {len(raw)} 超過 n = {n}")

    accts = []
    for i, a in enumerate(raw):
        need(is_int(a.get("id")) and a["id"] == i, f"第 {i} 筆：id 必須等於陣列位置 {i}，收到 {a.get('id')}")
        accts.append({
            "id": i,
            "collateral": parse_u64(f"第 {i} 筆 collateral", a.get("collateral")),
            "size": parse_u64(f"第 {i} 筆 size", a.get("size"), allow_neg=True),
            "entry_price": parse_u64(f"第 {i} 筆 entry_price", a.get("entry_price")),
        })
    return snap, accts, price, n


def margin_scaled(a, price):
    eq = a["collateral"] * SCALE + a["size"] * (price - a["entry_price"])
    return eq * BPS - abs(a["size"]) * price * MMR_BPS


def main():
    if len(sys.argv) < 2:
        print("usage: check_snapshot.py accounts.json")
        sys.exit(2)
    try:
        snap, accts, price, n = load(sys.argv[1])
    except FormatError as e:
        print(f"FORMAT ERROR : {e}")
        sys.exit(2)

    bad = [a["id"] for a in accts if margin_scaled(a, price) < 0]
    print(f"accounts     : {len(accts)}（n = {n}，尾端補 {n - len(accts)} 個零帳戶）")
    print(f"price        : {price / SCALE:.2f} USD")
    print(f"block_number : {snap['block_number']}")
    if bad:
        print(f"UNHEALTHY    : {len(bad)} 個帳戶 → 證明產生不出來。id = {bad[:20]}")
        sys.exit(1)
    print("UNHEALTHY    : 0 → 全部健康，可以產生證明")


if __name__ == "__main__":
    main()
