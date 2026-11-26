package main

import (
	"fmt"
	"math/big"
	"os"
	"strconv"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	stdperm "github.com/consensys/gnark/std/permutation/poseidon2"

	"zkcompat/zkc"
)

type Account struct {
	ID         frontend.Variable
	Collateral frontend.Variable
	SizeAbs    frontend.Variable
	IsShort    frontend.Variable
	EntryPrice frontend.Variable
}

// Public input order is the field declaration order: Root, Price, BlockNumber
type AuditCircuit struct {
	Root        frontend.Variable `gnark:",public"`
	Price       frontend.Variable `gnark:",public"`
	BlockNumber frontend.Variable `gnark:",public"`
	Accounts    []Account
}

func (c *AuditCircuit) Define(api frontend.API) error {
	perm, err := stdperm.NewPoseidon2FromParameters(api, 2, 6, 50)
	if err != nil {
		return err
	}

	// Range checks on public inputs; the BlockNumber one also binds it to the circuit.
	api.ToBinary(c.Price, 64)
	api.ToBinary(c.BlockNumber, 64)

	level := make([]frontend.Variable, len(c.Accounts))
	for i, a := range c.Accounts {
		api.AssertIsBoolean(a.IsShort)
		sign := api.Sub(1, api.Mul(2, a.IsShort))
		sizeSigned := api.Mul(a.SizeAbs, sign)

		// margin = (coll*10^6 + size*(price-entry))*10000 - |size|*price*bps
		equity := api.Add(
			api.Mul(a.Collateral, zkc.Scale),
			api.Mul(sizeSigned, api.Sub(c.Price, a.EntryPrice)),
		)
		margin := api.Sub(
			api.Mul(equity, zkc.BpsDen),
			api.Mul(a.SizeAbs, c.Price, zkc.Bps),
		)
		api.ToBinary(margin, zkc.RangeBits) // fails if margin is negative

		// pack = coll | size<<64 | entry<<128 | id<<192 | short<<208
		bits := make([]frontend.Variable, 0, 209)
		bits = append(bits, api.ToBinary(a.Collateral, 64)...)
		bits = append(bits, api.ToBinary(a.SizeAbs, 64)...)
		bits = append(bits, api.ToBinary(a.EntryPrice, 64)...)
		bits = append(bits, api.ToBinary(a.ID, 16)...)
		bits = append(bits, a.IsShort)
		level[i] = perm.Compress(api.FromBinary(bits...), 0)
	}

	for len(level) > 1 {
		next := make([]frontend.Variable, len(level)/2)
		for i := range next {
			next[i] = perm.Compress(level[2*i], level[2*i+1])
		}
		level = next
	}
	api.AssertIsEqual(level[0], c.Root)
	return nil
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func synthetic(n int, bad bool) *zkc.File {
	accs := make([]zkc.Account, n)
	for i := range accs {
		accs[i] = zkc.Account{
			ID: uint64(i), Collateral: 500000000 + uint64(i), SizeAbs: 1500000,
			Entry: 1950000000, Short: uint64(i % 2),
		}
	}
	if bad {
		accs[0].Collateral = 1 // unhealthy long
	}
	return &zkc.File{BlockNumber: 123, Price: 2000000000, N: n, Accounts: accs}
}

func main() {
	if len(os.Args) < 3 {
		fmt.Println("usage: audit gen <n> [bad] | audit file <accounts.json> | audit witness <witness.bin>")
		os.Exit(1)
	}
	var f *zkc.File
	var w witness.Witness
	switch os.Args[1] {
	case "gen":
		n, _ := strconv.Atoi(os.Args[2])
		f = synthetic(n, len(os.Args) > 3 && os.Args[3] == "bad")
	case "file":
		var err error
		f, err = zkc.Load(os.Args[2])
		must(err)
	case "witness":
		var err error
		f, w, err = zkc.LoadWitness(os.Args[2])
		must(err)
		fmt.Printf("loaded binary witness: public=3 accounts=%d secret=%d\n", f.N, 5*f.N)
	default:
		panic("unknown mode")
	}
	n := f.N

	levels := zkc.Tree(f.Accounts)
	rootEl := levels[len(levels)-1][0]
	root := rootEl.BigInt(new(big.Int))
	fmt.Printf("root=%064x\n", root)
	unhealthy := 0
	for i, a := range f.Accounts {
		m := zkc.Margin(a, f.Price)
		if m.Sign() < 0 {
			unhealthy++
		}
		if n <= 8 {
			fmt.Printf("account %d margin_scaled=%s healthy=%v\n", i, m.String(), m.Sign() >= 0)
		}
	}
	fmt.Println("unhealthy accounts:", unhealthy)

	t0 := time.Now()
	ccs, err := frontend.Compile(ecc.BN254.ScalarField(), r1cs.NewBuilder,
		&AuditCircuit{Accounts: make([]Account, n)})
	must(err)
	fmt.Printf("N=%d constraints=%d per_account=%d compile=%v\n",
		n, ccs.GetNbConstraints(), ccs.GetNbConstraints()/n, time.Since(t0))

	pk, vk, err := groth16.Setup(ccs)
	must(err)

	acc := make([]Account, n)
	for i, a := range f.Accounts {
		acc[i] = Account{ID: a.ID, Collateral: a.Collateral, SizeAbs: a.SizeAbs,
			IsShort: a.Short, EntryPrice: a.Entry}
	}
	assign := &AuditCircuit{Root: root, Price: f.Price, BlockNumber: f.BlockNumber, Accounts: acc}
	if w == nil {
		w, err = frontend.NewWitness(assign, ecc.BN254.ScalarField())
		must(err)
	}
	pub, err := w.Public()
	must(err)

	t1 := time.Now()
	proof, err := groth16.Prove(ccs, pk, w)
	if err != nil {
		fmt.Fprintln(os.Stderr, "prove FAILED (expected only for unhealthy input):", err)
		os.Exit(1)
	}
	fmt.Println("cpu prove:", time.Since(t1))
	must(groth16.Verify(proof, vk, pub))
	fmt.Println("cpu verify: PASS")
	if os.Getenv("GPU") == "1" {
		runs := 3
		if v := os.Getenv("RUNS"); v != "" {
			runs, _ = strconv.Atoi(v)
		}
		for i := 0; i < runs; i++ {
			t2 := time.Now()
			gp, err := groth16.Prove(ccs, pk, w, backend.WithIcicleAcceleration())
			must(err)
			fmt.Printf("gpu prove run %d: %v\n", i, time.Since(t2))
			must(groth16.Verify(gp, vk, pub))
			fmt.Printf("gpu verify run %d: PASS\n", i)
		}
	}
	fmt.Println("PASS")
}
