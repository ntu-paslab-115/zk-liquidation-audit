# baseline: CPU baseline (member 6)

CPU versions of the GPU modules, for the paper's speedup and scaling numbers. The output must be bit-identical to the GPU modules, so the spec is **`interfaces/zk_interface.json`** (the json wins over this README).

Done: **Poseidon2 Merkle tree** (`scalar` and `omp`). Not yet: CPU witness generation, AVX-512 version.

- C++17 + OpenMP, no CUDA in the library (`include/cpu_baseline.h`). The test links member 1's GPU library to
  compare whole trees.
- Same output as `merkle_tree/`: 2n − 1 nodes, leaves first, root last, standard form, 4 × uint64 little-endian.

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

| Variant | What it does |
| --- | --- |
| `Scalar` | one thread, no OpenMP |
| `Omp` | one parallel region; each tree level is an `omp for` (static schedule); the implicit barrier between levels is the synchronization. Threads: `OMP_NUM_THREADS` or `omp_set_num_threads` |

## Benchmark

```bash
baseline/scripts/run_bench.sh                       # or: run_bench.sh <build_dir> [bench_merkle_cpu options]
```

The script refuses to run if the 1-minute load average is above 1.0 (`ZKLA_MAX_LOAD`): the machines are
shared, and another job on even one core slows every level of the `omp` variant, because each level waits for
its slowest thread. `ZKLA_FORCE=1` overrides it, for development runs only. It sets
`OMP_PLACES=cores OMP_PROC_BIND=close` (one thread per physical core) and writes to `results/baseline/`:

- `<host>_<cpu>_<date>.csv`: the measurements
- `env_<same>.txt`: `tools/record_env.sh` plus the CMake flags, `-march` and OpenMP settings of the build

`bench_merkle_cpu` options:

| Option | Default | Meaning |
| --- | --- | --- |
| `--log-min`, `--log-max` | 10, 16 | N = 2^log-min .. 2^log-max |
| `--reps`, `--warmup` | 20, 3 | timed and untimed runs per row |
| `--variants` | `scalar,omp` | which builders to time |
| `--threads` | `1,2,4,8,16,32,36` | thread counts for `omp` (`scalar` always uses 1) |
| `--out` | stdout | CSV file |

Inputs are the same deterministic accounts as `merkle_tree/bench/bench_merkle.cu`. Before timing, every `omp`
tree is compared with the `scalar` tree; on any difference the benchmark stops without writing numbers. The
timed region is the whole build (leaves, all levels, conversion to standard form); no JSON parsing.

### CSV columns

| Column | Meaning |
| --- | --- |
| `cpu`, `compiler` | CPU model (`/proc/cpuinfo`), compiler version |
| `module` | `merkle` (later also `witness`) |
| `variant`, `threads` | builder and OpenMP thread count |
| `n`, `reps`, `warmup` | number of accounts; timed / untimed runs |
| `ms_median`, `ms_min`, `ms_max` | build time in milliseconds (host `steady_clock`) |

Compare `ms_median` with the GPU CSV's `kernel_ms_median` (build only) or `total_ms_median` (with the
host-to-device copy); which one the paper uses is still to be agreed with members 1 and 2.

## How it works

| File | Contents |
| --- | --- |
| `src/fr64.h` | BN254 Fr with 4 × 64-bit limbs, Montgomery multiplication (CIOS, no-carry variant), add, sub |
| `src/poseidon2_cpu.h` | Poseidon2 permutation and compress; round keys from `merkle_tree/params/poseidon2_bn254_w2.h` |
| `src/merkle_cpu.cpp` | `scalar` and `omp` builders, the public functions |
| `tests/test_merkle_cpu.cpp` | the checks above |
| `bench/bench_merkle_cpu.cpp` | timing, CSV out |
| `scripts/run_bench.sh` | load check, OpenMP placement, environment record |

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

Not done yet: CPU witness generation (byte-identical to `witness.bin`), the AVX-512 (IFMA) version of the
field multiplication, measurements on an idle machine.
