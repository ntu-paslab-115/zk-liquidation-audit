# baseline: CPU baseline (member 6)

CPU versions of the GPU modules, for the paper's speedup and scaling numbers. The output must be bit-identical to the GPU modules, so the spec is **`interfaces/zk_interface.json`** (the json wins over this README).

Done: **Poseidon2 Merkle tree** and **witness generation** (each `scalar` and `omp`). Not yet: AVX-512 version.

- C++17 + OpenMP, no CUDA in the library (`include/cpu_baseline.h`). The tests link member 1's and member 2's
  GPU libraries to compare results.
- Same output as `merkle_tree/`: 2n − 1 nodes, leaves first, root last, standard form, 4 × uint64 little-endian.
- Same output as `witness/`: `witness.bin` byte for byte (12-byte header, then 3 + 5n elements of 32 bytes).

## Build and test

From the repo root, after `source env.sh` (top-level build; `baseline/` is in the top-level `CMakeLists.txt`):

```bash
cmake -S . -B build && cmake --build build -j && ctest --test-dir build/baseline
```

`test_merkle_cpu` checks, in order:

| Check | Against |
| --- | --- |
| Fr add / sub / Montgomery mul, 5,185 cases | Python big integers (`merkle_tree/tests/gen_fr_vectors.py`) |
| Poseidon2 permutation and compress | `permutation_vectors`, `compress_vectors` in the spec |
| pack and **every tree level** for n = 2, 4 | `account_vectors` in the spec |
| root of `example.json` (n = 1024) | `2f535ee3…6688`, the root in member 1's and member 2's READMEs |
| whole tree for n = 1 .. 2^16, scalar and omp (1, 3, all threads) | member 1's GPU `build_merkle_host` (skipped without a GPU) |

`test_witness_cpu` checks:

| Check | Against |
| --- | --- |
| health check: `unhealthy_example`, the two `account_vectors` accounts, margin = 0 exactly (healthy) and 1 below (unhealthy) | the spec, hand-computed |
| health check, 2,000,000 random accounts with mixed bit lengths | member 2's `is_healthy` (`witness/src/margin.cuh`) |
| header, n = 1 .. 2^24 | member 2's `witness_header` |
| body for `accounts_example.json` (n = 2), `accounts_example_n4.json`, `example.json` (n = 1024), root from `build_merkle_cpu` | the roots in the spec / READMEs, member 2's CPU reference `gen_witness_cpu` and GPU `gen_witness` |
| body for random accounts, n = 1, 3, 1000, 2^10 .. 2^18, scalar and omp (1, 3, all threads) | member 2's `gen_witness_cpu` and GPU `gen_witness` |

Every body is filled with `0xAB` before each run, so a byte that is not written is caught. Two more ctests run
the whole CPU path on `accounts_example_n4.json` and `example.json` (`cpu_gen_witness`, below) and check the file
with member 2's `witness/tools/verify_witness.py --require-root`, which shares no code with the C++: it re-reads
the accounts, recomputes the Poseidon2 root and every margin with Python big integers.

## API

```cpp
#include "cpu_baseline.h"   // link target: cpu_baseline

zkla::cpu::AccountsView v = {id, collateral, size_abs, entry_price, is_short};  // host SoA arrays, padded to n
std::vector<zkla::cpu::Fr> tree(2 * n - 1);
int rc = zkla::cpu::build_merkle_cpu(v, n, tree.data(), zkla::cpu::MerkleVariant::Omp);
// root: tree[2n - 2]
```

`AccountsView` has the fields of member 2's `zkla::AccountsHost`, so accounts loaded with `zkla::load_accounts`
can be passed directly (`h.id.data()`, …). Same input rules as `build_merkle_soa`: n a power of two ≤ 2^16,
`id[i] == i`, `is_short` 0 or 1.

```cpp
uint8_t root[32];
zkla::cpu::fr_to_be32(tree[2 * n - 2], root);                       // the root as a witness element
std::vector<uint8_t> file(zkla::cpu::kWitnessHeaderBytes + zkla::cpu::witness_body_bytes_cpu(n));
zkla::cpu::witness_header_cpu(n, file.data());
long long bad = zkla::cpu::build_witness_cpu(v, n, price, block_number, root,
                                             file.data() + zkla::cpu::kWitnessHeaderBytes,
                                             zkla::cpu::WitnessVariant::Omp);
// bad: number of unhealthy accounts (the proof would fail if > 0), -1 for bad arguments
```

