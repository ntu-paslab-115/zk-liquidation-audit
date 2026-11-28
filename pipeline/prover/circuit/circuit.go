// Package circuit mirrors member 3's audit constraints without editing that module.
// TestMember3CircuitUnchanged detects drift against prover/audit/main.go.
package circuit

import (
	"github.com/consensys/gnark/frontend"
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
