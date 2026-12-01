// Persistent adapter for member 4. It uses member 3's circuit and witness validator.
package main

import (
	"bufio"
	"bytes"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"syscall"
	"time"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend"
	"github.com/consensys/gnark/backend/groth16"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/constraint/solver"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/r1cs"
	"github.com/consensys/gnark/logger"
	"zkcompat/zkc"
	"zkpipeline/circuit"
)

func check(err error) {
	if err != nil {
		panic(err)
	}
}
func write(path string, v io.WriterTo) {
	f, e := os.Create(path)
	check(e)
	_, e = v.WriteTo(f)
	ce := f.Close()
	check(e)
	check(ce)
}
func read(path string, v io.ReaderFrom) {
	f, e := os.Open(path)
	check(e)
	defer f.Close()
	_, e = v.ReadFrom(f)
	check(e)
}
func millis(t time.Time) float64 { return float64(time.Since(t).Nanoseconds()) / 1e6 }
func cpuMillis() float64 {
	var r syscall.Rusage
	check(syscall.Getrusage(syscall.RUSAGE_SELF, &r))
	return float64(r.Utime.Sec+r.Stime.Sec)*1000 + float64(r.Utime.Usec+r.Stime.Usec)/1000
}
func emit(v any) { check(json.NewEncoder(os.Stdout).Encode(v)) }

type Request struct {
	Witness string `json:"witness"`
	Output  string `json:"output"`
}
type Artifact struct {
	Format string `json:"format"`
	Proof  string `json:"proof_hex"`
	Public string `json:"public_witness_hex"`
}

