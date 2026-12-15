#!/usr/bin/env bash
#SBATCH --job-name=zkla-abl
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=80G
#SBATCH --gres=gpu:2
#SBATCH --time=00:23:00
#SBATCH --output=ablation-%j.log
# Nano 5 allows 12 CPUs per allocated GPU. ablation.py pins every worker to the first UUID.
set -eo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.venv/bin:$PWD/.python/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
set -u
export PYTHONUNBUFFERED=1 ZKLA_SLURM_DEVICE_FILES=1
root="$PWD/out/ablation-$SLURM_JOB_ID"
mkdir "$root"
# Save the public verification key and inputs for the independent CPU check.
mkdir "$root/keys" "$root/inputs"
cp out/keys-1024/vk.bin "$root/keys/"
cp out/epochs-1024/*.json "$root/inputs/"
py="$(command -v python3.12)"
nsys_bin=${NSYS_BIN:-/work/HPC_software/LMOD/nvidia/packages/cuda-12.6/bin/nsys}
[[ -x "$nsys_bin" ]] || nsys_bin=nsys
{ date -Is; hostname; lscpu; nvcc --version; "$nsys_bin" --version; "$py" -V; go version
  nvidia-smi --query-gpu=index,uuid,name,driver_version,memory.total --format=csv
} > "$root/environment.txt"
# Capture GPU context switches separately via nano5_trace.sbatch.
srun -n1 "$py" pipeline/scripts/ablation.py "$root/timing"
date -Is
