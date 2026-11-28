# Member 4: CUDA Streams and Multi-GPU Epoch Pipeline

This module connects the team's GPU Merkle tree, witness generator, and Groth16 prover into a bounded epoch pipeline. It consumes the existing account snapshots and produces witnesses plus freshly generated, verified proofs.

All committed member-4 changes are contained in `pipeline/` on `feature/pipeline`. The module uses the existing `merkle_tree/`, `witness/`, `prover/zkc`, and `interfaces/` directories in the same repository. It can be built independently of the top-level CMake project, but requires those dependencies.

## Directory layout

| Path | Purpose |
| --- | --- |
| [run.py](run.py), [cuda_devices.py](cuda_devices.py) | Epoch scheduling, resident workers, bounded queues, GPU assignment |
| [src/prepare.cu](src/prepare.cu) | Reusable buffers, CUDA streams, Merkle/witness synchronization |
| [prover/](prover/) | Independent Go module `zkpipeline`, CPU/GPU prover adapter, ICICLE environment |
| [prover/circuit/](prover/circuit/) | Circuit definition and consistency test against member 3 |
| [scripts/](scripts/) | Builds, benchmarks, profiling, plots, Slurm jobs, dependency patches |
| [tests/](tests/) | Preparation, runtime, device mapping, validation, and statistics tests |
| [results/](results/) | Measurement data, protocols, verification manifests, and accounting |
| [paper/member4.tex](paper/member4.tex) | Member-4 material for the team's paper |

The previous paths `prover/pipeline/`, `prover/circuit/`, and `results/pipeline/` were relocated here on 2026-11-29. Historical protocols, hashes, CSVs, logs, and source snapshots retain their original contents and paths. Directory reorganization was validated functionally; it did not produce new performance measurements.

## Pipeline design

```mermaid
flowchart LR
    A[Account snapshot] --> H[GPU 0: pinned SoA upload]
    H --> M[Merkle stream]
    H --> W[Witness stream]
    M --> J[Event join and root patch]
    W --> J
    J --> D[Pinned download and witness file]
    D --> Q[Bounded epoch queue]
    Q --> P0[GPU 0: prover pool and verification]
    Q --> P1[GPU 1: prover pool and verification]
```

The preparation worker allocates device buffers, pinned host buffers, streams, and events once. Merkle construction and witness serialization wait for the same upload event. A transfer stream joins their completion events, patches the big-endian root, and downloads the completed witness. The preparation hot path does not allocate device buffers or perform device-wide synchronization.

Each epoch owns separate artifact paths until its proof is verified. `--queue-depth` limits unfinished proofs; retained artifacts still consume disk space proportional to the number of completed epochs. Each prover process owns a CUDA context and loaded key, and processes its requests sequentially. Multiple processes interleave CPU solving and GPU work across epochs. This does not imply simultaneous kernel execution across separate CUDA contexts.

`Runtime.batch(..., prover_indices=...)` selects subsets of an existing worker pool. Inactive workers retain keys without generating proofs. The implementation never caches proofs. GPU preprocessing produces the circuit inputs; gnark still computes intermediate wires with its CPU solver. Consequently, `prove_ms` includes CPU work and is not GPU kernel time alone.

The file-based handoff preserves the existing host witness validator, including CPU recomputation of the Merkle root. `trace.json` contains host-stage timings; kernel overlap requires a CUDA profiler trace. This implementation does not use GPU P2P or NVLink transfers.

### Synchronization and host waiting

[scripts/patch_icicle_lifetimes.py](scripts/patch_icicle_lifetimes.py) validates pinned source hashes and patches local copies or Go overlays. It never edits the Go module cache or the team's original prover source. The patches:

- Release NTT streams and MSM events/streams after their final use.
- Replace the competing half-free-memory device warmup with a bounded 64 MiB allocation, release, and synchronization.
- Join both G2 and KRS/G1 work before returning a proof or freeing shared buffers, and finish cleanup before the next request.
- Add explicit MSM stream dependencies and join the large-bucket branch before freeing its input arrays.
- Allocate persistent NTT twiddle tables synchronously during initialization and publish initialized key/domain state before use.

