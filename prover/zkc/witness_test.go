package zkc

import (
	"bytes"
	"encoding/binary"
	"encoding/hex"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
)

// Build a producer-format fixture from the published two-account test vector,
// independently of the loader and gnark's serializer.
func exampleWitness(t *testing.T) []byte {
	t.Helper()
	root, err := hex.DecodeString("0a2d94950c90112059534f47f6bb679c482f7bb074b4d740adcc7e64c7b8be99")
	if err != nil {
		t.Fatal(err)
	}
	raw := make([]byte, 12+13*32)
	binary.BigEndian.PutUint32(raw[:4], 3)
	binary.BigEndian.PutUint32(raw[4:8], 10)
	binary.BigEndian.PutUint32(raw[8:12], 13)
	copy(raw[12:44], root)
	values := []uint64{2000000000, 123, 0, 500000000, 1500000, 0, 1950000000, 1, 200000000, 800000, 1, 2010000000}
	for i, value := range values {
		binary.BigEndian.PutUint64(raw[12+(i+2)*32-8:12+(i+2)*32], value)
	}
	return raw
}

func writeWitness(t *testing.T, raw []byte) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "witness.bin")
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestLoadWitnessPublishedVector(t *testing.T) {
	raw := exampleWitness(t)
	f, w, err := LoadWitness(writeWitness(t, raw))
	if err != nil {
		t.Fatal(err)
	}
	if f.N != 2 || f.Price != 2000000000 || f.BlockNumber != 123 || f.Accounts[1].Short != 1 || f.Accounts[1].SizeAbs != 800000 {
		t.Fatalf("unexpected decoded accounts: %+v", f)
	}
	for _, a := range f.Accounts {
		if Margin(a, f.Price).Sign() < 0 {
			t.Fatal("published healthy account decoded as unhealthy")
		}
	}
	var encoded bytes.Buffer
	if _, err := w.WriteTo(&encoded); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(encoded.Bytes(), raw) {
		t.Fatal("native gnark serialization differs from producer-format fixture")
	}
}

func TestLoadWitnessRejectsMalformedInput(t *testing.T) {
	setValue := func(raw []byte, index int, value *big.Int) {
		value.FillBytes(raw[12+index*32 : 12+(index+1)*32])
	}
	cases := []struct {
		name string
		edit func([]byte) []byte
		want string
	}{
		{"short header", func(b []byte) []byte { return b[:11] }, "invalid file size"},
		{"truncated", func(b []byte) []byte { return b[:len(b)-1] }, "length"},
		{"trailing bytes", func(b []byte) []byte { return append(b, 0) }, "length"},
		{"public count", func(b []byte) []byte { binary.BigEndian.PutUint32(b[:4], 2); return b }, "invalid counts"},
		{"total count", func(b []byte) []byte { binary.BigEndian.PutUint32(b[8:12], 14); return b }, "invalid counts"},
		{"nonpower account count", func(b []byte) []byte {
			binary.BigEndian.PutUint32(b[4:8], 15)
			binary.BigEndian.PutUint32(b[8:12], 18)
			return b
		}, "power of two"},
		{"noncanonical field", func(b []byte) []byte { setValue(b, 0, fr.Modulus()); return b }, "decode BN254"},
		{"oversized collateral", func(b []byte) []byte { setValue(b, 4, new(big.Int).Lsh(big.NewInt(1), 64)); return b }, "exceeds uint64"},
		{"invalid short flag", func(b []byte) []byte { setValue(b, 6, big.NewInt(2)); return b }, "is_short"},
		{"wrong account id", func(b []byte) []byte { setValue(b, 8, big.NewInt(0)); return b }, "id must equal"},
		{"wrong root", func(b []byte) []byte { b[43] ^= 1; return b }, "root mismatch"},
		{"changed collateral", func(b []byte) []byte { setValue(b, 4, big.NewInt(500000001)); return b }, "root mismatch"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, _, err := LoadWitness(writeWitness(t, tc.edit(exampleWitness(t))))
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("want error containing %q, got %v", tc.want, err)
			}
		})
	}
}