`root` may be `nullptr` (written as zeros, as member 2's). `build_witness_cpu` takes any n ≥ 1; the 2^16
limit comes from `load_accounts` and the circuit, not from this function.

| Variant | What it does |
| --- | --- |
| `Scalar` | one thread, no OpenMP |
| `Omp` | Merkle: one parallel region; each tree level is an `omp for` (static schedule); the implicit barrier between levels is the synchronization. Witness: one `omp for` over the accounts (static schedule), unhealthy count by `reduction`. Threads: `OMP_NUM_THREADS` or `omp_set_num_threads` |

### accounts.json → witness.bin on the CPU

```bash
build/baseline/cpu_gen_witness example.json witness.bin      # threads: OMP_NUM_THREADS
```

Loads with member 2's `load_accounts` (same validation and zero-account padding), computes the root with
`build_merkle_cpu` and the body with `build_witness_cpu`. Exit code 0 = all healthy, 3 = written but some account
is unhealthy, 1 = error (the same codes as member 2's `gen_witness`). The output equals member 2's `gen_witness`
output byte for byte (`cmp`, `example.json`).

## Benchmark

```bash
baseline/scripts/run_bench.sh                       # merkle and witness, one CSV
baseline/scripts/run_bench.sh witness               # or: run_bench.sh [all|merkle|witness] [build_dir] [options]
```

The script refuses to run if the 1-minute load average is above 1.0 (`ZKLA_MAX_LOAD`): the machines are
shared, and another job on even one core slows every level of the `omp` variant, because each level waits for
its slowest thread. `ZKLA_FORCE=1` overrides it, for development runs only. It sets
`OMP_PLACES=cores OMP_PROC_BIND=close` (one thread per physical core) and writes to `results/baseline/`:

- `<host>_<cpu>_<date>.csv`: the measurements
- `env_<same>.txt`: `tools/record_env.sh` plus the CMake flags, `-march` and OpenMP settings of the build

`bench_merkle_cpu` and `bench_witness_cpu` options (the script passes the same options to both):

| Option | Default | Meaning |
| --- | --- | --- |
| `--log-min`, `--log-max` | 10, 16 | N = 2^log-min .. 2^log-max (max 16 for merkle, 24 for witness) |
| `--reps`, `--warmup` | 20, 3 | timed and untimed runs per row |
| `--variants` | `scalar,omp` | which builders to time |
| `--threads` | `1,2,4,8,16,32,36` | thread counts for `omp` (`scalar` always uses 1) |
| `--out` | stdout | CSV file |
| `--append` | 0 | 1 = append to `--out` without a header line |

Merkle: the inputs are the same deterministic accounts as `merkle_tree/bench/bench_merkle.cu`. Before timing,
every `omp` tree is compared with the `scalar` tree; on any difference the benchmark stops without writing
numbers. The timed region is the whole build (leaves, all levels, conversion to standard form); no JSON parsing.

Witness: the inputs are the same synthetic accounts as member 2's `witness/tools/bench_witness.cu` (mt19937_64
seed 42, price 2000000000, block 123, root zeros). Before timing, every `omp` body and unhealthy count is
compared with `scalar`'s. The timed region is `build_witness_cpu`: the whole body and the health check. The
output buffer is allocated and written once before timing.

### CSV columns

| Column | Meaning |
| --- | --- |
| `cpu`, `compiler` | CPU model (`/proc/cpuinfo`), compiler version |
| `module` | `merkle` or `witness` |
| `variant`, `threads` | builder and OpenMP thread count |
| `n`, `reps`, `warmup` | number of accounts; timed / untimed runs |
| `ms_median`, `ms_min`, `ms_max` | time in milliseconds (host `steady_clock`) |

Merkle: compare `ms_median` with the GPU CSV's `kernel_ms_median` (build only) or `total_ms_median` (with the
host-to-device copy). Witness: compare with member 2's `kernel_us` (kernel only) or `total_us` (with
`h2d_us` + `d2h_us`); member 2's CSV is in **microseconds**. Which one the paper uses is still to be agreed with
members 1 and 2.

## How it works

| File | Contents |
| --- | --- |
| `src/fr64.h` | BN254 Fr with 4 × 64-bit limbs, Montgomery multiplication (CIOS, no-carry variant), add, sub |
| `src/poseidon2_cpu.h` | Poseidon2 permutation and compress; round keys from `merkle_tree/params/poseidon2_bn254_w2.h` |
| `src/merkle_cpu.cpp` | Merkle `scalar` and `omp` builders, the public functions |
| `src/witness_cpu.cpp` | witness body and header, health check |
| `tests/test_merkle_cpu.cpp`, `tests/test_witness_cpu.cpp` | the checks above |
| `tools/cpu_gen_witness.cpp` | accounts.json → witness.bin on the CPU |
| `bench/bench_merkle_cpu.cpp`, `bench/bench_witness_cpu.cpp` | timing, CSV out |
| `scripts/run_bench.sh` | load check, OpenMP placement, environment record |

