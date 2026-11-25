# Shared toolchain setup, matched to NCHC Nano 5 (module load cuda/12.4).
# Usage (from any subfolder):  source ../env.sh   (adjust the relative path)
#
# CUDA, in order of preference:
#   1. `module load cuda/12.4` when the module system exists (Nano 5)
#   2. nvcc already on PATH (warns if it is not 12.4)
#   3. repo-local toolkit in .cuda-12.4 (NVIDIA redist archives, no sudo). Create it once:
#        mkdir .cuda-12.4 && cd .cuda-12.4
#        B=https://developer.download.nvidia.com/compute/cuda/redist; A=linux-sbsa   # x86_64 machines: A=linux-x86_64
#        for p in cuda_nvcc:12.4.131 cuda_cudart:12.4.127 cuda_cccl:12.4.127; do
#          n=${p%%:*}; v=${p##*:}; curl -sfL $B/$n/$A/$n-$A-$v-archive.tar.xz | tar xJ --strip-components=1; done
#        ln -sfn lib lib64        # nvcc looks for lib64
#      Remove it: rm -rf .cuda-12.4
#
# Build with:  nvcc -O3 -std=c++17 $ZKLA_NVCC_FLAGS ...
#
# Also exports ZKLA_ARCH: nvcc arch flags for the local GPU. CUDA 12.4 knows up to sm_90 (H100);
# on newer GPUs (e.g. GB300, sm_103) it falls back to compute_90 PTX, which the driver JIT-compiles.

ZKLA_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
export ZKLA_ROOT
ZKLA_CUDA_WANT="12.4"

if ! command -v nvcc >/dev/null 2>&1 && command -v module >/dev/null 2>&1; then
  module load cuda/$ZKLA_CUDA_WANT 2>/dev/null && echo "[env] module load cuda/$ZKLA_CUDA_WANT"
fi

if command -v nvcc >/dev/null 2>&1; then
  echo "[env] nvcc: $(command -v nvcc)"
elif [ -x "$ZKLA_ROOT/.cuda-$ZKLA_CUDA_WANT/bin/nvcc" ]; then
  ZKLA_CUDA="$ZKLA_ROOT/.cuda-$ZKLA_CUDA_WANT"
  export CUDA_HOME="$ZKLA_CUDA"
  export PATH="$ZKLA_CUDA/bin:$PATH"
  export LD_LIBRARY_PATH="$ZKLA_CUDA/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  echo "[env] nvcc: $ZKLA_CUDA/bin/nvcc (repo-local)"
else
  echo "[env] no nvcc found. Create .cuda-$ZKLA_CUDA_WANT (see the top of env.sh)." >&2
  return 1 2>/dev/null || exit 1
fi

ZKLA_NVCC_VER="$(nvcc --version | sed -n 's/.*release \([0-9.]*\).*/\1/p')"
[ "$ZKLA_NVCC_VER" = "$ZKLA_CUDA_WANT" ] || echo "[env] WARNING: nvcc is $ZKLA_NVCC_VER, Nano 5 uses $ZKLA_CUDA_WANT" >&2

# GPU architecture flags
cc="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -1 | tr -d '. ')"
if [ -z "$cc" ]; then
  export ZKLA_ARCH="-arch=sm_90"
  echo "[env] no GPU visible, building for sm_90 (H100)"
elif [ "$cc" -le 90 ]; then
  export ZKLA_ARCH="-arch=sm_$cc"
  echo "[env] GPU sm_$cc → $ZKLA_ARCH"
else
  export ZKLA_ARCH="-gencode arch=compute_90,code=compute_90"
  echo "[env] GPU sm_$cc is newer than CUDA $ZKLA_NVCC_VER supports → PTX compute_90 (JIT at load; timings differ from native)"
fi

# CUDA 12.4 + glibc >= 2.39 on aarch64 (e.g. Ubuntu 24.04 on Grace): math-vector.h uses ARM SVE/NEON
# builtin types that nvcc 12.4's front end does not know. Not needed on Nano 5 (x86_64).
ZKLA_WORKAROUND=""
if [ "$(uname -m)" = "aarch64" ] && [ "$ZKLA_NVCC_VER" = "12.4" ]; then
  ZKLA_WORKAROUND="-D__Float32x4_t=int -D__Float64x2_t=int -D__SVFloat32_t=int -D__SVFloat64_t=int -D__SVBool_t=int"
  export CUDAFLAGS="$ZKLA_WORKAROUND${CUDAFLAGS:+ $CUDAFLAGS}" # read by CMake (also for its compiler check)
  echo "[env] aarch64 + CUDA 12.4: adding glibc SVE type workaround"
fi
export ZKLA_NVCC_FLAGS="-Iinclude $ZKLA_ARCH $ZKLA_WORKAROUND"

# Python 3.12 venv with pinned build tools (requirements.txt): cmake, ninja.
if [ -x "$ZKLA_ROOT/.venv/bin/python" ]; then
  export PATH="$ZKLA_ROOT/.venv/bin:$PATH"
else
  echo "[env] no .venv: uv venv .venv --python 3.12 && uv pip install -r requirements.txt" >&2
fi
if ! command -v make >/dev/null 2>&1 && command -v ninja >/dev/null 2>&1; then
  export CMAKE_GENERATOR=Ninja
fi
echo "[env] cmake: $(cmake --version 2>/dev/null | head -1 | cut -d' ' -f3)  generator: ${CMAKE_GENERATOR:-Unix Makefiles}"

# Optional Go toolchain (gnark verifier): $ZKLA_ROOT/.go or go on PATH.
if ! command -v go >/dev/null 2>&1 && [ -x "$ZKLA_ROOT/.go/bin/go" ]; then
  export PATH="$ZKLA_ROOT/.go/bin:$PATH"
  export GOPATH="$ZKLA_ROOT/.gopath"
fi
command -v go >/dev/null 2>&1 && echo "[env] go: $(go version | cut -d' ' -f3)" || echo "[env] go: not found (only needed for tools/verify_go)"
