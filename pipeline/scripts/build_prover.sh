#!/usr/bin/env bash
# Build the pinned gnark / ICICLE stack locally, without sudo or modifying Go's module cache.
set -euo pipefail
cd "$(dirname "$0")/../.."
source env.sh
mkdir -p out
go -C prover build -o ../out/pipeline_prover ./pipeline
if [[ ${1:-cpu} == cpu ]]; then exit 0; fi
if [[ ${1:-} != gpu ]]; then echo 'usage: build_prover.sh cpu|gpu' >&2; exit 1; fi
ICI_SOURCE="$(cd prover && go list -m -f '{{.Dir}}' github.com/ingonyama-zk/icicle-gnark/v3)"
if [[ ! -d out/icicle-src ]]; then
  mkdir -p out/icicle-src
  cp -a "$ICI_SOURCE/icicle/." out/icicle-src/
  chmod -R u+w out/icicle-src
fi
export ICI_PREFIX="$PWD/out/icicle-install"
cmake -S out/icicle-src -B build-icicle -DCMAKE_INSTALL_PREFIX="$ICI_PREFIX" \
  -DCMAKE_CUDA_COMPILER="$(command -v nvcc)" -DCURVE=bn254 -DCUDA_ARCH="${ZKLA_ICICLE_ARCH:-native}" \
  -DMSM=ON -DNTT=ON -DG2=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-icicle --target install -j "${ZKLA_BUILD_JOBS:-6}"
source prover/env_icicle.sh
go -C prover build -tags=icicle -o ../out/pipeline_prover_gpu ./pipeline