`--gpu-safety async` enables asynchronous proving launches after these fixes. `--cuda-wait sleep` sets and checks `CU_CTX_SCHED_BLOCKING_SYNC` before primary-context creation, releasing host CPU time during GPU waits. These options control different behaviors. The generic runner retains `blocking/auto` defaults for compatibility; the latest measurements explicitly use `async/sleep` with the patched backend.

## Build and run

Run the following from the repository root. Follow the repository's toolchain setup: Python 3.12, Go 1.24.4, and CUDA 12.4. The Go dependencies pin gnark v0.14.0 and ICICLE v3.2.2.

```bash
source env.sh
cmake -S pipeline -B build/pipeline -DCMAKE_CUDA_ARCHITECTURES=89
cmake --build build/pipeline --target prepare_worker -j 4
bash pipeline/scripts/build_prover.sh cpu
bash pipeline/scripts/build_prover.sh gpu
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
```

Use architecture `90` for H100. When building the ICICLE backend for H100, set `ZKLA_ICICLE_ARCH=90`. Generated binaries and patched dependencies live in the ignored `build/` and `out/` directories. The GPU build uses a local C++ source copy and a Go build overlay without requiring sudo.

Generate inputs and one key set for the chosen circuit size, then run a small GPU example:

```bash
python pipeline/scripts/gen_epochs.py --n 1024 --out out/my-epochs
GOMAXPROCS=8 out/pipeline_prover setup 1024 out/my-keys
python pipeline/run.py out/my-epochs/*.json --keys out/my-keys \
  --backend gpu --prover out/pipeline_prover_gpu --gpus 0 \
  --mode pipeline --provers-per-gpu 4 --prover-threads 4 \
  --queue-depth 8 --epochs 12 --warmup 4 \
  --gpu-safety async --cuda-wait sleep --out out/my-run
out/pipeline_prover verify out/my-keys out/my-run/epoch-000000.json
```

This is a small execution example, not the tuned benchmark configuration below. Setup, input generation, and run outputs require new directories. Within a comparison, all workers use the same inputs and keys. Initialization and real-proof warmup precede batch timing.

| Option | Meaning |
| --- | --- |
| `--mode serial` | Finish one epoch's proof and verification before admitting the next |
| `--mode pipeline` | Overlap preparation and proving across epochs |
| `--prep-mode serial\|overlap` | Select preparation scheduling independently for ablation |
| `--startup serial\|parallel` | Control initialization and warmup, separately from timed scheduling |
| `--placement shared` | Permit proving on every selected GPU, including the preparation GPU |
| `--placement dedicated` | Reserve the first GPU for preparation when multiple GPUs are available |
| `--provers-per-gpu` | Number of independent proving processes on each GPU |
| `--prover-threads` | Per-process Go/solver budget; not an overall CPU allocation limit |
| `--backend cpu` | CPU Groth16 proving with GPU preparation |
| `--backend gpu` | ICICLE Groth16 proving with GPU preparation |
| `--backend none` | Preparation only; no proofs |

GPU ordinals are interpreted within the allocation's visible devices and resolved to UUIDs. A CPU-only binary rejects GPU requests. Worker failure, timeout, unhealthy input, or verification failure aborts the batch and prevents a successful summary.

### Output and integration interface

Each run produces `epoch-*.bin` witnesses, `epoch-*.json` proofs, `summary.json`, `epochs.csv`, `trace.json`, and worker startup records. Proof JSON uses format `gnark-v0.14-bn254-groth16-write-to-v1`, containing `proof_hex` and `public_witness_hex`. It is a gnark serialization artifact, not Solidity calldata. `verified: true` means off-chain Groth16 verification succeeded.

The public input order remains root, price, blockNumber. Account and witness formats in `interfaces/` are unchanged. Proof bytes are randomized and need not match between runs; witness bytes must match, and every proof must verify.

## Benchmark definitions and reproduction

The sequential baseline uses one GPU and one 16-thread prover, completing preparation, proving, and verification before the next epoch. The proposed method combines stream overlap, epoch scheduling, and resident prover pools. Parallel startup is a common initialization setting.

