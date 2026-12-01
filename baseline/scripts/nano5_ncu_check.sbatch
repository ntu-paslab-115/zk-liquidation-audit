#!/usr/bin/env bash
# Nano 5: does Nsight Compute get the GPU performance counters? (member 6, before the roofline runs)
# One H100, a few seconds of work. Build first on the login node (its CMake 3.20 is too old for the
# project's CMakeLists, so nvcc directly):
#   module load gcc/11.5.0 cuda/12.4 && baseline/scripts/build_gpu_benches.sh
# then, from the repo root:  sbatch baseline/scripts/nano5_ncu_check.sbatch
# Result in ncu-check-<job>.log: "ERR_NVGPUCTRPERM" means no permission (as on lab A1); a line with
# sm__cycles_elapsed.avg and a number means ncu works and the roofline runs can go ahead.
# Account and partition as in member 4's scripts; agree on SU with member 4 before submitting.
#SBATCH --job-name=zkla-ncu-check
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --gres=gpu:1
#SBATCH --time=00:05:00
#SBATCH --output=ncu-check-%j.log
set -uo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
echo "host: $(hostname)  date: $(date -Is)"
nvidia-smi --query-gpu=name,driver_version,clocks.max.sm --format=csv
grep -m1 'model name' /proc/cpuinfo
command -v ncu && ncu --version
for b in build/merkle_tree/bench_merkle build/witness/bench_witness; do
  [ -x "$b" ] || { echo "missing $b: run baseline/scripts/build_gpu_benches.sh first"; exit 1; }
done
echo "== ncu on bench_merkle (one kernel, n = 2^10)"
ncu --metrics sm__cycles_elapsed.avg -c 1 build/merkle_tree/bench_merkle \
  --log-min 10 --log-max 10 --reps 1 --warmup 0 --variants naive
echo "== ncu on bench_witness (one kernel, n = 2^10)"
ncu --metrics sm__cycles_elapsed.avg -c 1 build/witness/bench_witness --runs 1 --min-log 10 --max-log 10
echo "done"
