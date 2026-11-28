#!/usr/bin/env bash
# Build the pinned gnark / ICICLE stack locally, without sudo or modifying Go's module cache.
set -euo pipefail
cd "$(dirname "$0")/../.."
source env.sh
mkdir -p out
go -C pipeline/prover build -o "$PWD/out/pipeline_prover" .
if [[ ${1:-cpu} == cpu ]]; then exit 0; fi
if [[ ${1:-} != gpu ]]; then echo 'usage: build_prover.sh cpu|gpu' >&2; exit 1; fi
ICI_SOURCE="$(cd pipeline/prover && go list -m -f '{{.Dir}}' github.com/ingonyama-zk/icicle-gnark/v3)"
if [[ ! -d out/icicle-src ]]; then
  mkdir -p out/icicle-src
  cp -a "$ICI_SOURCE/icicle/." out/icicle-src/
  chmod -R u+w out/icicle-src
fi
export ICI_PREFIX="$PWD/out/icicle-install"
python3 pipeline/scripts/patch_icicle_lifetimes.py --cpp out/icicle-src
icicle_configure=(cmake -S out/icicle-src -B build-icicle -DCMAKE_INSTALL_PREFIX="$ICI_PREFIX" \
  -DCMAKE_CUDA_COMPILER="$(command -v nvcc)" -DCURVE=bn254 -DCUDA_ARCH="${ZKLA_ICICLE_ARCH:-native}" \
  -DMSM=ON -DNTT=ON -DG2=ON -DCMAKE_BUILD_TYPE=Release)
"${icicle_configure[@]}"
# Upstream selects clang after project(); changing an existing compiler can reset
# the cache and drop -D options. Reapply and validate before any installation.
"${icicle_configure[@]}"
python3 - "$ICI_PREFIX" <<'PY'
from pathlib import Path
import sys
cache=Path('build-icicle/CMakeCache.txt').read_text().splitlines()
assert 'CMAKE_INSTALL_PREFIX:PATH='+sys.argv[1] in cache, 'Refuse installation outside the local prefix'
assert any(line.startswith('CURVE:') and line.endswith('=bn254') for line in cache), 'Missing curve configuration'
PY
cmake --build build-icicle --target install -j "${ZKLA_BUILD_JOBS:-6}"
source pipeline/prover/env_icicle.sh
go -C pipeline/prover build -overlay="$PWD/out/gnark-overlay/overlay.json" -tags=icicle -o "$PWD/out/pipeline_prover_gpu" .
