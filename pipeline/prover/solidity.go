package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	"github.com/consensys/gnark/backend/groth16"
	bn254 "github.com/consensys/gnark/backend/groth16/bn254"
	"github.com/consensys/gnark/backend/witness"
)

// SolidityArtifact is accepted by onchain/contracts/src/GnarkVerifierAdapter.sol.
// Integers are strings so JSON consumers never round 256-bit values.
type SolidityArtifact struct {
	Format      string `json:"format"`
	Root        string `json:"root"`
	Price       string `json:"price"`
	BlockNumber string `json:"block_number"`
	Proof       string `json:"proof"`
	VKHash      string `json:"vk_sha256"`
}

// convertSolidity verifies against the selected key before exporting calldata.
// A proof from a different setup must never be submitted as if it used this key.
func convertSolidity(dir, path string) (*SolidityArtifact, error) {
	keyBytes, err := os.ReadFile(filepath.Join(dir, "vk.bin"))
	if err != nil {
		return nil, err
	}
	vk := groth16.NewVerifyingKey(ecc.BN254)
	if _, err = vk.ReadFrom(bytes.NewReader(keyBytes)); err != nil {
		return nil, fmt.Errorf("read verifying key: %w", err)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var a Artifact
	if err = json.Unmarshal(raw, &a); err != nil {
		return nil, err
	}
	if a.Format != "gnark-v0.14-bn254-groth16-write-to-v1" {
		return nil, fmt.Errorf("unsupported proof encoding %q", a.Format)
	}
	p, err := hex.DecodeString(a.Proof)
	if err != nil {
		return nil, fmt.Errorf("proof hex: %w", err)
	}
	pub, err := hex.DecodeString(a.Public)
	if err != nil {
		return nil, fmt.Errorf("public witness hex: %w", err)
	}
	if len(pub) != 12+3*fr.Bytes || binary.BigEndian.Uint32(pub[:4]) != 3 ||
		binary.BigEndian.Uint32(pub[4:8]) != 0 || binary.BigEndian.Uint32(pub[8:12]) != 3 {
		return nil, fmt.Errorf("expected a public-only witness containing exactly three BN254 elements")
	}
	proof := groth16.NewProof(ecc.BN254)
	reader := bytes.NewReader(p)
	if _, err = proof.ReadFrom(reader); err != nil {
		return nil, fmt.Errorf("read proof: %w", err)
	}
	if reader.Len() != 0 {
		return nil, fmt.Errorf("trailing proof bytes")
	}
	w, err := witness.New(ecc.BN254.ScalarField())
	if err != nil {
		return nil, err
	}
	reader = bytes.NewReader(pub)
	if _, err = w.ReadFrom(reader); err != nil {
		return nil, fmt.Errorf("read public witness: %w", err)
	}
	v := w.Vector().(fr.Vector)
	public, err := w.Public()
	if err != nil {
		return nil, err
	}
	if reader.Len() != 0 || len(v) != 3 || len(public.Vector().(fr.Vector)) != 3 {
		return nil, fmt.Errorf("expected exactly root, price, block_number")
	}
	if err = groth16.Verify(proof, vk, w); err != nil {
		return nil, fmt.Errorf("proof does not match selected verifying key/public inputs: %w", err)
	}
	calldata := proof.(*bn254.Proof).MarshalSolidity()
	if len(calldata) != 256 {
		return nil, fmt.Errorf("adapter requires 256-byte proof, got %d", len(calldata))
	}
	hash := sha256.Sum256(keyBytes)
	return &SolidityArtifact{
		Format: "bn254-groth16-solidity-v1", Root: v[0].String(), Price: v[1].String(),
		BlockNumber: v[2].String(), Proof: "0x" + hex.EncodeToString(calldata),
		VKHash: hex.EncodeToString(hash[:]),
	}, nil
}
