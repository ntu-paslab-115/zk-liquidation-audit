package zkc

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"

	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	npos "github.com/consensys/gnark-crypto/ecc/bn254/fr/poseidon2"
)

// Circuit constants. They are compile-time constants inside the circuit.
const (
	Scale     = 1000000 // 10^6: aligns collateral (6 dec) with size*price (12 dec)
	BpsDen    = 10000
	Bps       = 500 // maintenance_margin_bps
	RangeBits = 144 // margin must fit in this many bits (negative values fail)
)

var perm = npos.NewPermutation(2, 6, 50)

type Account struct {
	ID         uint64
	Collateral uint64
	SizeAbs    uint64
	Entry      uint64
	Short      uint64 // 0 = long, 1 = short
}

type File struct {
	BlockNumber uint64
	Price       uint64
	N           int
	Accounts    []Account // padded with zero accounts up to N
}

type jsonAccount struct {
	ID         uint64 `json:"id"`
	Collateral string `json:"collateral"`
	Size       string `json:"size"`
	EntryPrice string `json:"entry_price"`
}

type jsonFile struct {
	Version     int    `json:"version"`
	BlockNumber uint64 `json:"block_number"`
	Price       string `json:"price"`
	Bps         int    `json:"maintenance_margin_bps"`
	Decimals    struct {
		Collateral int `json:"collateral"`
		Size       int `json:"size"`
		Price      int `json:"price"`
	} `json:"decimals"`
	N        int           `json:"n"`
	Accounts []jsonAccount `json:"accounts"`
}

func parseU64(name, s string, allowNeg bool) (uint64, bool, error) {
	v, ok := new(big.Int).SetString(s, 10)
	if !ok {
		return 0, false, fmt.Errorf("%s: not a decimal integer: %q", name, s)
	}
	neg := false
	if v.Sign() < 0 {
		if !allowNeg {
			return 0, false, fmt.Errorf("%s: must not be negative", name)
		}
		neg = true
		v.Neg(v)
	}
	if !v.IsUint64() {
		return 0, false, fmt.Errorf("%s: does not fit in 64 bits", name)
	}
	return v.Uint64(), neg, nil
}

// Load reads and validates accounts.json. Missing accounts are padded with
// zero accounts (id = index), which still produce a leaf (the id is in the leaf).
func Load(path string) (*File, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var jf jsonFile
	if err := json.Unmarshal(raw, &jf); err != nil {
		return nil, err
	}
	if jf.Version != 1 {
		return nil, fmt.Errorf("unsupported version %d", jf.Version)
	}
	if jf.Decimals.Collateral != 6 || jf.Decimals.Size != 6 || jf.Decimals.Price != 6 {
		return nil, fmt.Errorf("decimals must all be 6")
	}
	if jf.Bps != Bps {
		return nil, fmt.Errorf("maintenance_margin_bps must be %d", Bps)
	}
	if jf.N < 1 || jf.N&(jf.N-1) != 0 || jf.N > 1<<16 {
		return nil, fmt.Errorf("n must be a power of two, at most 65536")
	}
	if len(jf.Accounts) > jf.N {
		return nil, fmt.Errorf("more accounts than n")
	}
	price, _, err := parseU64("price", jf.Price, false)
	if err != nil {
		return nil, err
	}
	accs := make([]Account, jf.N)
	for i := range accs {
		accs[i].ID = uint64(i)
	}
	for i, a := range jf.Accounts {
		if a.ID != uint64(i) {
			return nil, fmt.Errorf("account %d: id must equal its index", i)
		}
		coll, _, err := parseU64("collateral", a.Collateral, false)
		if err != nil {
			return nil, fmt.Errorf("account %d: %w", i, err)
		}
		size, neg, err := parseU64("size", a.Size, true)
		if err != nil {
			return nil, fmt.Errorf("account %d: %w", i, err)
		}
		entry, _, err := parseU64("entry_price", a.EntryPrice, false)
		if err != nil {
			return nil, fmt.Errorf("account %d: %w", i, err)
		}
		short := uint64(0)
		if neg {
			short = 1
		}
		accs[i] = Account{ID: a.ID, Collateral: coll, SizeAbs: size, Entry: entry, Short: short}
	}
	return &File{BlockNumber: jf.BlockNumber, Price: price, N: jf.N, Accounts: accs}, nil
}

func Hex(e fr.Element) string {
	b := e.Bytes()
	return hex.EncodeToString(b[:])
}

// Pack = coll | size_abs<<64 | entry<<128 | id<<192 | short<<208
func Pack(a Account) fr.Element {
	v := new(big.Int).SetUint64(a.Short)
	v.Lsh(v, 16).Or(v, new(big.Int).SetUint64(a.ID))
	v.Lsh(v, 64).Or(v, new(big.Int).SetUint64(a.Entry))
	v.Lsh(v, 64).Or(v, new(big.Int).SetUint64(a.SizeAbs))
	v.Lsh(v, 64).Or(v, new(big.Int).SetUint64(a.Collateral))
	var p fr.Element
	p.SetBigInt(v)
	return p
}

func Compress(l, r fr.Element) fr.Element {
	lb, rb := l.Bytes(), r.Bytes()
	out, err := perm.Compress(lb[:], rb[:])
	if err != nil {
		panic(err)
	}
	var o fr.Element
	if err := o.SetBytesCanonical(out); err != nil {
		panic(err)
	}
	return o
}

func Leaf(a Account) fr.Element {
	var zero fr.Element
	return Compress(Pack(a), zero)
}

// Tree returns all levels, levels[0] = leaves, last level = [root].
func Tree(accs []Account) [][]fr.Element {
	level := make([]fr.Element, len(accs))
	for i, a := range accs {
		level[i] = Leaf(a)
	}
	levels := [][]fr.Element{level}
	for len(level) > 1 {
		next := make([]fr.Element, len(level)/2)
		for i := range next {
			next[i] = Compress(level[2*i], level[2*i+1])
		}
		levels = append(levels, next)
		level = next
	}
	return levels
}

// Margin = (coll*10^6 + size*(price-entry))*10000 - |size|*price*bps, size signed.
// Healthy iff Margin >= 0.
func Margin(a Account, price uint64) *big.Int {
	bi := func(x uint64) *big.Int { return new(big.Int).SetUint64(x) }
	diff := new(big.Int).Sub(bi(price), bi(a.Entry))
	signed := bi(a.SizeAbs)
	if a.Short == 1 {
		signed.Neg(signed)
	}
	eq := new(big.Int).Mul(bi(a.Collateral), big.NewInt(Scale))
	eq.Add(eq, new(big.Int).Mul(signed, diff))
	eq.Mul(eq, big.NewInt(BpsDen))
	maint := new(big.Int).Mul(bi(a.SizeAbs), bi(price))
	maint.Mul(maint, big.NewInt(Bps))
	return eq.Sub(eq, maint)
}
