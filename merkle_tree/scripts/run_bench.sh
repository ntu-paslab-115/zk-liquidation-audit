#!/usr/bin/env bash
# Run bench_merkle and record the environment next to the CSV.
#
# usage (from the repo root, after `source env.sh` and a build):
#   merkle_tree/scripts/run_bench.sh [build_dir] [bench_merkle options...]
#     build_dir  default: build-merkle (standalone build); for the top-level build use build/merkle_tree
#     options    passed to bench_merkle (default: the full set used for the paper, see below)
#
# Output: results/merkle/<host>_<gpu>_<date>.csv and the matching env_<...>.txt (tools/record_env.sh),
# plus the CMake settings of the build used.
#
# Lab rules: the machines are shared. The script refuses to run if another process is using the GPU
# (override with ZKLA_FORCE=1 only if you know the load is yours).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD="${1:-$ROOT/build-merkle}"
[ $# -gt 0 ] && shift
BENCH="$BUILD/bench_merkle"
[ -d "$BUILD/merkle_tree" ] && [ -x "$BUILD/merkle_tree/bench_merkle" ] && BENCH="$BUILD/merkle_tree/bench_merkle"
[ -x "$BENCH" ] || { echo "run_bench: $BENCH not found; build first" >&2; exit 1; }

# Default: every variant, every tile for fused (ablation), N = 2^10 .. 2^16, 50 reps after 5 warmups.
if [ $# -eq 0 ]; then
  set -- --log-min 10 --log-max 16 --reps 50 --warmup 5 \
         --variants naive,naive_graph,fused,fused_strided --tiles 32,64,128,256,512
fi

# Is anyone else on the GPU?
dev="${CUDA_VISIBLE_DEVICES:-0}"; dev="${dev%%,*}"
procs=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader -i "$dev" 2>/dev/null | grep -c . || true)
util=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits -i "$dev" 2>/dev/null | tr -d ' ' || echo 0)
if { [ "$procs" -gt 0 ] || [ "${util:-0}" -gt 5 ]; } && [ "${ZKLA_FORCE:-0}" != 1 ]; then
  echo "run_bench: GPU $dev is busy ($procs compute processes, ${util}% utilization); try later or another GPU" >&2
  nvidia-smi -i "$dev" >&2 || true
  exit 1
fi

nvcc_ver=$(nvcc --version 2>/dev/null | sed -n 's/.*release \([0-9.]*\).*/\1/p')
if [ "$nvcc_ver" != "12.4" ]; then
  echo "run_bench: WARNING nvcc $nvcc_ver (not 12.4): fine for development, not for the paper's numbers" >&2
fi

gpu=$(nvidia-smi --query-gpu=name --format=csv,noheader -i "$dev" | sed 's/NVIDIA //; s/GeForce //; s/[^A-Za-z0-9]\+/-/g; s/-$//')
stamp="$(hostname -s)_${gpu}_cuda${nvcc_ver}_$(date +%Y%m%d_%H%M%S)"
OUT="$ROOT/results/merkle"
mkdir -p "$OUT"

"$ROOT/tools/record_env.sh" "$OUT/env_$stamp.txt"
{
  printf '\n## merkle build (%s)\n' "$BUILD"
  echo "bench: $BENCH $*"
  grep -E '^(CMAKE_BUILD_TYPE|CMAKE_CUDA_ARCHITECTURES|ZKLA_EFFECTIVE_CUDA_ARCHS|CMAKE_CUDA_COMPILER|CMAKE_CUDA_FLAGS|CMAKE_CUDA_FLAGS_RELEASE|MERKLE_FUSED_MIN_BLOCKS)[:=]' \
    "$BUILD/CMakeCache.txt" 2>/dev/null || echo "(no CMakeCache.txt in $BUILD)"
} >> "$OUT/env_$stamp.txt"

"$BENCH" "$@" --out "$OUT/$stamp.csv"
echo "wrote $OUT/$stamp.csv"
