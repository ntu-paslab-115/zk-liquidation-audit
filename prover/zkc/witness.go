package zkc

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"os"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	"github.com/consensys/gnark/backend/witness"
)

// LoadWitness reads the gnark v0.14 BN254 input-witness format:
// three big-endian uint32 counts (public, secret, total), followed by
// 32-byte big-endian field elements. Public values are root, price, block;
// each account is ID, collateral, size_abs, is_short, entry_price.
// This contains circuit inputs, not the solver's intermediate wire values.
func LoadWitness(path string) (*File, witness.Witness, error) {
	const maxBytes = 12 + (3+5*(1<<16))*fr.Bytes
	f, err := os.Open(path)
	if err != nil {
		return nil, nil, err
	}
	defer f.Close()
	raw, err := io.ReadAll(io.LimitReader(f, maxBytes+1))
	if err != nil {
		return nil, nil, err
	}
	if len(raw) < 12 || len(raw) > maxBytes {
		return nil, nil, fmt.Errorf("witness: invalid file size %d", len(raw))
	}
	public := uint64(binary.BigEndian.Uint32(raw[:4]))
	secret := uint64(binary.BigEndian.Uint32(raw[4:8]))
	total := uint64(binary.BigEndian.Uint32(raw[8:12]))
	if public != 3 || secret == 0 || secret%5 != 0 || total != public+secret {
		return nil, nil, fmt.Errorf("witness: invalid counts public=%d secret=%d total=%d", public, secret, total)
	}
	n := secret / 5
	if n > 1<<16 || n&(n-1) != 0 {
		return nil, nil, fmt.Errorf("witness: account count %d must be a power of two, at most 65536", n)
	}
	if uint64(len(raw)) != 12+total*fr.Bytes {
		return nil, nil, fmt.Errorf("witness: length %d does not match %d field elements", len(raw), total)
	}

	w, err := witness.New(ecc.BN254.ScalarField())
	if err != nil {
		return nil, nil, err
	}
	if _, err := w.ReadFrom(bytes.NewReader(raw)); err != nil {
		return nil, nil, fmt.Errorf("witness: decode BN254 elements: %w", err)
	}
	v := w.Vector().(fr.Vector)
	// ReadFrom rejects noncanonical BN254 field encodings.
	toU64 := func(index int) (uint64, error) {
		if !v[index].IsUint64() {
			return 0, fmt.Errorf("witness: element %d exceeds uint64", index)
		}
		return v[index].Uint64(), nil
	}
	price, err := toU64(1)
	if err != nil {
		return nil, nil, err
	}
	block, err := toU64(2)
	if err != nil {
		return nil, nil, err
	}
	accs := make([]Account, int(n))
	for i := range accs {
		var fields [5]uint64
		for j := range fields {
			fields[j], err = toU64(3 + i*5 + j)
			if err != nil {
				return nil, nil, fmt.Errorf("account %d: %w", i, err)
			}
		}
		if fields[0] != uint64(i) {
			return nil, nil, fmt.Errorf("account %d: id must equal its index", i)
		}
		if fields[3] > 1 {
			return nil, nil, fmt.Errorf("account %d: is_short must be 0 or 1", i)
		}
		accs[i] = Account{ID: fields[0], Collateral: fields[1], SizeAbs: fields[2], Short: fields[3], Entry: fields[4]}
	}
	levels := Tree(accs)
	root := levels[len(levels)-1][0]
	if !root.Equal(&v[0]) {
		return nil, nil, fmt.Errorf("witness: root mismatch: public=%s computed=%s", Hex(v[0]), Hex(root))
	}
	return &File{BlockNumber: block, Price: price, N: int(n), Accounts: accs}, w, nil
}
