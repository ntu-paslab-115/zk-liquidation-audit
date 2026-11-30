package main

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend"
	"github.com/consensys/gnark/backend/groth16"
	groth16bn254 "github.com/consensys/gnark/backend/groth16/bn254"
	"github.com/consensys/gnark/constraint"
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

		equity := api.Add(
			api.Mul(a.Collateral, zkc.Scale),
			api.Mul(sizeSigned, api.Sub(c.Price, a.EntryPrice)),
		)
		margin := api.Sub(
			api.Mul(equity, zkc.BpsDen),
			api.Mul(a.SizeAbs, c.Price, zkc.Bps),
		)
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

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func compile(n int) constraint.ConstraintSystem {
	t := time.Now()
	ccs, err := frontend.Compile(ecc.BN254.ScalarField(), r1cs.NewBuilder, &AuditCircuit{Accounts: make([]Account, n)})
	must(err)
	fmt.Printf("compile: n=%d constraints=%d (%v)\n", n, ccs.GetNbConstraints(), time.Since(t).Round(time.Millisecond))
	return ccs
}

func setup(dir string, n int) {
	must(os.MkdirAll(dir, 0o755))
	ccs := compile(n)
	t := time.Now()
	pk, vk, err := groth16.Setup(ccs)
	must(err)
	fmt.Printf("setup: %v\n", time.Since(t).Round(time.Millisecond))

	writeFile(filepath.Join(dir, "pk.bin"), func(f *os.File) error { _, err := pk.WriteRawTo(f); return err })
	writeFile(filepath.Join(dir, "vk.bin"), func(f *os.File) error { _, err := vk.WriteRawTo(f); return err })
	writeFile(filepath.Join(dir, "n.txt"), func(f *os.File) error { _, err := fmt.Fprintln(f, n); return err })
	writeFile(filepath.Join(dir, "Verifier.sol"), func(f *os.File) error { return vk.ExportSolidity(f) })
	fmt.Println("wrote", dir+"/{pk.bin,vk.bin,n.txt,Verifier.sol}")
}

func writeFile(path string, fn func(*os.File) error) {
	f, err := os.Create(path)
	must(err)
	defer f.Close()
	must(fn(f))
}

func readKeys(dir string) (int, groth16.ProvingKey, groth16.VerifyingKey) {
	b, err := os.ReadFile(filepath.Join(dir, "n.txt"))
	must(err)
	n, err := strconv.Atoi(strings.TrimSpace(string(b)))
	must(err)
	pk := groth16.NewProvingKey(ecc.BN254)
	vk := groth16.NewVerifyingKey(ecc.BN254)
	f, err := os.Open(filepath.Join(dir, "pk.bin"))
	must(err)
	_, err = pk.UnsafeReadFrom(f)
	f.Close()
	must(err)
	f, err = os.Open(filepath.Join(dir, "vk.bin"))
	must(err)
	_, err = vk.UnsafeReadFrom(f)
	f.Close()
	must(err)
	return n, pk, vk
}

type proofOut struct {
	File        string `json:"file"`
	Root        string `json:"root"`
	Price       string `json:"price"`
	BlockNumber string `json:"block_number"`
	Proof       string `json:"proof"`
	ProveMs     int64  `json:"prove_ms"`
}

func prove(dir, out string, files []string) {
	n, pk, vk := readKeys(dir)
	ccs := compile(n)
	gpu := os.Getenv("GPU") == "1"
	var res []proofOut
	for _, path := range files {
		f, err := zkc.Load(path)
		must(err)
		if f.N != n {
			panic(fmt.Sprintf("%s: n=%d，金鑰是 n=%d", path, f.N, n))
		}
		levels := zkc.Tree(f.Accounts)
		root := levels[len(levels)-1][0].BigInt(new(big.Int))
		acc := make([]Account, n)
		for i, a := range f.Accounts {
			acc[i] = Account{ID: a.ID, Collateral: a.Collateral, SizeAbs: a.SizeAbs, IsShort: a.Short, EntryPrice: a.Entry}
		}
		w, err := frontend.NewWitness(&AuditCircuit{Root: root, Price: f.Price, BlockNumber: f.BlockNumber, Accounts: acc},
			ecc.BN254.ScalarField())
		must(err)
		pub, err := w.Public()
		must(err)

		opts := []backend.ProverOption{}
		if gpu {
			opts = append(opts, backend.WithIcicleAcceleration())
		}
		t := time.Now()
		proof, err := groth16.Prove(ccs, pk, w, opts...)
		if err != nil {
			fmt.Printf("%s: 產生不出證明（快照裡有人不健康）\n", path)
			continue
		}
		ms := time.Since(t).Milliseconds()
		must(groth16.Verify(proof, vk, pub))
		sol := proof.(*groth16bn254.Proof).MarshalSolidity()
		res = append(res, proofOut{File: path, Root: "0x" + fmt.Sprintf("%064x", root), Price: strconv.FormatUint(f.Price, 10),
			BlockNumber: strconv.FormatUint(f.BlockNumber, 10), Proof: "0x" + hex.EncodeToString(sol), ProveMs: ms})
		fmt.Printf("%s: proof %d bytes, prove %d ms\n", path, len(sol), ms)
	}
	b, err := json.MarshalIndent(map[string]any{"proofs": res}, "", "  ")
	must(err)
	must(os.WriteFile(out, append(b, '\n'), 0o644))
	fmt.Printf("wrote %s（%d 份證明）\n", out, len(res))
}

func main() {
	if len(os.Args) >= 3 && os.Args[1] == "setup" {
		n := 1024
		if len(os.Args) > 3 {
			n, _ = strconv.Atoi(os.Args[3])
		}
		setup(os.Args[2], n)
		return
	}
	if len(os.Args) >= 5 && os.Args[1] == "prove" {
		prove(os.Args[2], os.Args[3], os.Args[4:])
		return
	}
	fmt.Println("usage: gnark setup <keydir> [n] | gnark prove <keydir> <out.json> <accounts.json>...")
	os.Exit(1)
}
