#!/usr/bin/env python3
import argparse
import json
import os
import sys

P = 21888242871839275222246405745257275088548364400416034343698204186575808495617


class Poseidon2:
    def __init__(self, params):
        assert params["width"] == 2 and params["sbox_degree"] == 5
        self.rf = params["nb_full_rounds"]
        self.rp = params["nb_partial_rounds"]
        self.rk = [[int(x, 16) for x in r] for r in params["round_keys"]]
        assert len(self.rk) == self.rf + self.rp

    @staticmethod
    def _me(a, b):
        return (2 * a + b) % P, (a + 2 * b) % P

    @staticmethod
    def _mi(a, b):
        return (2 * a + b) % P, (a + 3 * b) % P

    def permute(self, a, b):
        a, b = self._me(a, b)
        half = self.rf // 2
        for r, keys in enumerate(self.rk):
            full = r < half or r >= half + self.rp
            if full:
                a = pow((a + keys[0]) % P, 5, P)
                b = pow((b + keys[1]) % P, 5, P)
                a, b = self._me(a, b)
            else:
                a = pow((a + keys[0]) % P, 5, P)
                a, b = self._mi(a, b)
        return a, b

    def compress(self, left, right):
        return (self.permute(left, right)[1] + right) % P


def pack(acc):
    return (acc["collateral"] | (acc["size_abs"] << 64) | (acc["entry_price"] << 128)
            | (acc["id"] << 192) | (acc["is_short"] << 208))


def merkle_root(h, accounts):
    level = [h.compress(pack(a), 0) for a in accounts]
    assert len(level) & (len(level) - 1) == 0, "葉子數必須是 2 的冪"
    while len(level) > 1:
        level = [h.compress(level[i], level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def self_test(h, iface):
    for v in iface["permutation_vectors"]:
        out = h.permute(int(v["in0"], 16), int(v["in1"], 16))
        assert out == (int(v["out0"], 16), int(v["out1"], 16)), "permutation test vector 不符"
    for v in iface["compress_vectors"]:
        assert h.compress(int(v["left"], 16), int(v["right"], 16)) == int(v["out"], 16), "compress test vector 不符"
    for v in iface["account_vectors"]:
        accs = [{k: a[k] for k in ("id", "collateral", "size_abs", "entry_price", "is_short")} for a in v["accounts"]]
        for a, ref in zip(accs, v["accounts"]):
            assert pack(a) == int(ref["pack"], 16), "pack test vector 不符"
            assert h.compress(pack(a), 0) == int(ref["leaf"], 16), "leaf test vector 不符"
        n = v["n"]
        accs += [{"id": i, "collateral": 0, "size_abs": 0, "entry_price": 0, "is_short": 0} for i in range(len(accs), n)]
        assert merkle_root(h, accs) == int(v["root"], 16), f"root test vector 不符（{v['source']}）"


def load_accounts(path):
    snap = json.load(open(path))
    n = snap["n"]
    accs = []
    for i, a in enumerate(snap["accounts"]):
        assert a["id"] == i, f"第 {i} 筆 id 必須等於位置"
        size = int(a["size"])
        accs.append({"id": i, "collateral": int(a["collateral"]), "size_abs": abs(size),
                     "entry_price": int(a["entry_price"]), "is_short": 1 if size < 0 else 0})
    accs += [{"id": i, "collateral": 0, "size_abs": 0, "entry_price": 0, "is_short": 0} for i in range(len(accs), n)]
    return accs


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("accounts")
    ap.add_argument("--interface", default=os.path.join(here, "..", "..", "interfaces", "zk_interface.json"))
    ap.add_argument("--decimal", action="store_true")
    args = ap.parse_args()

    iface = json.load(open(args.interface))
    h = Poseidon2(iface["params"])
    self_test(h, iface)
    root = merkle_root(h, load_accounts(args.accounts))
    print(root if args.decimal else f"{root:064x}")


if __name__ == "__main__":
    sys.exit(main())
