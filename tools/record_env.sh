#!/usr/bin/env bash
# Record the hardware/software environment of a measurement run (paper "Experiments" section).
# usage: tools/record_env.sh [out_file]      default: results/env_<host>_<date>.txt
# Run it on the machine and in the shell you measure from (after `source env.sh`).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/results/env_$(hostname -s)_$(date +%Y%m%d_%H%M%S).txt}"
mkdir -p "$(dirname "$OUT")"

section() { printf '\n## %s\n' "$1"; }
run() { printf '$ %s\n' "$*"; "$@" 2>&1 || echo "(failed: $*)"; }

{
  echo "# environment record"
  echo "date: $(date -Iseconds)"
  echo "host: $(hostname)"
  echo "git:  $(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null)$(git -C "$ROOT" diff --quiet 2>/dev/null || echo ' (dirty)')"

  section "GPU"
  run nvidia-smi --query-gpu=index,name,compute_cap,driver_version,memory.total,clocks.max.sm --format=csv
  run nvidia-smi
  section "CUDA toolkit"
  run nvcc --version
  echo "ZKLA_NVCC_FLAGS=${ZKLA_NVCC_FLAGS:-}"

  section "CPU"
  run lscpu
  section "Host compiler / build tools"
  run g++ --version
  run cmake --version
  if [ -f "$ROOT/build/CMakeCache.txt" ]; then
    grep -E '^(CMAKE_BUILD_TYPE|ZKLA_EFFECTIVE_CUDA_ARCHS|CMAKE_CUDA_COMPILER|CMAKE_CXX_FLAGS|CMAKE_CUDA_FLAGS|CMAKE_CXX_FLAGS_RELEASE|CMAKE_CUDA_FLAGS_RELEASE)[:=]' "$ROOT/build/CMakeCache.txt"
  fi
  section "Go / Python"
  command -v go >/dev/null && run go version
  command -v python3 >/dev/null && run python3 --version
  section "OS"
  run uname -a
  [ -f /etc/os-release ] && grep -E '^(PRETTY_NAME)=' /etc/os-release
} > "$OUT"
echo "wrote $OUT"
