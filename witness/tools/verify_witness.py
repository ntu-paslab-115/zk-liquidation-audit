#!/usr/bin/env python3
"""Independent checker for witness.bin (no shared code with the C++/CUDA implementation).

Checks, from the interface spec (zk_interface.json notes + audit.AuditCircuit):
  1. gnark header: nbPublic=3, nbSecret=5n, nbElements=3+5n, file size
  2. every element < BN254 scalar modulus
  3. public part: Price, BlockNumber match accounts.json
  4. secret part: per account ID, Collateral, SizeAbs, IsShort, EntryPrice match accounts.json
     (with zero-account padding, id = index)
  5. margin (big-int) for every account -> reports unhealthy accounts (proof would fail)
  6. Root: recompute the Poseidon2 Merkle root (params from zk_interface.json, self-tested
     against its permutation/compress vectors) and compare with the witness. A zero root is
     reported as "not filled" instead of an error unless --require-root.

usage: verify_witness.py accounts.json witness.bin [--interface zk_interface.json] [--require-root]
exit code: 0 ok, 1 mismatch / malformed, 2 usage, 3 well-formed but some account unhealthy
"""
import argparse
import json
import struct
import sys

P = 21888242871839275222246405745257275088548364400416034343698204186575808495617  # BN254 Fr
SCALE, BPS_DEN, BPS = 10**6, 10000, 500
FIELDS = ("ID", "Collateral", "SizeAbs", "IsShort", "EntryPrice")


# ---------------------------------------------------------------- Poseidon2 (width 2)
class Poseidon2:
    def __init__(self, params):
        self.rf = params["nb_full_rounds"]
        self.rp = params["nb_partial_rounds"]
        self.rk = [[int(x, 16) for x in r] for r in params["round_keys"]]
        assert params["width"] == 2 and params["sbox_degree"] == 5
        assert len(self.rk) == self.rf + self.rp

    @staticmethod
    def _me(a, b):  # [[2,1],[1,2]]
        return (2 * a + b) % P, (a + 2 * b) % P

    @staticmethod
    def _mi(a, b):  # [[2,1],[1,3]]
        return (2 * a + b) % P, (a + 3 * b) % P

    def permute(self, a, b):
        a, b = self._me(a, b)
        half = self.rf // 2
        for r in range(self.rf + self.rp):
            k = self.rk[r]
            if r < half or r >= half + self.rp:  # full round
                a, b = pow((a + k[0]) % P, 5, P), pow((b + k[1]) % P, 5, P)
                a, b = self._me(a, b)
            else:  # partial round
                a = pow((a + k[0]) % P, 5, P)
                a, b = self._mi(a, b)
        return a, b

    def compress(self, left, right):
        return (self.permute(left, right)[1] + right) % P

    def self_test(self, iface):
        for v in iface["permutation_vectors"]:
            got = self.permute(int(v["in0"], 16), int(v["in1"], 16))
            if got != (int(v["out0"], 16), int(v["out1"], 16)):
                raise SystemExit("Poseidon2 self-test failed (permutation vector)")
        for v in iface["compress_vectors"]:
            if self.compress(int(v["left"], 16), int(v["right"], 16)) != int(v["out"], 16):
                raise SystemExit("Poseidon2 self-test failed (compress vector)")


def merkle_root(pos, accounts):
    level = []
    for a in accounts:
        pack = a["coll"] | a["size"] << 64 | a["entry"] << 128 | a["id"] << 192 | a["short"] << 208
        level.append(pos.compress(pack, 0))
    while len(level) > 1:
        level = [pos.compress(level[2 * i], level[2 * i + 1]) for i in range(len(level) // 2)]
    return level[0]


# ---------------------------------------------------------------- accounts.json
def load_accounts(path):
    j = json.load(open(path))
    n = int(j["n"])
    accs = [dict(id=i, coll=0, size=0, entry=0, short=0) for i in range(n)]
    for i, a in enumerate(j["accounts"]):
        assert int(a["id"]) == i, f"account {i}: id must equal index"
        s = int(a["size"])
        accs[i] = dict(id=i, coll=int(a["collateral"]), size=abs(s), entry=int(a["entry_price"]), short=int(s < 0))
    return int(j["price"]), int(j["block_number"]), n, accs


def margin(a, price):
    signed = -a["size"] if a["short"] else a["size"]
    return (a["coll"] * SCALE + signed * (price - a["entry"])) * BPS_DEN - a["size"] * price * BPS


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("accounts")
    ap.add_argument("witness")
    ap.add_argument("--interface", help="zk_interface.json (enables root check)")
    ap.add_argument("--require-root", action="store_true", help="fail if the witness root is zero")
    args = ap.parse_args()

    price, block, n, accs = load_accounts(args.accounts)
    raw = open(args.witness, "rb").read()
    errors = []

    def err(msg):
        errors.append(msg)
        if len(errors) <= 20:
            print("  FAIL", msg)

    # 1. header
    if len(raw) < 12:
        raise SystemExit("witness.bin too short")
    nb_pub, nb_sec, nb_el = struct.unpack(">III", raw[:12])
    print(f"header: nbPublic={nb_pub} nbSecret={nb_sec} nbElements={nb_el} (n={n})")
    if (nb_pub, nb_sec, nb_el) != (3, 5 * n, 3 + 5 * n):
        err(f"header expected (3, {5*n}, {3+5*n})")
    if len(raw) != 12 + 32 * nb_el:
        err(f"file size {len(raw)} != {12 + 32 * nb_el}")
    el = [int.from_bytes(raw[12 + 32 * i: 44 + 32 * i], "big") for i in range((len(raw) - 12) // 32)]

    # 2. canonical
    bad_range = [i for i, x in enumerate(el) if x >= P]
    if bad_range:
        err(f"{len(bad_range)} elements >= modulus (first at index {bad_range[0]})")

    # 3. public
    if len(el) >= 3:
        if el[1] != price:
            err(f"Price: witness {el[1]} != accounts.json {price}")
        if el[2] != block:
            err(f"BlockNumber: witness {el[2]} != accounts.json {block}")

    # 4. secret
    for i, a in enumerate(accs):
        exp = (a["id"], a["coll"], a["size"], a["short"], a["entry"])
        got = el[3 + 5 * i: 8 + 5 * i]
        for f, e, g in zip(FIELDS, exp, got):
            if e != g:
                err(f"account {i} {f}: witness {g} != expected {e}")

    # 5. health
    unhealthy = [i for i, a in enumerate(accs) if margin(a, price) < 0]
    print(f"accounts: {n}, unhealthy: {len(unhealthy)}" + (f" (first: {unhealthy[:5]})" if unhealthy else ""))

    # 6. root
    root_w = el[0] if el else 0
    if args.interface:
        iface = json.load(open(args.interface))
        pos = Poseidon2(iface["params"])
        pos.self_test(iface)
        root = merkle_root(pos, accs)
        print(f"root (recomputed): {root:064x}")
        if root_w == 0:
            (err if args.require_root else print)("  root in witness is zero (not filled by member 1 yet)")
        elif root_w != root:
            err(f"Root: witness {root_w:064x} != recomputed")
    elif root_w == 0:
        print("root in witness is zero (pass --interface to recompute)")

    if errors:
        print(f"RESULT: FAIL ({len(errors)} problems)")
        return 1
    if unhealthy:
        print("RESULT: witness well-formed, but proof will fail (unhealthy accounts)")
        return 3
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
