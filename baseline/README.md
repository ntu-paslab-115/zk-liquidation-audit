# baseline: CPU baseline (member 6)

CPU versions of the GPU modules, for the paper's speedup and scaling numbers. The output must be bit-identical to the GPU modules, so the spec is **`interfaces/zk_interface.json`** (the json wins over this README).

Done: **Poseidon2 Merkle tree** (`scalar`, `omp`, `omp_avx512`) and **witness generation** (`scalar`, `omp`).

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
| whole tree for n = 1 .. 2^16, scalar, omp and omp_avx512 (1, 3, all threads) | member 1's GPU `build_merkle_host` (skipped without a GPU) |
| AVX-512 Fr mul / add: the 5,185 Python cases and 200,003 random pairs (with 0, 1, p − 1, p − 2, all-zero and all-one limbs) | Python big integers, the scalar `fr64.h` |
| AVX-512 compress: the spec vectors and 20,005 random pairs | `compress_vectors`, the scalar compress |

The AVX-512 checks need a CPU with AVX-512 IFMA; elsewhere they are skipped and the test checks that
`omp_avx512` returns `CPU_ERR_UNSUPPORTED`. Odd counts (5,185, 20,005) make the last group of 8 partly masked.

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
| `OmpAvx512` | Merkle only: `Omp`, and each thread computes 8 hashes per instruction with AVX-512 IFMA (below). Needs a CPU with AVX-512 F and IFMA (`cpu_has_avx512_ifma()`); otherwise `build_merkle_cpu` returns `CPU_ERR_UNSUPPORTED` (6) |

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
baseline/scripts/run_bench.sh                       # merkle and witness, 3 rounds, one CSV
baseline/scripts/run_bench.sh witness               # or: run_bench.sh [all|merkle|witness] [build_dir] [options]
python3 baseline/scripts/summarize_bench.py results/baseline/<run>.csv --n 65536   # median over the rounds
```

The script refuses to run if the 1-minute load average is above 1.0 (`ZKLA_MAX_LOAD`): the machines are
shared, and another job on even one core slows every level of the `omp` variant, because each level waits for
its slowest thread. `ZKLA_FORCE=1` overrides it, for development runs only. It sets
`OMP_PLACES=cores OMP_PROC_BIND=close` (one thread per physical core), runs the whole sweep `ZKLA_ROUNDS`
times (default 3, about 3 minutes per round on A1) and writes to `results/baseline/`:

- `<host>_<cpu>_<date>.csv`: the measurements, all rounds (column `round`)
- `env_<same>.txt`: `tools/record_env.sh` plus the CMake flags, `-march` and OpenMP settings of the build, and
  the load average at the start and after each round. The load average includes the benchmark's own threads, so
  it is always higher after a round; it does not tell whether someone else was using the machine.

`summarize_bench.py` prints, per (module, variant, threads, n), the median of the per-round medians (the number
for the paper) and their minimum and maximum (error bars).

`bench_merkle_cpu` and `bench_witness_cpu` options (the script passes the same options to both):

| Option | Default | Meaning |
| --- | --- | --- |
| `--log-min`, `--log-max` | 10, 16 | N = 2^log-min .. 2^log-max (max 16 for merkle, 24 for witness) |
| `--warmup`, `--warmup-ms` | 3, 300 | untimed runs before timing: at least this many, and at least this many ms |
| `--reps`, `--min-ms` | 20, 300 | timed runs: at least this many, and at least this many ms in total |
| `--variants` | merkle: `scalar,omp,omp_avx512` (no `omp_avx512` without IFMA); witness: `scalar,omp` | which builders to time |
| `--threads` | `1,2,4,8,16,32,36` | thread counts for `omp` and `omp_avx512` (`scalar` always uses 1) |
| `--out` | stdout | CSV file |
| `--append` | 0 | 1 = append to `--out` without a header line |
| `--round` | 1 | value of the `round` column |

Why minimum times and rounds: the cores change their clock, and the benchmark cannot fix it (no root on the
lab machines). Measured on A1 with `perf` for one thread computing the witness at 2^16: every run needs the same
2.83 million cycles, but runs 1–3 took 964 µs (2.9 GHz), runs 4–23 764 µs (3.7 GHz) and later runs 698 µs
(4.1 GHz); with 20 ms idle between runs the core stayed near 1.5 GHz (1.8–2.1 ms per run). With the earlier
3 untimed + 20 timed runs, a witness configuration of 30 µs lasted about 1 ms, all while the clocks rose, and the
same configuration differed by up to 3.7× between two runs of the benchmark (2^16, 16 threads: 44 to 165 µs).
With several threads the slowest core decides, and the cores other than the main thread's had been idle. Warming
each configuration up for 300 ms first reduced that spread to 1.2–1.5× (8 runs each); the rest is the clock
moving between turbo levels (3.3 to 4.1 GHz seen with one thread) and other users' jobs, hence the rounds. The
Merkle tree at 2^16 was already stable (two runs within 0.4% for `omp_avx512`), since each configuration ran for
70 ms or more.

What the numbers mean: they are for cores running at their working clock, as in the GPU benchmarks, which also
warm up before timing. An audit that computes one witness per epoch starts from idle cores and is slower.

Merkle: the inputs are the same deterministic accounts as `merkle_tree/bench/bench_merkle.cu`. Before timing,
every `omp` / `omp_avx512` tree is compared with the `scalar` tree; on any difference the benchmark stops without writing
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
| `n`, `reps`, `warmup` | number of accounts; timed / untimed runs actually made (they depend on the minimum times) |
| `ms_median`, `ms_min`, `ms_max` | time in milliseconds over the timed runs (host `steady_clock`, each run on its own) |
| `round` | round of `run_bench.sh` (CSVs from before 2026-12-01 13:00 have no such column: one round) |

Merkle: compare `ms_median` with the GPU CSV's `kernel_ms_median` (build only) or `total_ms_median` (with the
host-to-device copy). Witness: compare with member 2's `kernel_us` (kernel only) or `total_us` (with
`h2d_us` + `d2h_us`); member 2's CSV is in **microseconds**. Which one the paper uses is still to be agreed with
members 1 and 2.

## How it works

| File | Contents |
| --- | --- |
| `src/fr64.h` | BN254 Fr with 4 × 64-bit limbs, Montgomery multiplication (CIOS, no-carry variant), add, sub |
| `src/poseidon2_cpu.h` | Poseidon2 permutation and compress; round keys from `merkle_tree/params/poseidon2_bn254_w2.h` |
| `src/merkle_cpu.cpp` | Merkle `scalar` and `omp` builders, the public functions, the CPU check for `omp_avx512` |
| `src/fr_avx512.h` | BN254 Fr, 8 elements per vector: 5 × 52-bit limbs, Montgomery multiplication with IFMA, add, conditional subtraction |
| `src/merkle_avx512.cpp` | `omp_avx512`: Poseidon2 on groups of 8 hashes, the tree build; the only file compiled with `-mavx512f -mavx512ifma` |
| `src/witness_cpu.cpp` | witness body and header, health check |
| `tests/test_merkle_cpu.cpp`, `tests/test_witness_cpu.cpp` | the checks above |
| `tools/cpu_gen_witness.cpp` | accounts.json → witness.bin on the CPU |
| `bench/bench_merkle_cpu.cpp`, `bench/bench_witness_cpu.cpp` | inputs, correctness gate, CSV out |
| `bench/bench_timing.h` | warm-up and timing loop with minimum counts and times |
| `scripts/run_bench.sh` | load check, OpenMP placement, rounds, environment record |
| `scripts/summarize_bench.py` | median over rounds, min and max |
| `scripts/build_gpu_benches.sh` | members 1's and 2's GPU benchmarks with nvcc only (Nano 5's CMake is 3.20) |
| `scripts/nano5_ncu_check.sbatch`, `scripts/nano5_ncu_roofline.sbatch` | Nano 5 jobs: counter access check; Nsight Compute profiles + timing |
| `scripts/ncu_summary.py` | per-kernel table and the roofline figure from the ncu raw CSVs |
| `figures/roofline_h100.tex` | the roofline figure (generated, `pdflatex` it) |
| `scripts/plot_figures.py` | the CPU scaling figure and the Merkle time vs. tree height figure from the benchmark CSVs |
| `figures/cpu_scaling_a1.tex`, `figures/merkle_height_h100.tex` | those two figures (generated, `pdflatex` them) |
| `bench/bench_hash_latency.cu` | GPU: one Poseidon2 hash in one thread (t_h) and one level of n hashes, with member 1's `poseidon2.cuh` |
| `scripts/nano5_hash_latency.sbatch` | Nano 5 job: `bench_hash_latency` on the H100, three rounds |
| `scripts/nano5_regcap.sbatch` | Nano 5 job: member 1's `bench_merkle` with and without the fused kernel's register cap, three rounds |

Health check without negative numbers: with L = collateral · 10^10, M = |size| · |price − entry| · 10^4 and
R = |size| · price · 500, margin_scaled = L + M − R if the position gains (long with price ≥ entry, or short with
price < entry), else L − M − R. So healthy iff L + M ≥ R (gain) or L ≥ M + R (loss). M < 2^142, so these are
unsigned 192-bit compares. Member 2's `margin.cuh` computes the same value in 256-bit two's complement.

Why not reuse `merkle_tree/include/fr.cuh`: it uses 8 × 32-bit limbs because GPUs multiply 32 × 32 → 64 bits
fast. x86-64 multiplies 64 × 64 → 128 bits, so 4 limbs need 16 multiplications per product instead of 64. The
GPU layout on the CPU would make the baseline slower than necessary, which is not a fair comparison.

### The AVX-512 version (`omp_avx512`)

Why 52-bit limbs: AVX-512 IFMA (`vpmadd52luq` / `vpmadd52huq`) multiplies the low 52 bits of each of the 8
64-bit lanes of two vectors and adds the low or high 52 bits of the 104-bit product to a 64-bit accumulator. So a
field element is stored as 5 limbs of 52 bits (260 bits ≥ 254), and one vector holds the same limb of 8
different elements: one instruction does one limb product for 8 hashes. The 12 spare bits of each 64-bit lane
hold the carries, which are propagated once at the end of a multiplication. Montgomery form with R = 2^260. One
multiplication of 8 elements is 105 IFMA instructions (5 × 5 × 2 for a × b, 5 × 5 × 2 + 5 for the reduction).

The 8 lanes are 8 neighbouring nodes of one level (independent hashes). Their children are 16 consecutive tree
nodes: even nodes are the left children, odd nodes the right ones, read with one masked gather per limb. Every
level is stored in standard form like the other variants; converting when reading and writing costs 3 of the
about 190 multiplications of a hash, so no extra buffer is needed.

Steps, each measured on A1 with one thread at n = 2^16 (scalar: 685 ms), by running the old and new builds
alternately (the machine was loaded):

| Step | ms | Reason |
| --- | --- | --- |
| 8 hashes per vector | 117–127 | |
| two independent groups of 8 per call, interleaved | 86 | a hash is one long chain of dependent multiplications (150 of its 186 are in the 50 partial rounds); with two chains the core runs one while the other waits. Four groups: 92 ms (no longer fits in the 32 vector registers) |
| no subtraction of p after x² and x⁴ | (included above) | the products stay < 1.03p, and the last multiplication of x⁵ still subtracts |
| lazy reduction of additions | 74 | an input of x⁵ may be any value < 8p, so most additions skip the carry and the subtraction (bounds in `merkle_avx512.cpp`) |

At 74 ms, `perf stat` counts 2.1 instructions per cycle, and ports 0 and 5, the only two that execute 512-bit
instructions, are busy in 87% and 88% of the cycles. A test loop measures 2 IFMA instructions per cycle on this
CPU; 63% of the instructions on those ports are IFMA. Further gains would need fewer instructions per hash
(for example a separate squaring routine), at most a few percent each.

The spec files are reused, not copied: the round-key header and both test-vector generators are member 1's
(`merkle_tree/params/`, `merkle_tree/tests/gen_*.py`), so a change to `zk_interface.json` reaches both modules.

## Results on A1 (for the paper)

`results/baseline/paslab57_Xeon-w9-3475X_20261202_193056.csv` and the env file of the same name: 2026-12-02,
paslab57 = lab A1, Xeon w9-3475X 36 cores, gcc 13.3 `-O3 -march=native`, `run_bench.sh` with its defaults
(minimum times, 3 rounds), load average 0.77 at the start, no compute process on the GPU (only the desktop's
Xorg and gnome-shell; the 2026-12-01 run had ollama there). Each number is the
median of the three per-round medians (`summarize_bench.py`); the last column is max / min of the three rounds.

| median (ms) | 2^10 | 2^13 | 2^16 | 2^16 max/min |
| --- | --- | --- | --- | --- |
| merkle scalar | 10.50 | 84.55 | 695.1 | 1.02 |
| merkle omp, 1 thread | 10.84 | 84.08 | 702.6 | 1.02 |
| merkle omp, 36 threads | 0.485 | 3.43 | 26.65 | 1.18 |
| merkle omp_avx512, 1 thread | 1.184 | 9.34 | 75.44 | 1.02 |
| merkle omp_avx512, 16 threads | 0.161 | 0.797 | 5.91 | 1.16 |
| merkle omp_avx512, 32 threads | 0.137 | 0.505 | 3.425 | 1.01 |
| merkle omp_avx512, 36 threads | 0.141 | 0.497 | 3.129 | 1.10 |
| witness scalar | 0.00747 | 0.0631 | 0.696 | 1.26 |
| witness omp, 1 thread | 0.00778 | 0.0637 | 0.698 | 1.26 |
| witness omp, 8 threads | 0.00389 | 0.0127 | 0.103 | 1.36 |
| witness omp, 32 threads | 0.00916 | 0.0112 | 0.0303 | 1.08 |
| witness omp, 36 threads | 0.0103 | 0.0119 | 0.0294 | 1.44 |

- Merkle 2^16: on one core `omp_avx512` is 9.2× faster than `scalar` (75.4 vs 695 ms); with 36 threads it is
  8.5× faster than `omp` (3.13 vs 26.65 ms). From 1 to 36 threads `omp_avx512` becomes 24.1× faster (`omp`:
  26.4×). 36 threads is the fastest thread count for both, which settles the question of the development runs
  below (there 36 threads was slower than 32 while another user's process held one core).
- Merkle 2^10: 36 threads are 8.4× faster than one (`omp_avx512`), and 32 threads are slightly faster than 36
  (0.137 ms). At the top levels `omp_avx512` hashes 8 nodes per call, so a level needs 36 × 8 = 288 nodes to give
  every thread a call; at 2^10, 9 of the 11 levels have 256 nodes or fewer (at 2^16, 9 of 17).
- Witness 2^16: 23.7× from 1 to 36 threads. One thread takes 0.698 ms, the time measured with `perf` at 4.1 GHz;
  the old method (3 untimed + 20 timed runs) gave 0.85–0.89 ms because it timed the runs while the clock rose.
  At 2^10 the best is 8 threads (0.0039 ms), and 36 threads (0.0103 ms) are slower than one (0.0078 ms):
  starting and joining the threads costs more than the work.
- Spread between rounds: max / min is 1.02 and 1.10 for the Merkle configurations the paper uses (`omp_avx512`
  with 1 and 36 threads), 1.26 and 1.44 for the witness (`omp` with 1 and 36 threads). The slow round is not the
  same one in every configuration (round 1 for Merkle `omp_avx512` with 36 threads, round 3 for the witness with
  1 and 36 threads), as expected from the clock moving between turbo levels; the median of three rounds is the
  number used. The load average after the rounds (19.2, 5.2, 5.3) includes the benchmark's own threads.

Figure `figures/cpu_scaling_a1.pdf`: speedup over one thread against the thread count (Merkle `omp_avx512` and
`omp` at 2^16, witness `omp` at 2^16, Merkle `omp_avx512` at 2^10; bars: min and max of the rounds). Regenerate:

```bash
python3 baseline/scripts/plot_figures.py --cpu results/baseline/paslab57_Xeon-w9-3475X_20261202_193056.csv
cd baseline/figures && pdflatex cpu_scaling_a1.tex
```

### Development runs (not for the paper)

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

Third development run, Merkle with `omp_avx512` (`results/baseline/paslab57_Xeon-w9-3475X_20261128_224819.csv`,
20 reps, load average 5.1 at the start and 6.2 at the end, `ZKLA_FORCE=1`, **not for the paper**):

| median (ms) | 2^10 | 2^13 | 2^16 |
| --- | --- | --- | --- |
| scalar | 10.21 | 82.06 | 654.24 |
| omp, 36 threads | 0.739 | 5.65 | 43.83 |
| omp_avx512, 1 thread | 1.238 | 9.35 | 75.38 |
| omp_avx512, 16 threads | 0.175 | 0.795 | 5.84 |
| omp_avx512, 32 threads | 0.139 | 0.508 | 3.86 |
| omp_avx512, 36 threads | 0.144 | 0.507 | 3.43 |

At 2^16, `omp_avx512` with 36 threads is 191× faster than `scalar` and 12.8× faster than `omp` with 36 threads.
For comparison, member 1's development run on the RTX 4080 SUPER of the same machine
(`results/merkle/paslab57_RTX-4080-SUPER_cuda12.0_20261126_141641.csv`, CUDA 12.0) has a best kernel time at
2^16 of 3.02 ms (`fused`, tile 512; 3.11 ms with the copy to the GPU), and at 2^10 of 1.28 ms. Both are
development numbers on a loaded machine (CPU) or with the wrong CUDA version (GPU), so no conclusion yet; but
the speedup of the GPU over this baseline will be far smaller than over `scalar` or `omp`, and this must be
measured properly before the paper states any speedup.

Two runs at an idle start on 2026-12-01 (`..._20261201_122735.csv`, `..._20261201_123710.csv`, load average
0.82 and 0.87 at the start, 3 untimed + 20 timed runs, before the minimum times above) found the clock problem:
the Merkle tree agreed between the runs (2^16 `omp_avx512`: 3.119 / 3.106 ms with 36 threads, 74.99 / 74.70 ms
with 1; `scalar` 706 / 711 ms), the witness did not (2^16, 36 threads: 0.041 / 0.028 ms; 26 of 56 rows more than
10% apart). Superseded by the official run ("Results on A1" above).

A third run on 2026-12-01, with the new method (`..._20261201_134517.csv`, 3 rounds), had another user's
process (ollama) on the machine and is slower than the official run: `omp_avx512` at 2^16 81.9 instead of
75.4 ms with 1 thread and 3.42 instead of 3.13 ms with 36, `omp` with 36 threads 42.1 instead of 26.7 ms. Not
for the paper.

Not done yet: an AVX-512 version of the witness (per account it does a few multiplications and writes 160 bytes;
whether the writes or the arithmetic limit it is not measured yet, and at 2^16 the whole witness takes 0.03 to
0.7 ms, against 3.1 to 695 ms for the Merkle tree).

## GPU kernels on the H100: Nsight Compute (Nano 5)

Job 510920 on `hgpn01` (H100 80GB HBM3, driver 550.127.08, CUDA 12.4, ncu 2024.1), 2026-12-01; files in
`results/ncu/nano5_H100_510920/` (the `*.ncu-rep` reports, 300 MB, are not in git; the raw CSVs are). Built with
`scripts/build_gpu_benches.sh`, run with `scripts/nano5_ncu_roofline.sbatch`, summarized with

```bash
python3 baseline/scripts/ncu_summary.py results/ncu/nano5_H100_510920/*.raw.csv --roofline-tex baseline/figures/roofline_h100.tex
```

ncu locks the clocks to base (1.59 GHz) and flushes the caches before each replay pass, so the profile durations
below are longer than the benchmark's. Peaks at that clock: 26.9 T integer instructions/s (132 SMs × 128 per
cycle), DRAM 3.35 TB/s, L2 13.1 TB/s; ridge points 8.0 (DRAM) and 2.0 (L2) instructions per byte. Poseidon2 and
the witness do integer arithmetic only, so the roofline counts integer instructions
(`sm__sass_thread_inst_executed_op_integer_pred_on`), not floating-point operations.

| n = 2^16 (base clock) | time (µs) | integer, % of peak | DRAM, % of peak | instructions per DRAM byte | main limit seen |
| --- | --- | --- | --- | --- | --- |
| Merkle fused, subtrees (`k_subtree<1,1>`, 256 blocks) | 3093 | 21.0 | 0.02 | 6538 | `__syncthreads` stalls; 23% of warps active (50% possible) |
| Merkle fused, top 8 levels (`k_subtree<0,1>`, 1 block) | 1593 | 0.1 | 0.01 | 99 | one SM of 132 works |
| Merkle naive, leaves (`k_leaves`, 65,536 hashes) | 634 | 48.8 | 0.11 | 3620 | the best case: all SMs busy |
| Witness staged (`staged_kernel`) | 9.9 | 9.8 | 7.4 | 10 | L1 57%, L2 62% busy; the output (10.5 MB) stays in L2 |
| Witness naive (`naive_kernel`) | 20.8 | 2.5 | 15.5 | 1 | waiting for memory (long scoreboard) |

Merkle tree: memory is not the limit (DRAM below 0.2% of its peak in every kernel), and neither is the integer
throughput. A level's time does not depend on how many hashes it has: in the naive builder the level with 32,768
hashes takes 338.6 µs and the one with 512 takes 343.4 µs; levels of at most 256 hashes (one block of 256 threads; the top 9 levels) take 232 µs.
One hash is about 127,000 integer instructions (4.16 × 10^9 for 32,768 hashes) executed one after the other by one
thread, so a level costs at least the time of one hash, and the tree at 2^16 has 17 levels in sequence. In the
fused builder, the second kernel (one block, the top 8 levels) is 34% of the time on one SM. At 2^10 only 4 blocks
exist, so 4 of the 132 SMs work (0.5% of the integer peak).

Timing without the profiler, same node and build (boost clocks; a reference, the official GPU numbers are members
1's and 2's): Merkle at 2^16 `fused`, tile 256, SoA (the default) 3.720 ms, the best configuration (tile 512)
3.216 ms, `naive` 3.769 ms; at 2^10 1.915 ms (best 1.787 ms). Witness at 2^16: `staged` kernel 15.0 µs, but the
copies take 44.8 µs (accounts in) and 202.6 µs (witness out): 262.5 µs in total.

Figure `figures/merkle_height_h100.pdf`: Merkle build time (kernel, SoA) against the tree height S = log2 N + 1,
`naive` and `fused` tile 256, from this timing run. With one kernel per level each level adds 0.248 ms up to
S = 16 and the 65,536-leaf level 0.521 ms. The two model lines (S · t_h, and the sum of single-level times) come
from the hash latency run below:

```bash
python3 baseline/scripts/plot_figures.py --merkle results/ncu/nano5_H100_510920/bench_merkle_timing.csv \
  --hash-latency results/hash_latency/nano5_H100_513289/round*.csv
cd baseline/figures && pdflatex merkle_height_h100.tex
```

## Hash latency t_h on the GPU (for member 1's model)

Member 1's model of the Merkle build time is S · t_h (S = log2 N + 1 levels, t_h = time of one hash in one
thread) while N ≤ p. `bench/bench_hash_latency.cu` measures both with member 1's `poseidon2_compress` unchanged:

- `chain`: one thread computes 64 hashes, each taking the previous result as its input, so they cannot overlap;
  t_h = kernel time / 64. `clock64()` counts the SM cycles of the chain, so the cycles per hash (which do not
  depend on the clock) and the SM clock during the run are reported as well.
- `width`: n threads in blocks of 256 (as member 1's `k_level`) compute one hash each from registers,
  n = 1 .. 2^17: the time of one level without the loads of the children.

Timing as the CPU baseline: untimed runs for 300 ms (the GPU clock rises from idle: with only 50 ms the RTX 4080
SUPER ran at 2550 instead of 2744 MHz and t_h was 124 instead of 115 µs, with the same cycles), then at least 20
runs and 300 ms; median. Before timing, the GPU results are compared with the same `poseidon2_compress` run on the
host. Build: CMake target `bench_hash_latency`, or `scripts/build_gpu_benches.sh` (Nano 5). H100:
`sbatch baseline/scripts/nano5_hash_latency.sbatch` (three rounds, `results/hash_latency/nano5_H100_<job>/`).

Development result on A1's RTX 4080 SUPER (CUDA 12.0, so not for the paper;
`results/hash_latency/paslab57_RTX-4080-SUPER_cuda12.0_*`): t_h = 115.3 µs = 316,374 cycles at 2744 MHz (member 1
estimated about 125 µs). One level takes 115 µs for n ≤ 128 (one block of up to 4 warps, one per scheduler of the
SM), 180 µs for n = 256 .. 16,384 (blocks of 8 warps, two per scheduler, on up to 64 of the 80 SMs), and 333 µs
for 32,768 (128 blocks on 80 SMs). So with blocks of 256 threads a level costs about 1.56 t_h, not t_h, and p is
about 80 × 256 = 20,480 hashes on this GPU (132 × 256 = 33,792 on the H100, which agrees with the profile above:
levels up to 32,768 hashes take the same time).

**H100** (Nano 5 job 513289, `hgpn01`, CUDA 12.4, driver 550.127.08, 2026-12-02; `results/hash_latency/
nano5_H100_513289/`, three rounds): t_h = 160.84 / 160.66 / 161.78 µs, median **161 µs** = 320,331 cycles at
1992 MHz (the H100's maximum is 1980 MHz; the cycles per hash are within 1% of the RTX 4080 SUPER's). One level
(medians of the rounds) takes 158 µs for n ≤ 128, 249–251 µs (about 1.55 t_h) for n = 256 .. 32,768 (up to 128
blocks of 256 on the 132 SMs, one round), 515 µs for 65,536 (256 blocks, two rounds) and 983 µs for 131,072.

Against the measured build (`bench_merkle_timing.csv` of job 510920, `naive`, SoA, kernel time):

| S | N | build (ms) | sum of single levels (ms) | difference | S · t_h (ms) |
| --- | --- | --- | --- | --- | --- |
| 11 | 2^10 | 2.007 | 2.010 | +0.16% | 1.769 |
| 12 | 2^11 | 2.255 | 2.259 | +0.17% | 1.930 |
| 13 | 2^12 | 2.503 | 2.508 | +0.20% | 2.091 |
| 14 | 2^13 | 2.752 | 2.758 | +0.23% | 2.252 |
| 15 | 2^14 | 3.001 | 3.008 | +0.25% | 2.413 |
| 16 | 2^15 | 3.248 | 3.259 | +0.32% | 2.573 |
| 17 | 2^16 | 3.769 | 3.774 | +0.14% | 2.734 |

The sum of the single-level times (1, 2, .., 2^(S-1) hashes) predicts the level-by-level build within 0.4%; S · t_h
is 12–27% too low, because with blocks of 256 threads every level of 256 hashes or more takes about 1.55 t_h. At
N = 2^10 the 11 levels are 3 of at least 256 hashes (3 × 0.249 ms) and 8 of at most 128 (8 × 0.158 ms): 2.01 ms.

## Register cap of the fused Merkle kernel (ablation)

Member 1's fused kernel is declared `__launch_bounds__(512, ZKLA_FUSED_MIN_BLOCKS)`; the default 2 caps it at 64
registers per thread, 1 removes the cap. `scripts/build_gpu_benches.sh` builds `bench_merkle` (cap) and
`bench_merkle_nocap` (`-DZKLA_FUSED_MIN_BLOCKS=1`) and writes the registers of both (`ptxas -v`) to
`build/merkle_tree/ptxas_{cap,nocap}.txt`; `scripts/nano5_regcap.sbatch` runs both, fused, tiles 256 and 512,
SoA, N = 2^10 .. 2^16, member 1's timing, three rounds with the two builds alternating.

**H100** (Nano 5 job 513355 on `hgpn18`, CUDA 12.4, 2026-12-02; `results/merkle_regcap/nano5_H100_513355/`):
64 registers with the cap (32–36 bytes spilled), 100–104 without (no spills). Medians of the three rounds,
kernel time (ms); the rounds differ by at most 1%:

| N | tile 256, cap | tile 256, no cap | no cap / cap | tile 512, cap | tile 512, no cap | no cap / cap |
| --- | --- | --- | --- | --- | --- | --- |
| 2^10 | 1.942 | 1.927 | 0.993 | 2.235 | 2.221 | 0.994 |
| 2^13 | 2.446 | 2.442 | 0.998 | 2.706 | 2.687 | 0.993 |
| 2^14 | 2.591 | 2.623 | 1.013 | 2.881 | 2.878 | 0.999 |
| 2^15 | 2.767 | 2.791 | 1.009 | 3.027 | 3.059 | 1.010 |
| 2^16 | 3.809 | 3.898 | 1.023 | 3.237 | 3.300 | 1.019 |

Without the cap the build at 2^16 is 2.3% slower, and up to 2^13 0.2–0.7% faster. This node is slower than
`hgpn01` of job 510920: the default build at 2^16 takes 3.809 ms here and 3.720 ms there, so compare the two
builds within this run only.

**RTX 4080 SUPER** (A1, CUDA 12.0, one run, development; `results/merkle_regcap/
paslab57_RTX-4080-SUPER_cuda12.0_20261202/`): 64 registers with the cap, 98–116 without; tile 256, SoA, 2^16:
3.152 ms with the cap, 3.675 without (17% slower; member 1 measured 3.16 and 3.70 ms). Why the difference between
the GPUs: without the cap a block of 256 threads needs 104–116 × 256 registers, so an SM (64K registers) holds two
blocks, 512 threads. The 80 SMs of the RTX 4080 SUPER then hold 40,960 of the 65,536 leaf threads at once, and the
remaining blocks wait for whole subtrees; the 132 SMs of the H100 hold 67,584, all of them. With the cap an SM holds
four blocks on both GPUs.
