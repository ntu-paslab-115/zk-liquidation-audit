// Verifies a witness.bin produced by the CUDA implementation against gnark itself.
//
//   1. gnark can unmarshal it (witness.UnmarshalBinary)
//   2. byte-for-byte equal to the witness gnark builds from the same accounts.json
//      (frontend.NewWitness on the AuditCircuit assignment, root from zkc.Tree)
//   3. optional --prove: compile, Groth16 setup, prove with OUR witness, verify (small n only)
//
// usage: go run . <accounts.json> <witness.bin> [--prove]
package main

import (
	"bytes"
	"fmt"
	"math/big"
	"os"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	stdperm "github.com/consensys/gnark/std/permutation/poseidon2"

	"zkcompat/zkc"
)

// Copy of audit.AuditCircuit (package main there, so it cannot be imported). Keep in sync.
type Account struct {
	ID         frontend.Variable
	Collateral frontend.Variable
	SizeAbs    frontend.Variable
	IsShort    frontend.Variable
	EntryPrice frontend.Variable
}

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
	api.ToBinary(c.Price, 64)
	api.ToBinary(c.BlockNumber, 64)
	level := make([]frontend.Variable, len(c.Accounts))
	for i, a := range c.Accounts {
		api.AssertIsBoolean(a.IsShort)
		sign := api.Sub(1, api.Mul(2, a.IsShort))
		sizeSigned := api.Mul(a.SizeAbs, sign)
		equity := api.Add(api.Mul(a.Collateral, zkc.Scale), api.Mul(sizeSigned, api.Sub(c.Price, a.EntryPrice)))
		margin := api.Sub(api.Mul(equity, zkc.BpsDen), api.Mul(a.SizeAbs, c.Price, zkc.Bps))
		api.ToBinary(margin, zkc.RangeBits)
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

func fail(format string, a ...any) {
	fmt.Printf("FAIL: "+format+"\n", a...)
	os.Exit(1)
}

func main() {
	if len(os.Args) < 3 {
		fmt.Println("usage: verify <accounts.json> <witness.bin> [--prove]")
		os.Exit(2)
	}
	prove := len(os.Args) > 3 && os.Args[3] == "--prove"

	f, err := zkc.Load(os.Args[1])
	if err != nil {
		fail("load accounts: %v", err)
	}
	levels := zkc.Tree(f.Accounts)
	root := levels[len(levels)-1][0].BigInt(new(big.Int))

	// 1. gnark can parse our file
	raw, err := os.ReadFile(os.Args[2])
	if err != nil {
		fail("read witness: %v", err)
	}
	ours, err := witness.New(ecc.BN254.ScalarField())
	if err != nil {
		fail("%v", err)
	}
	if err := ours.UnmarshalBinary(raw); err != nil {
		fail("gnark UnmarshalBinary: %v", err)
	}
	fmt.Println("[1] gnark UnmarshalBinary: ok")

	// 2. byte-equal to gnark's own witness for the same input
	acc := make([]Account, f.N)
	for i, a := range f.Accounts {
		acc[i] = Account{ID: a.ID, Collateral: a.Collateral, SizeAbs: a.SizeAbs, IsShort: a.Short, EntryPrice: a.Entry}
	}
	assign := &AuditCircuit{Root: root, Price: f.Price, BlockNumber: f.BlockNumber, Accounts: acc}
	ref, err := frontend.NewWitness(assign, ecc.BN254.ScalarField())
	if err != nil {
		fail("NewWitness: %v", err)
	}
	refRaw, err := ref.MarshalBinary()
	if err != nil {
		fail("%v", err)
	}
	if !bytes.Equal(raw, refRaw) {
		if len(raw) != len(refRaw) {
			fail("size differs: ours %d, gnark %d", len(raw), len(refRaw))
		}
		for i := range raw {
			if raw[i] != refRaw[i] {
				el := (i - 12) / 32
				fail("first differing byte %d (element %d): ours %02x, gnark %02x (root expected %064x)", i, el, raw[i], refRaw[i], root)
			}
		}
	}
	fmt.Printf("[2] byte-identical to gnark witness (%d bytes, root %064x)\n", len(raw), root)

	if !prove {
		fmt.Println("PASS (use --prove to also run Groth16 with this witness)")
		return
	}
	// 3. prove + verify with our witness
	ccs, err := frontend.Compile(ecc.BN254.ScalarField(), r1cs.NewBuilder, &AuditCircuit{Accounts: make([]Account, f.N)})
	if err != nil {
		fail("compile: %v", err)
	}
	pk, vk, err := groth16.Setup(ccs)
	if err != nil {
		fail("setup: %v", err)
	}
	proof, err := groth16.Prove(ccs, pk, ours)
	if err != nil {
		fail("prove with our witness: %v", err)
	}
	pub, err := ours.Public()
	if err != nil {
		fail("%v", err)
	}
	if err := groth16.Verify(proof, vk, pub); err != nil {
		fail("verify: %v", err)
	}
	fmt.Printf("[3] Groth16 prove + verify with our witness: ok (constraints=%d)\n", ccs.GetNbConstraints())
	fmt.Println("PASS")
}
