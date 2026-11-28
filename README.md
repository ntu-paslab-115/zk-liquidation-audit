# GPU-Accelerated ZK Liquidation Integrity Audit

## Rules

- Put your work in an independent directory under root directory, for example: `witness/`
- Use `feature/<your-work>` as feature name, for example: `feature/witness`, `feature/merkle-tree`
- Push your work to your own branch, then add a PR.

## Setup

Run once from the repo root. Everything is installed inside the repo.

```bash
# 1. Python 3.12 + cmake / ninja
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt

# 2. CUDA 12.4 (skip on Nano 5: env.sh runs `module load cuda/12.4`)
A=$([ "$(uname -m)" = aarch64 ] && echo linux-sbsa || echo linux-x86_64)
B=https://developer.download.nvidia.com/compute/cuda/redist
mkdir .cuda-12.4 && for p in cuda_nvcc:12.4.131 cuda_cudart:12.4.127 cuda_cccl:12.4.127; do
  n=${p%%:*}; v=${p##*:}; curl -sfL $B/$n/$A/$n-$A-$v-archive.tar.xz | tar xJ -C .cuda-12.4 --strip-components=1
done && ln -sfn lib .cuda-12.4/lib64
```

**In every new shell**: 
```
source env.sh
```

First build (and after pulling changes):
```
cmake -S . -B build && cmake --build build -j
ctest --test-dir build
```

## Pinned versions

Do not install the latest versions on your own. To change a version, tell the group first and update both this table and the corresponding file.

| Component | Version | Defined in | Status |
| --- | --- | --- | --- |
| CUDA Toolkit | **12.4** (ICICLE needs ≥ 12) | `CMakeLists.txt` (version check), `env.sh` | Pinned; same as Nano 5 `module load cuda/12.4` |
| Host compiler | GCC (recorded with measurements) | output of `tools/record_env.sh` | GCC 13.3 locally |
| CMake / Ninja | 3.31.10 / 1.13.2 | `requirements.txt` | Pinned |
| Python + packages | 3.12 | `.python-version`, `requirements.txt` | Python pinned; reference-implementation packages pending |

## Member 4: epoch pipeline

See [pipeline/README.md](pipeline/README.md) for serial/stream comparisons, persistent
CPU/ICICLE proof workers, bounded epoch scheduling, and 1/2-GPU commands.
Current results and comparison definitions are recorded in [pipeline/COMPLETION.md](pipeline/COMPLETION.md).
