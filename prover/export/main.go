package main

import (
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"

	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	npos "github.com/consensys/gnark-crypto/ecc/bn254/fr/poseidon2"

	"zkcompat/zkc"
)

func hx(e fr.Element) string {
	b := e.Bytes()
	return hex.EncodeToString(b[:])
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func vector(path string) map[string]any {
	f, err := zkc.Load(path)
	must(err)
	levels := zkc.Tree(f.Accounts)
	accs := []map[string]any{}
	for _, a := range f.Accounts {
		m := zkc.Margin(a, f.Price)
		accs = append(accs, map[string]any{
			"id": a.ID, "collateral": a.Collateral, "size_abs": a.SizeAbs,
			"is_short": a.Short, "entry_price": a.Entry,
			"margin_scaled": m.String(), "healthy": m.Sign() >= 0,
			"pack": zkc.Hex(zkc.Pack(a)), "leaf": zkc.Hex(zkc.Leaf(a)),
		})
	}
	lv := [][]string{}
	for _, l := range levels {
		row := []string{}
		for _, e := range l {
			row = append(row, zkc.Hex(e))
		}
		lv = append(lv, row)
	}
	return map[string]any{
		"source": filepath.Base(path), "n": f.N, "block_number": f.BlockNumber, "price": f.Price,
		"accounts": accs, "levels": lv, "root": zkc.Hex(levels[len(levels)-1][0]),
	}
}

func main() {
	params := npos.NewParameters(2, 6, 50)
	perm := npos.NewPermutation(2, 6, 50)

	keys := make([][]string, len(params.RoundKeys))
	for i := range params.RoundKeys {
		keys[i] = make([]string, len(params.RoundKeys[i]))
		for j := range params.RoundKeys[i] {
			keys[i][j] = hx(params.RoundKeys[i][j])
		}
	}
	permVec := func(a, b uint64) map[string]string {
		x := make([]fr.Element, 2)
		x[0].SetUint64(a)
		x[1].SetUint64(b)
		in0, in1 := hx(x[0]), hx(x[1])
		must(perm.Permutation(x))
		return map[string]string{"in0": in0, "in1": in1, "out0": hx(x[0]), "out1": hx(x[1])}
	}
	compVec := func(a, b uint64) map[string]string {
		var l, r fr.Element
		l.SetUint64(a)
		r.SetUint64(b)
		return map[string]string{"left": hx(l), "right": hx(r), "out": hx(zkc.Compress(l, r))}
	}

	bad := zkc.Account{ID: 0, Collateral: 1, SizeAbs: 1500000, Entry: 1950000000, Short: 0}
	bm := zkc.Margin(bad, 2000000000)

	out := map[string]any{
		"notes": []string{
			"Field: BN254 scalar field. Elements are 32-byte big-endian hex, must be < modulus.",
			"Poseidon2, width 2, sbox x^5, 6 full rounds (3+3), 50 partial rounds, 56 rounds total.",
			"Permutation: M_E on input; rounds 0-2 full; rounds 3-52 partial (sbox on element 0 only, M_I); rounds 53-55 full.",
			"Full round: add round key, sbox on both elements, M_E. Partial round: add round key, sbox on element 0, M_I.",
			"M_E = [[2,1],[1,2]], M_I = [[2,1],[1,3]].",
			"Compress(left,right): x = Permutation([left,right]); output = x[1] + right (mod p).",
			"pack = collateral | size_abs<<64 | entry_price<<128 | id<<192 | is_short<<208 (all unsigned, low bits first).",
			"leaf = Compress(pack, 0); node = Compress(left, right). Leaves ordered by id 0..n-1; n is a power of two.",
			"Padding: missing accounts are zero accounts with id = index (the leaf still contains the id).",
			"margin_scaled = (collateral*10^6 + size*(price-entry))*10000 - |size|*price*500, size signed (negative = short).",
			"healthy iff margin_scaled >= 0. Limits: collateral, |size|, entry_price, price < 2^64; id < 2^16; decimals all 6; bps 500.",
			"Public inputs of the circuit, in order: root, price, block_number.",
		},
		"params": map[string]any{
			"width": params.Width, "nb_full_rounds": params.NbFullRounds,
			"nb_partial_rounds": params.NbPartialRounds, "sbox_degree": npos.DegreeSBox(),
			"round_keys": keys,
		},
		"permutation_vectors": []map[string]string{permVec(0, 0), permVec(1, 2)},
		"compress_vectors":    []map[string]string{compVec(0, 0), compVec(1, 2)},
		"account_vectors":     []any{vector("../interfaces/test_vectors/accounts_example.json"), vector("../interfaces/test_vectors/accounts_example_n4.json")},
		"unhealthy_example": map[string]any{
			"collateral": bad.Collateral, "size_abs": bad.SizeAbs, "is_short": bad.Short,
			"entry_price": bad.Entry, "price": 2000000000,
			"margin_scaled": bm.String(), "healthy": bm.Sign() >= 0,
		},
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	must(enc.Encode(out))
}
