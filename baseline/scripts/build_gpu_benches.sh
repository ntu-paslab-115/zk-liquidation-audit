#!/usr/bin/env bash
# Build member 1's bench_merkle and member 2's bench_witness with nvcc only, for machines whose CMake is older
# than the 3.28 the project needs (Nano 5 login node: CMake 3.20, no pip). Member 6, for the Nsight runs.
#
# usage (from the repo root):  baseline/scripts/build_gpu_benches.sh [arch]     arch default 90 (H100)
#   Nano 5:  module load gcc/11.5.0 cuda/12.4 && baseline/scripts/build_gpu_benches.sh
#
# Same flags as the CMake Release build: -O3 -DNDEBUG -std=c++17, code for sm_<arch> plus compute_<arch> PTX
# (CMake with -DZKLA_CUDA_ARCHS=<arch>), the fused kernel's register cap at its default (2, set in
# merkle_fused.cu). Added: -lineinfo, which maps the SASS back to source lines in Nsight Compute and does not
# change the generated code's optimization. Output paths as in the CMake build, so
# baseline/scripts/nano5_ncu_check.sbatch finds them: build/merkle_tree/bench_merkle, build/witness/bench_witness.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
ARCH=${1:-90}
command -v nvcc >/dev/null || { echo "build_gpu_benches: no nvcc (Nano 5: module load cuda/12.4)" >&2; exit 1; }
ver=$(nvcc --version | sed -n 's/.*release \([0-9.]*\),.*/\1/p')
[ "$ver" = 12.4 ] || echo "build_gpu_benches: WARNING nvcc $ver; the project pins CUDA 12.4" >&2
FLAGS=(-O3 -DNDEBUG -std=c++17 -lineinfo "-gencode=arch=compute_$ARCH,code=[compute_$ARCH,sm_$ARCH]")
mkdir -p build/merkle_tree build/witness

set -x
nvcc "${FLAGS[@]}" -Imerkle_tree/include \
  merkle_tree/src/io.cpp merkle_tree/src/merkle_naive.cu merkle_tree/src/merkle_fused.cu merkle_tree/src/merkle_api.cu \
  merkle_tree/bench/bench_merkle.cu -o build/merkle_tree/bench_merkle
nvcc "${FLAGS[@]}" -Iwitness/include -Iwitness/src \
  witness/src/accounts.cpp witness/src/witness.cu witness/tools/bench_witness.cu -o build/witness/bench_witness
set +x
echo "built with nvcc $ver for sm_$ARCH: build/merkle_tree/bench_merkle build/witness/bench_witness"