Health check without negative numbers: with L = collateral · 10^10, M = |size| · |price − entry| · 10^4 and
R = |size| · price · 500, margin_scaled = L + M − R if the position gains (long with price ≥ entry, or short with
price < entry), else L − M − R. So healthy iff L + M ≥ R (gain) or L ≥ M + R (loss). M < 2^142, so these are
unsigned 192-bit compares. Member 2's `margin.cuh` computes the same value in 256-bit two's complement.

Why not reuse `merkle_tree/include/fr.cuh`: it uses 8 × 32-bit limbs because GPUs multiply 32 × 32 → 64 bits
fast. x86-64 multiplies 64 × 64 → 128 bits, so 4 limbs need 16 multiplications per product instead of 64. The
GPU layout on the CPU would make the baseline slower than necessary, which is not a fair comparison.

The spec files are reused, not copied: the round-key header and both test-vector generators are member 1's
(`merkle_tree/params/`, `merkle_tree/tests/gen_*.py`), so a change to `zk_interface.json` reaches both modules.

**Development numbers** (paslab57 = lab A1, Xeon w9-3475X 36 cores, gcc 13.3 `-O3 -march=native`, 10 reps,
2026-11-28; `results/baseline/paslab57_Xeon-w9-3475X_20261128_182249.csv`). **Not for the paper**: the load
average was about 3 (other users' jobs), so these were run with `ZKLA_FORCE=1`.

| median (ms) | 2^10 | 2^13 | 2^16 |
| --- | --- | --- | --- |
| scalar | 10.99 | 90.88 | 741.39 |
| omp, 1 thread | 10.68 | 90.53 | 750.69 |
| omp, 16 threads | 0.99 | 6.60 | 53.43 |
| omp, 36 threads | 0.82 | 5.74 | 44.09 |

One hash takes about 5.7 µs on one core (741 ms / 131,071 hashes). Up to 16 threads the time drops almost
linearly (14× at 16 threads for 2^16); from 16 to 36 threads it barely improves. The likely cause is the load
during the run: if one thread shares its core with another job, every level waits for that thread. Re-measure on
an idle machine before drawing conclusions about scaling above 16 threads.

Second development run, both modules (`results/baseline/paslab57_Xeon-w9-3475X_20261128_221414.csv`, 20 reps,
load average 1.8 at the start and 3.0 at the end; same machine and build, `ZKLA_FORCE=1`, **not for the paper**):

| median (ms) | 2^10 | 2^13 | 2^16 |
| --- | --- | --- | --- |
| merkle scalar | 10.83 | 84.90 | 693.31 |
| merkle omp, 16 threads | 0.86 | 6.63 | 52.13 |
| merkle omp, 32 threads | 0.84 | 6.44 | 29.83 |
| merkle omp, 36 threads | 0.74 | 5.72 | 44.01 |
| witness scalar | 0.0106 | 0.0942 | 0.890 |
| witness omp, 8 threads | 0.0046 | 0.0152 | 0.112 |
| witness omp, 32 threads | 0.0104 | 0.0142 | 0.0437 |
| witness omp, 36 threads | 0.0108 | 0.0168 | 0.0633 |

- Merkle 2^16: 32 threads took 29.8 ms here but 49.6 ms in the first run, and 36 threads was slower than 32 in
  both. During both runs another user's process used 100% of one core. With 36 threads one of our threads must
  share a core with it; with 32 threads it may not. This supports the load explanation above; only an idle
  machine can settle it.
- Witness 2^16 scalar: 0.89 ms = 13.6 ns per account (160 bytes written). The best time is 32 threads, 20× faster.
  At 2^10 (160 KB of output) more than 8 threads is slower: starting and joining the threads costs more than the
  work.
- The witness body at 2^16 is 10.5 MB, and the CPU has 72 MB of L2 and 82.5 MB of L3. The benchmark writes the
  same buffer in every run, so at n ≤ 2^16 it measures writes into cache, not into DRAM. Keep this in mind when
  reading the GB/s that `bench_witness_cpu` prints.

Not done yet: the AVX-512 (IFMA) version of the field multiplication, measurements on an idle machine.