The latest configurations use two Go/solver threads per prover:

| Configuration | Active provers | Actual CPU allocation |
| --- | ---: | ---: |
| One-GPU proposed | 8 | 16 |
| Two-GPU proposed, fixed CPU budget | 12 per GPU | 16 |
| Two-GPU proposed, expanded CPU budget | 8 per GPU | 32 on RTX 4090; 24 on Nano 5 |
| Additional H100 one-GPU control | 8 | 12 |

The comparison retains a common pool of 12 workers per GPU and selects subsets. Linux affinity caps all OS threads, including scheduler, preparation, prover, and CUDA host threads. Per-process Go budgets may sum to more than the actual CPU allocation. Fixed-CPU GPU scaling and CPU-plus-GPU system scaling are reported separately.

To reproduce the final RTX 4090 comparison on idle GPUs 0 and 2 with at least 32 available CPUs:

```bash
CUDA_VISIBLE_DEVICES=0,2 python pipeline/scripts/three_way.py out/my-epochs/*.json \
  --keys out/my-keys --out out/my-long-scaling --trials 8 --epochs 256 --seed 20261130 \
  --single-provers 8 --dual-provers-per-gpu 12 --gpu-safety async --queue-depth 48 \
  --timeout 120 --cuda-wait sleep --cpu-policy shared --worker-threads 2 \
  --shared-pool --system-scaling --system-provers-per-gpu 8 --scaling-only
python pipeline/scripts/verify_three_way.py out/my-long-scaling --keys out/my-keys
python pipeline/scripts/plot_three_way.py out/my-long-scaling --title 'RTX 4090'
```

Omit `--scaling-only` to include the sequential baseline in a new experiment. The script writes its protocol before loading keys, uses fixed randomized blocks, verifies every proof, and checks witness equality and CPU affinity. It reports paired geometric-mean speedups, exact two-sided permutation tests, 50,000-resample percentile bootstrap intervals, and Holm correction across the declared comparisons. The experimental unit is the complete batch pair, not an individual epoch.

`elapsed_ms` includes I/O, validation, solver work, GPU proving, verification, writes, and pipeline fill/drain. Startup and warmup are recorded separately. `mean_latency_ms` includes admitted-epoch queueing. Overlapping stage times cannot be added to infer the batch critical path.

The default `three_way.py` configuration and `nano5_three_way.sbatch` retain the earlier four-worker, blocking-launch experiment. `benchmark.py` supports serial/pipeline ablation with fixed placement; `paired_benchmark.py` retains the earlier dedicated/shared comparison. These experiments have distinct protocols and should not be pooled.

## Measured results

Measurements below were collected on 2026-11-28 at N=1024. Throughput is the median verified epochs/s, excluding startup. Speedups are paired geometric means, so they can differ from ratios of medians.

| Platform | CPUs: single to dual | Single-GPU proposed | Dual-GPU proposed | Speedup [95% CI] |
| --- | --- | ---: | ---: | --- |
| RTX 4090, GPUs 0 and 2 | 16 to 16 | 13.348 | 23.824 | 1.7996x [1.760, 1.843] |
| RTX 4090, GPUs 0 and 2 | 16 to 32 | 13.348 | 25.466 | 1.9141x [1.887, 1.943] |
| Nano 5 H100 | 16 to 16 | 9.595 | 16.389 | 1.7089x [1.628, 1.787] |
| Nano 5 H100 | 16 to 24 | 9.595 | 16.566 | 1.7375x [1.673, 1.803] |
| H100, additional per-GPU CPU control | 12 to 24 | 8.881 | 16.566 | 1.8591x [1.841, 1.876] |

The final H100 row has a slower, 12-CPU single-GPU denominator. It does not establish 1.86x scaling from the faster 16-CPU single-GPU configuration. Expanded CPU budgets measure system scaling. The strict predeclared near-double threshold was a point estimate of at least 1.8 and a CI lower bound above one: the RTX fixed-CPU value of 1.7996418 narrowly misses that numerical threshold, despite rounding to 1.800.

