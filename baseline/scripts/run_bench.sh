#!/usr/bin/env bash
# Run bench_merkle_cpu and record the environment next to the CSV.
#
# usage (from the repo root, after `source env.sh` and the top-level build):
#   baseline/scripts/run_bench.sh [build_dir] [bench_merkle_cpu options...]
#     build_dir  default: build (top-level build)
#     options    passed to bench_merkle_cpu (default: N = 2^10 .. 2^16, scalar + omp with 1..36 threads)
#
# Output: results/baseline/<host>_<cpu>_<date>.csv and env_<same>.txt (tools/record_env.sh plus the CMake
# settings and OpenMP variables of this run).
#
# Lab rules: the machines are shared. The script refuses to run if the 1-minute load average is above
# ZKLA_MAX_LOAD (default 1.0): another job on even one core slows every level barrier of the omp variant.
# Override with ZKLA_FORCE=1 for development runs only (not for the paper's numbers).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD="${1:-$ROOT/build}"
[ $# -gt 0 ] && shift
BENCH="$BUILD/baseline/bench_merkle_cpu"
[ -x "$BENCH" ] || { echo "run_bench: $BENCH not found; build first" >&2; exit 1; }

cores=$(lscpu -p=CORE 2>/dev/null | grep -v '^#' | sort -u | wc -l)
if [ $# -eq 0 ]; then
  set -- --log-min 10 --log-max 16 --reps 20 --warmup 3 --variants scalar,omp --threads "1,2,4,8,16,32,$cores"
fi

load=$(cut -d' ' -f1 /proc/loadavg)
if awk -v l="$load" -v m="${ZKLA_MAX_LOAD:-1.0}" 'BEGIN { exit !(l > m) }' && [ "${ZKLA_FORCE:-0}" != 1 ]; then
  echo "run_bench: load average $load > ${ZKLA_MAX_LOAD:-1.0}; someone else is using the CPU. Busiest processes:" >&2
  ps -eo user,pcpu,comm --sort=-pcpu | head -6 >&2
  echo "Try later, or ZKLA_FORCE=1 for a development run." >&2
  exit 1
fi

export OMP_PLACES="${OMP_PLACES:-cores}"
export OMP_PROC_BIND="${OMP_PROC_BIND:-close}"

cpu=$(lscpu | sed -n 's/^Model name: *//p' | head -1 | sed 's/(R)//g; s/(TM)//g; s/Intel //; s/AMD //; s/ CPU//; s/ @.*//; s/[^A-Za-z0-9]\+/-/g; s/^-//; s/-$//')
stamp="$(hostname -s)_${cpu}_$(date +%Y%m%d_%H%M%S)"
OUT="$ROOT/results/baseline"
mkdir -p "$OUT"

"$ROOT/tools/record_env.sh" "$OUT/env_$stamp.txt"
{
  printf '\n## baseline build (%s)\n' "$BUILD"
  echo "bench: $BENCH $*"
  echo "load average at start: $(cat /proc/loadavg)"
  echo "OMP_PLACES=$OMP_PLACES OMP_PROC_BIND=$OMP_PROC_BIND OMP_NUM_THREADS=${OMP_NUM_THREADS:-}"
  grep -E '^(CMAKE_BUILD_TYPE|CMAKE_CXX_COMPILER|CMAKE_CXX_FLAGS|CMAKE_CXX_FLAGS_RELEASE|ZKLA_CPU_MARCH|OpenMP_CXX_FLAGS)[:=]' \
    "$BUILD/CMakeCache.txt" 2>/dev/null || echo "(no CMakeCache.txt in $BUILD)"
} >> "$OUT/env_$stamp.txt"

"$BENCH" "$@" --out "$OUT/$stamp.csv"
echo "wrote $OUT/$stamp.csv"
