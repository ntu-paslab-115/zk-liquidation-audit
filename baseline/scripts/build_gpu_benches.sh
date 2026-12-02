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
# Also built: build/merkle_tree/bench_merkle_nocap, the same with the fused kernel's register cap switched off
# (-DZKLA_FUSED_MIN_BLOCKS=1, member 1's ablation switch), and build/merkle_tree/ptxas_{cap,nocap}.txt, the
# registers per thread of the fused kernels in each build (ptxas -v); used by nano5_regcap.sbatch.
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
nvcc "${FLAGS[@]}" -DZKLA_FUSED_MIN_BLOCKS=1 -Imerkle_tree/include \
  merkle_tree/src/io.cpp merkle_tree/src/merkle_naive.cu merkle_tree/src/merkle_fused.cu merkle_tree/src/merkle_api.cu \
  merkle_tree/bench/bench_merkle.cu -o build/merkle_tree/bench_merkle_nocap
for cap in 2 1; do  # registers per thread of the fused kernels (ptxas reports them per kernel)
  out=build/merkle_tree/ptxas_$([ $cap = 2 ] && echo cap || echo nocap).txt
  nvcc "${FLAGS[@]}" -DZKLA_FUSED_MIN_BLOCKS=$cap -Imerkle_tree/include -Xptxas -v -c merkle_tree/src/merkle_fused.cu \
    -o /dev/null > "$out" 2>&1
done
nvcc "${FLAGS[@]}" -Iwitness/include -Iwitness/src \
  witness/src/accounts.cpp witness/src/witness.cu witness/tools/bench_witness.cu -o build/witness/bench_witness
mkdir -p build/baseline
nvcc "${FLAGS[@]}" -Imerkle_tree/include baseline/bench/bench_hash_latency.cu -o build/baseline/bench_hash_latency
set +x
echo "built with nvcc $ver for sm_$ARCH: build/merkle_tree/bench_merkle build/merkle_tree/bench_merkle_nocap" \
  "build/witness/bench_witness build/baseline/bench_hash_latency"