Each platform used four fixed snapshots, queue depth 48, 24 warmup proofs, and eight randomized blocks. RTX batches contained 256 epochs; H100 batches contained 48. Platform rates therefore do not isolate GPU-generation effects. RTX's three comparisons have Holm-adjusted p=0.0234375. H100's three single-to-dual comparisons have adjusted p=0.03125; increasing the dual-GPU CPU budget from 16 to 24 was not significant (1.0167x, CI [0.975, 1.064], p=0.5391). Confidence intervals are individual, not simultaneous.

![RTX 4090 throughput](results/scaling-20261128/y46-256-gpu02/three-way.png)

![H100 resource controls](results/scaling-20261128/nano5-507011/three-way.png)

### Sequential baseline and earlier experiments

An earlier eight-block RTX experiment used GPUs 0 and 1 and 64 epochs per batch:

| Configuration | Median epochs/s | Paired speedup versus that experiment's baseline |
| --- | ---: | --- |
| One-GPU sequential baseline, 16 CPUs | 3.769 | 1x |
| One-GPU proposed, 16 CPUs | 12.509 | 3.316x [3.246, 3.387] |
| Two-GPU proposed, 16 CPUs | 18.597 | 4.756x [4.368, 5.050] |
| Two-GPU proposed, 32 CPUs | 21.324 | Not a declared baseline comparison |

Its dual/single speedups were 1.434x and 1.704x. All blocks, including a slow fixed-CPU dual-GPU block, are retained. GPU 1 had a current PCIe width of x8; GPUs 0 and 2 had x16. Later work changed both GPU pair and batch size, so the entire improvement cannot be attributed to either factor alone.

The earlier blocking, four-worker experiment is preserved in [results/three-way-20261128/](results/three-way-20261128/): median baseline/single/dual rates were 3.241/6.849/8.612 on RTX 4090 and 2.909/4.802/7.435 on H100. Its paired single/baseline gains were 2.098x and 1.662x. Do not combine these older baselines with the new configuration to claim a new paired speedup.

### Evidence and limitations

| Data directory | Experiment | Independently CPU-verified timed proofs |
| --- | --- | ---: |
| [y46-64-gpu01](results/scaling-20261128/y46-64-gpu01/) | Four configurations, 64 epochs, 8 blocks | 2,048 |
| [y46-256-gpu02](results/scaling-20261128/y46-256-gpu02/) | Final RTX comparison, 256 epochs, 8 blocks | 6,144 |
| [nano5-507011](results/scaling-20261128/nano5-507011/) | Four H100 resource controls, 48 epochs, 8 blocks | 1,536 |

All 9,728 timed proofs passed independent CPU verification; witness equality, key hashes, statistics, and recorded affinity were checked. [Exploration records](results/scaling-20261128/exploration/) retain failed configurations and 4,664 independently verified exploratory artifacts, without pooling them into formal inference. A 16-prover single-GPU setting exhausted VRAM; a shared-key concurrent prototype was slower and was removed.

The final RTX single/fixed-CPU dual/expanded-CPU dual throughput CVs were 2.04%/1.70%/0.95%. All passed the descriptive second-half/first-half throughput check within 5%. H100 also passed that half-session check, but fixed-CPU dual-GPU throughput had a 6.24% CV. Cross-day repeatability is not established.

The complete comparison pool took 47.92 s to initialize and warm up on RTX and 117.76 s on H100. These are pool-wide costs, not standalone cold-start measurements for each configuration. More resident keys consume more RAM/VRAM, and queueing increases individual latency. The method targets sustained throughput.

[Compute Sanitizer evidence](results/scaling-20261128/sanitizer/) reports zero memcheck errors with stream-ordered race tracking for one warmup and eight timed N=1024 proofs on the local GPU. It used the same patched sources in a validation installation; this is not exhaustive coverage of all circuits or remote library binaries. [CPU profiling](results/scaling-20261128/cpu-profile.txt) attributed about 63.6% of CPU samples to `solveR1C` in a local single-prover diagnostic, not 63.6% of end-to-end wall time on every platform.

