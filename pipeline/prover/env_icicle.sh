# ICICLE + CUDA environment for the GPU prover.
# Usage: source pipeline/prover/env_icicle.sh   (set ICI_PREFIX first if ICICLE is installed elsewhere)
: "${CUDA_HOME:=/usr/local/cuda-12.6}"
: "${ICI_PREFIX:=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/../.." && pwd)/out/icicle-install}"
export CUDA_HOME ICI_PREFIX
export PATH="$CUDA_HOME/bin:$PATH"
export CGO_LDFLAGS="-L$ICI_PREFIX/lib -Wl,-rpath,$ICI_PREFIX/lib"
# Curve backend depends on the field backend. Make both discoverable regardless
# of directory enumeration order in ICICLE's recursive dlopen loader.
export LD_LIBRARY_PATH="$ICI_PREFIX/lib:$ICI_PREFIX/lib/backend/bn254/cuda:$ICI_PREFIX/lib/backend/cuda:$CUDA_HOME/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export ICICLE_BACKEND_INSTALL_DIR="$ICI_PREFIX/lib/backend"
[ -d "$ICI_PREFIX/lib" ] || echo "[prover] ICICLE not found in $ICI_PREFIX (see the build instructions in the top-level README.md)" >&2
