package main

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend/groth16"
	bn254 "github.com/consensys/gnark/backend/groth16/bn254"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"zkcompat/zkc"
	"zkpipeline/circuit"
)

func solidityFixture(t *testing.T) (string, string, groth16.VerifyingKey, []byte) {
	t.Helper()
	dir := t.TempDir()
	accounts := []zkc.Account{
		{ID: 0, Collateral: 500000000, SizeAbs: 1500000, Entry: 1950000000},
		{ID: 1, Collateral: 200000000, SizeAbs: 800000, Short: 1, Entry: 2010000000},
	}
	levels := zkc.Tree(accounts)
	root := levels[len(levels)-1][0]
	ccs, err := frontend.Compile(ecc.BN254.ScalarField(), r1cs.NewBuilder,
		&circuit.AuditCircuit{Accounts: make([]circuit.Account, 2)})
	if err != nil {
		t.Fatal(err)
	}
	pk, vk, err := groth16.Setup(ccs)
	if err != nil {
		t.Fatal(err)
	}
	assignment := &circuit.AuditCircuit{Root: root, Price: 2000000000, BlockNumber: 0,
		Accounts: []circuit.Account{
			{ID: 0, Collateral: 500000000, SizeAbs: 1500000, IsShort: 0, EntryPrice: 1950000000},
			{ID: 1, Collateral: 200000000, SizeAbs: 800000, IsShort: 1, EntryPrice: 2010000000},
		}}
	w, err := frontend.NewWitness(assignment, ecc.BN254.ScalarField())
	if err != nil {
		t.Fatal(err)
	}
	proof, err := groth16.Prove(ccs, pk, w)
	if err != nil {
		t.Fatal(err)
	}
	pub, err := w.Public()
	if err != nil {
		t.Fatal(err)
	}
	var p, public, key bytes.Buffer
	_, err = proof.WriteTo(&p)
	if err != nil {
		t.Fatal(err)
	}
	_, err = pub.WriteTo(&public)
	if err != nil {
		t.Fatal(err)
	}
	_, err = vk.WriteTo(&key)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "vk.bin"), key.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	a := Artifact{Format: "gnark-v0.14-bn254-groth16-write-to-v1",
		Proof: hex.EncodeToString(p.Bytes()), Public: hex.EncodeToString(public.Bytes())}
	raw, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "proof.json")
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	return dir, path, vk, proof.(*bn254.Proof).MarshalSolidity()
}

