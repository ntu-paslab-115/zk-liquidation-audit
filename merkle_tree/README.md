# merkle_tree: GPU Poseidon2 Merkle tree (member 1)

Builds the Poseidon2 Merkle tree of all accounts on the GPU and returns the root (and every node).
The root must be bit-identical to the one the circuit (member 3) and the Python reference (member 6)
compute, so the spec is **`interfaces/zk_interface.json`**. If this README and that file disagree,
the json wins.

- Hash: Poseidon2 over the BN254 scalar field, width 2, x^5, 6 full + 50 partial rounds.
  `leaf = Compress(pack, 0)`, `node = Compress(left, right)`, leaves ordered by `id`.
- Input: `accounts.json` in the format of `example.json`; missing ids are padded with zero accounts.
- Plain CUDA C++17. No ICICLE, no other dependencies.

## Contents

- [Build and test](#build-and-test)
- [Using it from your code](#using-it-from-your-code) (member 4: pipeline)
- [API reference](#api-reference)
- [Benchmark](#benchmark) (member 6: comparisons and ablation)
- [How it works](#how-it-works)

## Build and test

From the repo root, in a shell where you ran `source env.sh`:

```bash
# Normal build (top level). Currently blocked until witness/ exists (top-level add_subdirectory).
cmake -S . -B build && cmake --build build -j && ctest --test-dir build

# Standalone build of this module only (local GPU architecture only)
cmake -S merkle_tree -B build-merkle && cmake --build build-merkle -j && ctest --test-dir build-merkle
```

`ctest` runs three tests:

| Test | Checks |
| --- | --- |
| `merkle_params_up_to_date` | `params/poseidon2_bn254_w2.h` still matches the round keys in `zk_interface.json` |
| `merkle_test_fr` | BN254 field arithmetic vs Python big integers (CPU and GPU) |
| `merkle_test_merkle` | permutation, compress, pack, accounts.json loading and padding, **every tree level** of `account_vectors` (n = 2, 4), the API, and every builder variant, from both account layouts (AoS and SoA), vs the naive one for n = 1 .. 2^16 |

### Memory and synchronization checks (compute-sanitizer)

The tests check the values; compute-sanitizer checks for bugs that can give correct values by luck: out-of-bounds
accesses, shared-memory races in the fused kernel, and misuse of `__syncthreads()`. Run it after changing a kernel.

Use compute-sanitizer **2024.1 or newer**. Older versions (for example 2022.4.1 from Ubuntu's `nvidia-cuda-toolkit`)
do not work with recent drivers: they fail with `Target application terminated before first instrumented API call`.
Check with `compute-sanitizer --version`. If yours is too old, get the CUDA 12.4 one into the repo (no sudo;
`.cuda-*/` is gitignored):

```bash
A=$([ "$(uname -m)" = aarch64 ] && echo linux-sbsa || echo linux-x86_64)
D=.cuda-sanitizer-12.4 && mkdir -p $D && \
curl -sfL https://developer.download.nvidia.com/compute/cuda/redist/cuda_sanitizer_api/$A/cuda_sanitizer_api-$A-12.4.127-archive.tar.xz \
  | tar xJ -C $D --strip-components=1
$D/compute-sanitizer/compute-sanitizer --version   # 2024.1.1
```

Then, from the repo root:

```bash
S=.cuda-sanitizer-12.4/compute-sanitizer/compute-sanitizer   # or just compute-sanitizer if yours is new enough
$S --tool memcheck  build-merkle/test_merkle   # out-of-bounds / illegal accesses, CUDA API errors
$S --tool racecheck build-merkle/test_merkle   # shared-memory data races
$S --tool synccheck build-merkle/test_merkle   # invalid __syncthreads() use
```

Clean output ends with `ERROR SUMMARY: 0 errors` (memcheck, synccheck) and
`RACECHECK SUMMARY: 0 hazards displayed (0 errors, 0 warnings)` (racecheck). The checks are dynamic, so they
only cover what the tests run; `test_merkle` runs every variant and tile for n = 1 .. 2^16. They only find memory
and synchronization bugs: whether the values are right is what the tests above check.

Last run: 2026-11-26, RTX 4080 SUPER, driver 595.99, compute-sanitizer 2024.1.1: all three clean.

## Using it from your code

CMake: link the `merkle` target (it brings the include path and the CUDA runtime).

```cmake
target_link_libraries(your_target PRIVATE merkle)
```

### In the pipeline: from the witness module's device copy (SoA)

The witness module (member 2) keeps the accounts on the GPU as one array per field (SoA,
`zkla::AccountsDev`). `build_merkle_soa` builds the tree from those same arrays, so the accounts are read
from `accounts.json` and copied to the GPU **once** for both modules:

```cpp
#include "merkle.h"
#include "witness.h"

zkla::AccountsHost h = zkla::load_accounts("accounts.json");  // member 2's loader: padded to n
zkla::DeviceAccounts dacc(h, stream);                          // one device copy, used by both modules
const zkla::AccountsDev& v = dacc.view();

// Allocate once, reuse every epoch. (The (void**) cast is needed in a .cpp file.)
Fr* d_tree;
cudaMalloc((void**)&d_tree, sizeof(Fr) * (2 * (size_t)v.n - 1));

MerkleAccountsSoA soa = {v.id, v.collateral, v.size_abs, v.entry_price, v.is_short};
int rc = build_merkle_soa(&soa, (uint32_t)v.n, d_tree, stream);  // only enqueues: no sync, no malloc
// root: d_tree[2n - 2], in device memory. Copy it back (and synchronize) before using it on the host.
```

Checked with member 2's code (`origin/main`, 2026-11-26): for `accounts_example.json`, `accounts_example_n4.json`
and `example.json` this gives the same roots as `merkle_load_accounts` + `build_merkle`, which equal the spec roots
for n = 2 and n = 4.

Note: `gen_witness` takes the root as **32 big-endian bytes in host memory**, while `build_merkle_soa` leaves it
as an `Fr` (4 × uint64, little-endian) in device memory. Converting means copying it back and reversing the
order (see the hex printing below for the order).

### On its own: from an `Account` array (AoS)

`build_merkle` takes one 32-byte `Account` per account instead, as loaded by `merkle_load_accounts` (used by the
tests and benchmark):

```c
#include "merkle.h"

Account* acc = NULL;
uint32_t n = 0;
char err[256];
if (merkle_load_accounts("accounts.json", &acc, &n, err, sizeof err) != MERKLE_OK) {  // padded: exactly n accounts
  fprintf(stderr, "%s\n", err);
  return 1;
}

// Device buffers: allocate once, reuse every epoch. (The (void**) casts are needed in a .c/.cpp file.)
Account* d_acc;
Fr* d_tree;
cudaSetDevice(0);  // build_merkle uses the current device
cudaMalloc((void**)&d_acc, sizeof(Account) * n);
cudaMalloc((void**)&d_tree, sizeof(Fr) * (2 * (size_t)n - 1));

cudaMemcpyAsync(d_acc, acc, sizeof(Account) * n, cudaMemcpyHostToDevice, stream);
int rc = build_merkle(d_acc, n, d_tree, stream);  // only enqueues: no sync, no malloc
Fr root;
cudaMemcpyAsync(&root, d_tree + (2 * n - 2), sizeof(Fr), cudaMemcpyDeviceToHost, stream);
if (rc != MERKLE_OK || cudaStreamSynchronize(stream) != cudaSuccess) { /* error */ }

// Text form, as in zk_interface.json: 64 hex digits, big-endian
printf("%016llx%016llx%016llx%016llx\n", (unsigned long long)root.limb[3], (unsigned long long)root.limb[2],
       (unsigned long long)root.limb[1], (unsigned long long)root.limb[0]);
free(acc);
```

With `example.json` this prints
`2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688`, and with
`interfaces/test_vectors/accounts_example.json` it prints the spec root of `account_vectors[0]`.

Just want the root from host memory (tests, comparisons)? `build_merkle_host` does the allocation, copies and
synchronization for you:

```c
Fr root;
int rc = build_merkle_host(acc, n, &root, NULL);  // last argument: optional buffer for all 2n-1 nodes
```

## API reference

Everything is declared in [`include/merkle.h`](include/merkle.h) (C and C++; needs the CUDA runtime headers,
not nvcc).

### Types

| Type | Meaning |
| --- | --- |
| `Fr` | One field element in the hand-off format: `uint64_t limb[4]`, little-endian (`limb[0]` = lowest 64 bits), **standard form** (not Montgomery). |
| `MerkleAccountsSoA` | Accounts as one device array per field (member 2's layout, same fields, types and order as `zkla::AccountsDev`): `const uint64_t* id, *collateral, *size_abs, *entry_price; const uint8_t* is_short`. Element `i` of every array is account `i`. |
| `Account` | One account, 32 bytes: `collateral`, `size_abs` (= \|size\|), `entry_price` (all `uint64_t`), `id`, `is_short` (= size < 0) (`uint32_t`). `size` is split because \|size\| may be up to 2^64 − 1, which `int64_t` cannot hold. |

### Functions

| Function | Use |
| --- | --- |
| `int build_merkle_soa(const MerkleAccountsSoA* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream)` | Pipeline entry point. Accounts in SoA device arrays (the witness module's copy). Device memory in and out, allocated by the caller. Only enqueues work on `stream`. The struct itself may be a host local variable. |
| `int build_merkle(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream)` | Same, from an `Account` array in device memory. |
| `int build_merkle_host(const Account* h_accounts, uint32_t n, Fr* h_root, Fr* h_tree)` | Host memory in and out, synchronous. Checks the input first. `h_tree` may be `NULL`. |
| `int merkle_load_accounts(const char* path, Account** accounts, uint32_t* n, char* err, size_t err_len)` | Reads `accounts.json` and returns exactly `n` accounts (`malloc`'d, free with `free()`). |
| `int merkle_parse_accounts(const char* json, size_t len, Account** accounts, uint32_t* n, char* err, size_t err_len)` | Same, from a JSON string in memory. |

### Rules and limits

- **n**: a power of two, 1 ≤ n ≤ `MERKLE_MAX_N` = 2^16 (because id < 2^16).
- **Input to `build_merkle` / `build_merkle_soa`**: exactly `n` accounts, already padded, account `i` has
  `id == i`, every `id < 2^16` and every `is_short` 0 or 1 (otherwise the pack, and so the root, is wrong). The
  contents are not checked on the device, to avoid an extra pass over device memory. Both loaders
  (`zkla::load_accounts`, `merkle_load_accounts`) guarantee this; `build_merkle_host` checks it on the host.
- **Padding**: `accounts` in the json may be shorter than `n`, unordered or with gaps. Missing ids become zero
  accounts with `id = index`. Duplicate ids or ids ≥ n are errors.
- **Tree layout of `d_tree` / `h_tree`**: 2n − 1 nodes, level by level: the n leaves first, then n/2 level-1 nodes,
  …, the root last at index `2n − 2`.
- **Asynchronous**: `build_merkle` / `build_merkle_soa` return argument and launch errors right away. Errors during execution show up
  at your next synchronization of the stream.
- **Device**: uses the current CUDA device (`cudaSetDevice`). No global state, so several devices or streams can
  build trees at the same time.

### Error codes

| Code | Value | Meaning |
| --- | --- | --- |
| `MERKLE_OK` | 0 | success |
| `MERKLE_ERR_IO` | 1 | file could not be read |
| `MERKLE_ERR_PARSE` | 2 | not valid JSON |
| `MERKLE_ERR_INVALID` | 3 | bad arguments, or JSON that violates the `accounts.json` format or limits |
| `MERKLE_ERR_ALLOC` | 4 | out of host memory |
| `MERKLE_ERR_CUDA` | 5 | a CUDA call failed (launch, device allocation, copy, …) |

## Benchmark

```bash
source env.sh
cmake -S merkle_tree -B build-merkle && cmake --build build-merkle -j
merkle_tree/scripts/run_bench.sh                 # or: run_bench.sh <build_dir> [bench_merkle options]
```

`run_bench.sh` refuses to run if someone else is using the GPU (shared lab machines), and warns if nvcc is not 12.4
(**the paper's numbers must be built with CUDA 12.4**). It writes to `results/merkle/`:

- `<host>_<gpu>_cuda<ver>_<date>.csv`: the measurements
- `env_<same>.txt`: the environment (`tools/record_env.sh`) plus the CMake settings of the build

Default run: N = 2^10 .. 2^16, all variants, fused tiles 32 .. 512, 5 warmups + 50 timed runs.
`bench_merkle` options:

| Option | Default | Meaning |
| --- | --- | --- |
| `--log-min`, `--log-max` | 10, 16 | N = 2^log-min .. 2^log-max |
| `--reps`, `--warmup` | 50, 5 | timed and untimed runs per (variant, N) |
| `--variants` | `naive,naive_graph,fused,fused_strided` | which builders to time |
| `--tiles` | `256` | tile sizes for the fused variants (powers of two, 2 .. 512) |
| `--layout` | `aos,soa` | account layout the tree is built from: `aos` (`build_merkle`) or `soa` (`build_merkle_soa`, the pipeline's) |
| `--out` | stdout | CSV file |

Before timing, each variant's whole tree is compared with the naive one; on any difference the benchmark stops
without writing numbers.

### CSV columns

| Column | Meaning |
| --- | --- |
| `gpu`, `cc`, `cuda_runtime`, `nvcc` | GPU name, compute capability, runtime version, compiler version |
| `variant`, `tile`, `compact` | builder (see [How it works](#how-it-works)); `tile` and `compact` only for fused |
| `layout` | `aos` or `soa` input. CSVs from before 2026-11-26 15:00 have no such column: they are `aos`. |
| `n`, `launches` | number of accounts; kernel launches per build (`naive_graph`: 1 graph launch) |
| `reps`, `warmup` | timed / untimed runs |
| `setup_ms` | one-time cost (CUDA Graph instantiation), not included in the times below |
| `h2d_ms_median` | copy of the accounts from pinned host memory to the GPU (`cudaEvent`): 32 bytes per account AoS, 33 SoA |
| `kernel_ms_median` | tree build only (`cudaEvent`) |
| `total_ms_median` | copy + build (`cudaEvent`) |
| `wall_ms_median` | copy + build + synchronization, host clock (includes the CPU cost of issuing launches) |
| `kernel_ms_min`, `kernel_ms_max` | spread of the build time |

### Ablation switches

| What | How to switch |
| --- | --- |
| Shared-memory fusion | `--variants naive` vs `fused` |
| Launch overhead only (CUDA Graph) | `--variants naive` vs `naive_graph` |
| Compact threads (no warp divergence) | `--variants fused` vs `fused_strided` |
| Subtree size | `--tiles 32,64,128,256,512` |
| Register cap (64 per thread) | rebuild with `-DMERKLE_FUSED_MIN_BLOCKS=1` (off) or `2` (on, default) |

In code, `build_merkle_with(..., MerkleOptions{variant, tile, compact})` in
[`src/merkle_internal.h`](src/merkle_internal.h) selects the variant. This is internal, for the benchmark and
tests. `build_merkle` always uses the default (fused, tile 256, compact).

### Plot

```bash
python3 merkle_tree/scripts/plot_speedup.py results/merkle/<run>.csv [more runs...] --out merkle.pdf [--layout soa]
```

The left panel is time vs N per variant; the right panel is speedup over the naive GPU version. Several CSVs (GPUs)
share the axes. Needs matplotlib, which is not in `requirements.txt` yet. The speedup over the CPU baseline will
be added once member 6's CSV format is fixed.

## How it works

| File | Contents |
| --- | --- |
| `include/fr.cuh` | BN254 field: 8 × 32-bit limbs, CIOS Montgomery multiplication (`__host__ __device__`) |
| `include/poseidon2.cuh` | Poseidon2 permutation and compress; round keys in `__constant__` memory |
| `include/pack.cuh` | account → pack (the leaf preimage), from an `Account` or from the SoA arrays |
| `params/poseidon2_bn254_w2.h` | round keys, generated by `scripts/gen_params.py` from the json. Do not edit. |
| `src/io.cpp` | small JSON parser, `accounts.json` → padded `Account` array (integers never go through floating point) |
| `src/merkle_naive.cu` | **naive**: 1 leaf kernel + 1 kernel per level (log2 n + 1 launches); also the CUDA Graph version |
| `src/merkle_fused.cu` | **fused**: each block hashes `tile` leaves and builds their subtree in shared memory with `__syncthreads()` between levels; the subtree roots go through the same kernel again. 2 launches for n = 2^16. |
| `src/merkle_api.cu` | `build_merkle`, `build_merkle_soa`, `build_merkle_with`, `build_merkle_host` |

The reasons behind each design choice are in the comments at the top of each file.

**What limits the speed.** These are development measurements (RTX 4080 SUPER, nvcc 12.0), not the paper's numbers.
One Poseidon2 hash takes about **125 µs in one thread**, and each tree level costs about one hash time because
levels must run in order. So the build time is about (tree height) × (hash latency), plus the leaf level's
throughput at large N. Kernel launches (a few µs each) matter little:

| kernel, median (ms) | 2^10 | 2^12 | 2^14 | 2^16 |
| --- | --- | --- | --- | --- |
| naive | 1.594 | 1.847 | 2.213 | 3.205 |
| naive + CUDA Graph | 1.588 | 1.839 | 2.203 | 3.184 |
| fused, tile 256 | 1.344 | 1.576 | 1.822 | 3.173 |
| fused, strided | 1.782 | 2.014 | 2.258 | 6.734 |

Source: `results/merkle/paslab57_RTX-4080-SUPER_cuda12.0_20261126_141641.csv`.

Not done yet: the Nano 5 job script (`scripts/run_nano5.sh`), the official CUDA 12.4 measurements on the H100 and
the other lab GPUs, and the speedup over the CPU baseline.
