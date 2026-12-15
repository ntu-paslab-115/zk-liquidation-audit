# GPU-Accelerated Zero-Knowledge Liquidation Audit

This repository builds a CUDA pipeline for Merkle tree construction, witness generation, and Groth16 proving. The [H100 experiment records](pipeline/results/ablation-20261215/nano5/) include the measured configuration, timings, and GPU traces.

## Hardware and environment

| Component | H100 benchmark configuration |
| --- | --- |
| Platform | NCHC Nano 5, Linux x86-64, Slurm |
| GPU | One NVIDIA H100 80 GB HBM3, compute capability 9.0 |
| CPU and memory | Intel Xeon Platinum 8480CL, 16 CPU cores, 80 GiB requested for timing |
| NVIDIA software | Driver 580.196.11, CUDA Toolkit 12.4, Nsight Systems 2024.5.1 for profiling |
| Build tools | GCC 11.5, Clang and Clang++, CMake 3.31.10, Ninja 1.13.2 |
| Runtime | Python 3.12, Go 1.24.4, gnark 0.14.0, gnark-crypto 0.19.0, icicle-gnark 3.2.2 |

Nano 5 limits each allocated GPU to 12 CPU cores. The jobs reserve two GPUs to obtain 16 cores and pin all workers to the first GPU.

## Build

Run from the repository root in Bash. On Nano 5, load `gcc/11.5.0` and `cuda/12.4` with `module load`. Ensure Go, Clang, Python 3.12, and `nvcc` are on your path.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ZKLA_ICICLE_ARCH=90
cmake -S pipeline -B build/pipeline -G Ninja -DCMAKE_CUDA_ARCHITECTURES=90
cmake --build build/pipeline --target prepare_worker -j 4
go -C pipeline/prover mod download
bash pipeline/scripts/build_prover.sh gpu
bash pipeline/scripts/build_ablation.sh
```

## Run

Generate four synthetic snapshots and a matching key set once per checkout. Reuse the same inputs and keys across runs.

```bash
source pipeline/prover/env_icicle.sh
python pipeline/scripts/gen_epochs.py --n 1024 --epochs 4 --out out/epochs-1024
GOMAXPROCS=16 out/pipeline_prover setup 1024 out/keys-1024
```

On an H100 compute node with 16 CPUs, run the [paired benchmark](pipeline/scripts/ablation.py) in a fresh output directory.

```bash
python pipeline/scripts/ablation.py out/h100/timing
```

On Nano 5, submit the [timing job](pipeline/scripts/nano5_ablation.sbatch) and the optional [Nsight trace](pipeline/scripts/nano5_trace.sbatch) from the repository root. Set `SLURM_ACCOUNT` to your project account.

```bash
sbatch --account="$SLURM_ACCOUNT" pipeline/scripts/nano5_ablation.sbatch
bash pipeline/scripts/build_trace_prover.sh
sbatch --account="$SLURM_ACCOUNT" pipeline/scripts/nano5_trace.sbatch
```

Slurm writes the runs to `out/ablation-<job-id>/` and `out/trace-<job-id>/`. See the [verification and plotting commands](pipeline/results/ablation-20261215/nano5/#reproduce-the-analysis).
