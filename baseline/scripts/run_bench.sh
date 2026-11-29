#!/usr/bin/env bash
# Run the CPU benchmarks (bench_merkle_cpu, bench_witness_cpu) and record the environment next to the CSV.
#
# usage (from the repo root, after `source env.sh` and the top-level build):
#   baseline/scripts/run_bench.sh [all|merkle|witness] [build_dir] [bench options...]
#     module     default: all (merkle, then witness, into one CSV; column `module` tells them apart)
#     build_dir  default: build (top-level build)
#     options    passed to every bench that runs (default: N = 2^10 .. 2^16, each bench's own variants:
#                merkle scalar, omp, omp_avx512 (if the CPU has AVX-512 IFMA); witness scalar, omp;
#                omp variants with 1, 2, 4, 8, 16, 32 and all physical cores)
#
# Output: results/baseline/<host>_<cpu>_<date>.csv and env_<same>.txt (tools/record_env.sh plus the CMake
# settings and OpenMP variables of this run).
#
# Lab rules: the machines are shared. The script refuses to run if the 1-minute load average is above
# ZKLA_MAX_LOAD (default 1.0): another job on even one core slows every level barrier of the omp variant.
# Override with ZKLA_FORCE=1 for development runs only (not for the paper's numbers).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MODULE=all
case "${1:-}" in all | merkle | witness) MODULE=$1; shift ;; esac
BUILD="$ROOT/build"
if [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; then BUILD=$1; shift; fi
case $MODULE in
  all) MODULES="merkle witness" ;;
  *) MODULES=$MODULE ;;
esac
for m in $MODULES; do
  [ -x "$BUILD/baseline/bench_${m}_cpu" ] || { echo "run_bench: $BUILD/baseline/bench_${m}_cpu not found; build first" >&2; exit 1; }
done

cores=$(lscpu -p=CORE 2>/dev/null | grep -v '^#' | sort -u | wc -l)
if [ $# -eq 0 ]; then
  set -- --log-min 10 --log-max 16 --reps 20 --warmup 3 --threads "1,2,4,8,16,32,$cores"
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
  for m in $MODULES; do echo "bench: $BUILD/baseline/bench_${m}_cpu $*"; done
  echo "load average at start: $(cat /proc/loadavg)"
  echo "OMP_PLACES=$OMP_PLACES OMP_PROC_BIND=$OMP_PROC_BIND OMP_NUM_THREADS=${OMP_NUM_THREADS:-}"
  grep -E '^(CMAKE_BUILD_TYPE|CMAKE_CXX_COMPILER|CMAKE_CXX_FLAGS|CMAKE_CXX_FLAGS_RELEASE|ZKLA_CPU_MARCH|OpenMP_CXX_FLAGS)[:=]' \
    "$BUILD/CMakeCache.txt" 2>/dev/null || echo "(no CMakeCache.txt in $BUILD)"
} >> "$OUT/env_$stamp.txt"

append=0
for m in $MODULES; do
  echo "run_bench: $m" >&2
  "$BUILD/baseline/bench_${m}_cpu" "$@" --out "$OUT/$stamp.csv" --append $append
  append=1  # later modules add rows to the same CSV, without a second header
done
echo "load average at end: $(cat /proc/loadavg)" >> "$OUT/env_$stamp.txt"
echo "wrote $OUT/$stamp.csv"
