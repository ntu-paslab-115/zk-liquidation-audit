# CUDA Streams and Multi-GPU Epoch Pipeline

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

## Benchmark definitions

The main report compares exactly three configurations, all with a fixed allocation of **16 CPUs**:

| Configuration | GPUs | Execution |
| --- | ---: | --- |
| Single-GPU baseline | 1 | One prover; finish preparation, proving, and verification before the next epoch |
| Single-GPU proposed | 1 | CUDA stream overlap, cross-epoch pipelining, and a resident prover pool |
| Dual-GPU proposed | 2 | The same pipeline with proving scheduled across both GPUs |

Parallel startup is common to all three configurations and is excluded from timing. Within each experiment, the configurations share inputs, keys, circuit, cryptographic algorithms, and backend safety fixes. The baseline is a sequential scheduling control built with those fixes; it is not an unmodified `main` executable.

The three comparisons answer separate questions: single proposed versus baseline measures the pipeline gain; dual proposed versus single proposed measures scaling with the tuned two-GPU pool; dual proposed versus baseline measures the complete method's gain. Worker counts are tuned along with GPU count, so the scaling comparison includes scheduling changes.

## Measured results

The tables show the most recent experiment on each platform containing **all three configurations** at the fixed allocation. Measurements were collected on 2026-11-28 with N=1024 and eight randomized blocks. Throughput is median verified epochs/s, including I/O, validation, solving, proving, verification, output writes, and pipeline fill/drain. Initialization and warmup are excluded.

| Platform and experiment | Single-GPU baseline | Single-GPU proposed | Dual-GPU proposed |
| --- | ---: | ---: | ---: |
| RTX 4090, GPUs 0 and 1, 64 epochs/batch | 3.769 | 12.509 | 18.597 |
| Nano 5 H100, 12 epochs/batch | 2.909 | 4.802 | 7.435 |

Speedups below are paired geometric means with individual 95% bootstrap confidence intervals, rather than ratios of the displayed medians.

| Platform | Single proposed / baseline | Dual proposed / single proposed | Dual proposed / baseline |
| --- | --- | --- | --- |
| RTX 4090 | 3.316x [3.246, 3.387] | 1.434x [1.328, 1.522] | 4.756x [4.368, 5.050] |
| Nano 5 H100 | 1.662x [1.625, 1.705] | 1.495x [1.370, 1.585] | 2.485x [2.263, 2.657] |

These are matched comparisons within each platform, not a direct RTX-versus-H100 ranking. The RTX experiment uses the newer `async/sleep` backend configuration; the complete H100 experiment uses the earlier blocking configuration. Their batch sizes and worker settings also differ:

| Recorded setting | RTX 4090 | Nano 5 H100 |
| --- | --- | --- |
| Single proposed: prover processes | 8 | 4 |
| Dual proposed: prover processes per GPU | 12 | 2 |
| Queue depth | 48 | 8 |
| Warmup proofs per configuration | 24 | 4 |
| Backend launch / host wait | `async / sleep` | `blocking / auto` |

Later proposed-only experiments do not contain a matching baseline, so they are excluded from this three-way report. Their raw records remain in [results/](results/). No baseline from a different experiment is substituted.

### Evidence and limitations

| Experiment records | Timed proofs in the three reported configurations |
| --- | ---: |
| [RTX 4090](results/scaling-20261128/y46-64-gpu01/) | 1,536 |
| [Nano 5 H100](results/three-way-20261128/nano5/) | 288 |

All reported timed proofs passed independent verification, and witness equality was checked. Protocols, per-block summaries, statistics, and offline verification manifests are preserved in these directories. The RTX table selects the three relevant configurations from its original experiment; the archived protocol and statistics remain unchanged.

Statistics use complete batch pairs as the experimental unit, exact two-sided permutation tests, and 50,000-resample percentile bootstrap intervals. All three gains on each platform have confidence intervals above one and remain significant under the original experiment's Holm correction (adjusted p=0.0390625 on RTX; p=0.0234375 on H100).

All blocks, including slow dual-GPU blocks, are retained. Dual-GPU throughput had about 10% variation on both platforms and failed the descriptive first-half/second-half stability check within 5%. These experiments support a throughput gain, but do not establish constant throughput or cross-day repeatability. More resident keys consume RAM/VRAM, and queueing increases individual latency; the method targets sustained throughput.

[Compute Sanitizer evidence](results/scaling-20261128/sanitizer/) reports zero memcheck errors with stream-ordered race tracking for one warmup and eight timed N=1024 proofs on the local GPU. This is limited validation of the patched sources, not exhaustive coverage of every circuit or remote binary.

Historical protocols retain hardware, configuration, binary/library hashes, and source hashes. Original proof/witness files and compressed backups remain under ignored `out/` paths. `offline-validation.json` records proof hashes; `raw-artifact-sha256.json`, where present, describes raw files. Historical paths and source snapshots are unchanged.

## Reproducing the three-way comparison

After building and generating the inputs and keys above, use the following to run a new RTX experiment with the reported worker and batch settings. It runs only the three main configurations and enforces the fixed allocation through Linux CPU affinity:

```bash
CUDA_VISIBLE_DEVICES=0,1 python pipeline/scripts/three_way.py out/my-epochs/*.json \
  --keys out/my-keys --out out/my-three-way --trials 8 --epochs 64 --seed 20261129 \
  --single-provers 8 --dual-provers-per-gpu 12 --gpu-safety async --queue-depth 48 \
  --timeout 120 --cuda-wait sleep --cpu-policy shared --worker-threads 2 --shared-pool
python pipeline/scripts/verify_three_way.py out/my-three-way --keys out/my-keys
python pipeline/scripts/plot_three_way.py out/my-three-way --title 'RTX 4090: three-way comparison'
```

This is a new three-configuration run, not an exact replay of the archived experiment's full randomized order. The script writes the protocol before loading keys, verifies every proof, and records affinity and witness checks. `elapsed_ms` measures batch wall time; `mean_latency_ms` includes admitted-epoch queueing. Overlapping stage times cannot be added to infer the batch critical path.

For the recorded H100 worker and batch settings, [scripts/nano5_three_way.sbatch](scripts/nano5_three_way.sbatch) runs all three configurations through Slurm with the fixed allocation. It expects `out/epochs-1024/` and `out/keys-1024/`. Its default protocol uses four single-GPU workers, two workers per GPU for the dual configuration, 12 epochs per batch, queue depth eight, and blocking launches.

On Nano 5, use account `ACD115218`, partition `dev`, at most two GPUs, and a maximum six-minute job. Build on the login node and run GPU work through Slurm; do not use `salloc` or automatic job retries. The three-way job script has a three-minute limit and a maximum charge of 5 SU. Check the available quota and agreed test budget before submitting. Historical usage records remain under [results/](results/).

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