Protocols record hardware, configuration, binary/library hashes, and source hashes. Original proof/witness files and compressed backups remain under ignored `out/` paths. `offline-validation.json` records proof hashes; `raw-artifact-sha256.json` describes raw files. Exported affinity, health, and trace JSON may have whitespace compacted without changing JSON data; compare raw byte hashes against the raw backups. Historical paths and source snapshots remain unchanged by documentation consolidation or commit-message rewriting.

## Nano 5 execution and accounting

Use account `ACD115218`, partition `dev`, at most two GPUs, and a maximum six-minute job. Do not use `salloc`, run GPU tests on login nodes, or submit automatic retries. CPU-prover integration tests also use GPU preparation. Build on the login node and execute through Slurm. Nano 5 allows at most 12 CPUs per allocated GPU.

[scripts/nano5_scaling.sbatch](scripts/nano5_scaling.sbatch) reproduces the four H100 controls, with a maximum charge of 10 SU. Completed job 507011 allocated two GPUs and 24 CPUs for 265 seconds, costing **7.3611 SU**. A 32-CPU request was rejected before allocation and was not charged. See [accounting](results/scaling-20261128/accounting.txt) and [usage](results/scaling-20261128/usage.json).

At the last recorded check, `wallet` was unavailable. The estimated remaining balance after that job was 199.3722 SU; this is historical bookkeeping, not a current official balance. Check the available quota before submitting another job.

[scripts/nano5_scaling_long.sbatch](scripts/nano5_scaling_long.sbatch) prepares six fixed 128-epoch pairs, comparing one GPU/16 CPUs with two GPUs/24 CPUs. It has not been submitted: its maximum 6.6667 SU charge would exceed the session's previously agreed 10-SU cap, and the proposed increase to 15 SU remains unapproved.

Remote results were checksum-verified against local backups before cleanup. The Y-area deployment was removed. Cleanup and accounting records remain under [results/scaling-20261128/](results/scaling-20261128/).

## Tests and team handoff

```bash
source env.sh
ctest --test-dir build/pipeline -R '^pipeline\.' --output-on-failure
go -C pipeline/prover test ./...
go -C prover test ./...
python pipeline/tests/test_e2e.py
# Requires an existing out/keys-4 key set:
python pipeline/tests/test_runtime.py
python pipeline/tests/test_devices.py
python pipeline/tests/test_startup.py
# Requires the optional analysis dependencies:
python pipeline/tests/test_statistics.py
```

The 2026-11-29 isolation checks covered standalone CUDA builds, CPU/GPU adapter builds, 36 CPU proofs, eight GPU proofs independently verified on CPU, circuit consistency, input rejection, and byte-for-byte preservation of 2,210 moved non-Markdown result files. See [validation.json](results/isolation-20261129/validation.json). No paid remote tests were used for the move.

Member 3 owns the circuit. Because its original definition is in `package main`, this adapter keeps an identical definition and uses `TestMember3CircuitUnchanged` to detect drift. It imports the original `prover/zkc` through a local Go module replacement. Shared build files, interfaces, and member-3 source files remain unchanged relative to the branch's main base.

**Member 5** owns Anvil snapshots, PerpMarket/AuditRegistry, conversion of proof artifacts to Solidity calldata, `submitAudit()`, on-chain verification, gas measurements, and crash scenarios. This module provides the GPU stage and off-chain artifacts; it does not implement those blockchain tasks.

**Member 6** owns the OpenMP/AVX-512 CPU baseline, CPU core scaling, project-wide strong/weak scaling, roofline analysis, full ablation, and integration of the Experiments section and LaTeX layout. Pipeline-specific throughput, profiling, statistics, and figures are inputs to that work. The single-GPU sequential baseline here is a scheduling control, distinct from member 6's CPU baseline.

Four-GPU evaluation is outside the current scope. Project specification PDFs, generated PDFs, keys, and large proof/witness artifacts are not committed. Use conventional commit subjects such as `feat(pipeline): ...`, `fix(pipeline): ...`, `docs(pipeline): ...`, or `chore(pipeline): ...` for subsequent changes.