func TestSolidityConversion(t *testing.T) {
	dir, path, _, expected := solidityFixture(t)
	a, err := convertSolidity(dir, path)
	if err != nil {
		t.Fatal(err)
	}
	if a.Proof != "0x"+hex.EncodeToString(expected) || len(expected) != 256 ||
		a.Price != "2000000000" || a.BlockNumber != "0" || len(a.VKHash) != 64 {
		t.Fatalf("unexpected calldata: %+v", a)
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var artifact Artifact
	if err := json.Unmarshal(raw, &artifact); err != nil {
		t.Fatal(err)
	}
	pub, _ := hex.DecodeString(artifact.Public)
	pub[43] ^= 1
	artifact.Public = hex.EncodeToString(pub)
	raw, _ = json.Marshal(artifact)
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := convertSolidity(dir, path); err == nil {
		t.Fatal("tampered public root accepted")
	}
}

func TestSolidityRejectsDifferentSetup(t *testing.T) {
	dir, path, _, _ := solidityFixture(t)
	other, _, _, _ := solidityFixture(t)
	key, err := os.ReadFile(filepath.Join(other, "vk.bin"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "vk.bin"), key, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := convertSolidity(dir, path); err == nil {
		t.Fatal("proof from different setup accepted")
	}
}

// Runs a real freshly generated Groth16 proof through the exported verifier,
// adapter and registry in Foundry's EVM. No GPU, RPC server or mock verifier.
func TestSolidityEVM(t *testing.T) {
	if os.Getenv("ZKLA_TEST_EVM") != "1" {
		t.Skip("set ZKLA_TEST_EVM=1 with forge/solc installed for EVM integration")
	}
	forge, err := exec.LookPath("forge")
	if err != nil {
		t.Fatal(err)
	}
	dir, path := os.Getenv("ZKLA_EVM_KEYS"), os.Getenv("ZKLA_EVM_PROOF")
	var vk groth16.VerifyingKey
	if dir == "" && path == "" {
		dir, path, vk, _ = solidityFixture(t)
	} else {
		if dir == "" || path == "" {
			t.Fatal("set both ZKLA_EVM_KEYS and ZKLA_EVM_PROOF")
		}
		raw, err := os.ReadFile(filepath.Join(dir, "vk.bin"))
		if err != nil {
			t.Fatal(err)
		}
		vk = groth16.NewVerifyingKey(ecc.BN254)
		if _, err := vk.ReadFrom(bytes.NewReader(raw)); err != nil {
			t.Fatal(err)
		}
	}
	a, err := convertSolidity(dir, path)
	if err != nil {
		t.Fatal(err)
	}
	// Never write generated test contracts into the selected key directory.
	project := t.TempDir()
	src := filepath.Join(project, "src")
	if err := os.Mkdir(src, 0700); err != nil {
		t.Fatal(err)
	}
	var verifier bytes.Buffer
	if err := vk.ExportSolidity(&verifier); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(src, "Verifier.sol"), verifier.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"IVerifier.sol", "GnarkVerifierAdapter.sol", "AuditRegistry.sol"} {
		raw, err := os.ReadFile(filepath.Join("../../onchain/contracts/src", name))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(src, name), raw, 0600); err != nil {
			t.Fatal(err)
		}
	}
	harness := fmt.Sprintf(`pragma solidity ^0.8.24;
import "./Verifier.sol";
import "./GnarkVerifierAdapter.sol";
import "./AuditRegistry.sol";
interface Vm { function roll(uint256) external; }
contract RealProofTest {
    function testRealPipelineProof() public {
        Vm(address(uint160(uint256(keccak256("hevm cheat code"))))).roll(%s + 1);
        Verifier verifier = new Verifier();
        GnarkVerifierAdapter adapter = new GnarkVerifierAdapter(verifier);
        AuditRegistry registry = new AuditRegistry(adapter, address(this), 100);
        bytes memory proof = hex"%s";
        registry.commitSnapshot(1, %s, %s, %s);
        (bool ok, bytes memory err) = address(registry).call(
            abi.encodeCall(registry.submitAudit, (1, new bytes(256))));
        require(!ok && bytes4(err) == AuditRegistry.InvalidProof.selector, "accepted zero proof");
        registry.submitAudit(1, proof);
        require(registry.statusOf(1) == AuditRegistry.Status.Verified, "not verified");
        (ok, err) = address(registry).call(abi.encodeCall(registry.submitAudit, (1, proof)));
        require(!ok && bytes4(err) == AuditRegistry.NotCommitted.selector, "accepted replay");
        registry.commitSnapshot(2, %s, %s + 1, %s);
        (ok, err) = address(registry).call(abi.encodeCall(registry.submitAudit, (2, proof)));
        require(!ok && bytes4(err) == AuditRegistry.InvalidProof.selector, "accepted wrong price");
    }
}`, a.BlockNumber, strings.TrimPrefix(a.Proof, "0x"), a.Root, a.Price, a.BlockNumber, a.Root, a.Price, a.BlockNumber)
	if err := os.WriteFile(filepath.Join(src, "RealProof.t.sol"), []byte(harness), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(project, "foundry.toml"), []byte("[profile.default]\nsrc = 'src'\ntest = 'src'\nlibs = []\n"), 0600); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(forge, "test", "--root", project, "--offline", "--match-contract", "RealProofTest", "-vv")
	out, err := cmd.CombinedOutput()
	t.Log(string(out))
	if err != nil {
		t.Fatal(err)
	}
}
