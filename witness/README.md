# GPU witness generation (member 2)

`accounts.json` → `witness.bin` for the AuditCircuit, in gnark v0.14.0's binary witness format
(byte-identical to `frontend.NewWitness(...).MarshalBinary()`).

## Generate a witness

Run from the repo root:

```bash
source env.sh
cmake -S . -B build && cmake --build build -j
mkdir -p out
./build/witness/gen_witness example.json out/witness.bin <root_hex>
```

- `root_hex`: Merkle root of the accounts (64 hex chars), from merkle tree.
  Omit it and the root is zero: the file is valid, but the proof will fail.
- Exit code: 0 = all accounts healthy, 3 = written but some account is unhealthy, 1 = error.

Example with the repo's `example.json` (n = 1024, 2 real accounts + 1022 zero accounts):

```bash
./build/witness/gen_witness example.json out/witness.bin \
  2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688
```

**The root changes whenever `accounts.json` changes, recompute it with the Python tool below**.

## Check it

```bash
(cd build/witness && ./test_witness)    # expect ALL PASS
python3 witness/tools/verify_witness.py example.json out/witness.bin \
  --interface interfaces/zk_interface.json --require-root
```

The Python tool also prints the recomputed root (`root (recomputed): ...`), so you can get `root_hex` from it.

## Benchmark

```bash
mkdir -p results
./build/witness/bench_witness --runs 50 --min-log 16 --max-log 24 > results/witness_bench.csv
```

## Files

| Path | Content |
| --- | --- |
| `include/witness.h` | API: `load_accounts`, `gen_witness` (stream-based, for member 4) |
| `src/witness.cu` | Kernels: `naive`, `coalesced`, `staged` (default) + CPU reference |
| `src/margin.cuh` | 256-bit margin / health check |
| `src/accounts.cpp` | accounts.json parser |
| `tools/verify_go` | Optional gnark check (Go env is maintained by member 3) |
