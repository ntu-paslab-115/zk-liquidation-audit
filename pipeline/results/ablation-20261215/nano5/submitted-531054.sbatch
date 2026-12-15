#!/usr/bin/env bash
#SBATCH --job-name=zkla-abl
#SBATCH --account=ACD115218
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
export PATH="$PWD/.python/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
set -u
export PYTHONUNBUFFERED=1 ZKLA_SLURM_DEVICE_FILES=1
root="$PWD/out/ablation-$SLURM_JOB_ID"
mkdir "$root"
py="$PWD/.python/bin/python3.12"
nsys_bin=${NSYS_BIN:-/work/HPC_software/LMOD/nvidia/packages/cuda-12.6/bin/nsys}
[[ -x "$nsys_bin" ]] || nsys_bin=nsys
{ date -Is; hostname; lscpu; nvcc --version; "$nsys_bin" --version; "$py" -V; go version
  nvidia-smi --query-gpu=index,uuid,name,driver_version,memory.total --format=csv
} > "$root/environment.txt"
srun -n1 "$py" pipeline/scripts/ablation.py "$root/timing"
srun -n1 "$nsys_bin" profile --trace=cuda,nvtx --sample=none --cpuctxsw=none \
    --cuda-flush-interval=1000 --export=sqlite --output="$root/kernels" \
    "$py" pipeline/scripts/ablation.py "$root/profile" --profile
date -Is