func main() {
	// gnark's default logger uses stdout, reserved here for the JSON-lines protocol.
	logger.Disable()
	if len(os.Args) < 4 {
		panic("usage: pipeline_prover setup N KEYDIR | serve KEYDIR cpu|gpu | verify KEYDIR PROOF.json | export-solidity KEYDIR Verifier.sol | solidity KEYDIR PROOF.json OUTPUT.json")
	}
	mode, dir := os.Args[1], os.Args[2]
	if mode == "setup" {
		n, e := strconv.Atoi(os.Args[2])
		check(e)
		if n < 1 || n > 65536 || n&(n-1) != 0 {
			panic("invalid N")
		}
		dir = os.Args[3]
		check(os.Mkdir(dir, 0700))
		t := time.Now()
		ccs, e := frontend.Compile(ecc.BN254.ScalarField(), r1cs.NewBuilder, &circuit.AuditCircuit{Accounts: make([]circuit.Account, n)})
		check(e)
		pk, vk, e := groth16.Setup(ccs)
		check(e)
		write(filepath.Join(dir, "circuit.bin"), ccs)
		write(filepath.Join(dir, "pk.bin"), pk)
		write(filepath.Join(dir, "vk.bin"), vk)
		check(os.WriteFile(filepath.Join(dir, "n.txt"), []byte(strconv.Itoa(n)), 0600))
		emit(map[string]any{"n": n, "constraints": ccs.GetNbConstraints(), "setup_ms": millis(t)})
		return
	}
	if mode == "solidity" {
		if len(os.Args) != 5 {
			panic("usage: pipeline_prover solidity KEYDIR PROOF.json OUTPUT.json")
		}
		a, err := convertSolidity(dir, os.Args[3])
		check(err)
		raw, err := json.MarshalIndent(a, "", "  ")
		check(err)
		check(os.WriteFile(os.Args[4], append(raw, '\n'), 0644))
		emit(map[string]any{"verified": true, "solidity_proof_bytes": 256, "output": os.Args[4]})
		return
	}
	vk := groth16.NewVerifyingKey(ecc.BN254)
	read(filepath.Join(dir, "vk.bin"), vk)
	if mode == "export-solidity" {
		f, err := os.Create(os.Args[3])
		check(err)
		err = vk.ExportSolidity(f)
		closeErr := f.Close()
		check(err)
		check(closeErr)
		emit(map[string]any{"verifier": os.Args[3], "keys": dir})
		return
	}
	if mode == "verify" {
		raw, e := os.ReadFile(os.Args[3])
		check(e)
		var a Artifact
		check(json.Unmarshal(raw, &a))
		if a.Format != "gnark-v0.14-bn254-groth16-write-to-v1" {
			panic("unsupported proof encoding")
		}
		p, e := hex.DecodeString(a.Proof)
		check(e)
		pub, e := hex.DecodeString(a.Public)
		check(e)
		proof := groth16.NewProof(ecc.BN254)
		_, e = proof.ReadFrom(bytes.NewReader(p))
		check(e)
		w, e := witness.New(ecc.BN254.ScalarField())
		check(e)
		_, e = w.ReadFrom(bytes.NewReader(pub))
		check(e)
		check(groth16.Verify(proof, vk, w))
		emit(map[string]any{"verified": true})
		return
	}
	if mode != "serve" {
		panic("unknown mode")
	}
	accel := os.Args[3]
	if accel != "cpu" && accel != "gpu" {
		panic("backend must be cpu or gpu")
	}
	if accel == "gpu" && !gpuEnabled {
		panic("GPU backend requires go build -tags=icicle")
	}
	waitMode := os.Getenv("ZKLA_CUDA_WAIT_MODE")
	if waitMode != "" && waitMode != "auto" && waitMode != "sleep" {
		panic("CUDA wait mode must be auto or sleep")
	}
	if accel == "gpu" {
		configureCUDAWait(waitMode)
	}
	t := time.Now()
	ccs := groth16.NewCS(ecc.BN254)
	read(filepath.Join(dir, "circuit.bin"), ccs)
	pk := groth16.NewProvingKey(ecc.BN254)
	read(filepath.Join(dir, "pk.bin"), pk)
	nb, e := os.ReadFile(filepath.Join(dir, "n.txt"))
	check(e)
	n, e := strconv.Atoi(string(nb))
	check(e)
	// NumCPU can exceed this worker's budget under a multi-prover scheduler.
	// Bound solver tasks as well as the Go runtime's concurrently executing threads.
	solverTasks := runtime.GOMAXPROCS(0)
	opts := []backend.ProverOption{backend.WithSolverOptions(solver.WithNbTasks(solverTasks))}
	if accel == "gpu" {
		opts = append(opts, backend.WithIcicleAcceleration())
	}
	emit(map[string]any{"ready": true, "backend": accel, "load_keys_ms": millis(t),
		"gomaxprocs": runtime.GOMAXPROCS(0), "solver_tasks": solverTasks, "visible_cpus": runtime.NumCPU(), "cuda_wait": waitMode})
	scanner := bufio.NewScanner(os.Stdin)
	for scanner.Scan() {
		var req Request
		check(json.Unmarshal(scanner.Bytes(), &req))
		cpuStart := cpuMillis()
		t = time.Now()
		f, w, e := zkc.LoadWitness(req.Witness)
		check(e)
		if f.N != n {
			panic("witness N differs from circuit")
		}
		loadMS := millis(t)
		pub, e := w.Public()
		check(e)
		t = time.Now()
		proof, e := groth16.Prove(ccs, pk, w, opts...)
		check(e)
		proveMS := millis(t)
		t = time.Now()
		check(groth16.Verify(proof, vk, pub))
		verifyMS := millis(t)
		t = time.Now()
		var pb, wb bytes.Buffer
		_, e = proof.WriteTo(&pb)
		check(e)
		_, e = pub.WriteTo(&wb)
		check(e)
		raw, e := json.Marshal(Artifact{"gnark-v0.14-bn254-groth16-write-to-v1", hex.EncodeToString(pb.Bytes()), hex.EncodeToString(wb.Bytes())})
		check(e)
		check(os.WriteFile(req.Output, raw, 0600))
		emit(map[string]any{"verified": true, "load_ms": loadMS, "prove_ms": proveMS, "verify_ms": verifyMS, "write_ms": millis(t), "cpu_ms": cpuMillis() - cpuStart})
	}
	check(scanner.Err())
}
