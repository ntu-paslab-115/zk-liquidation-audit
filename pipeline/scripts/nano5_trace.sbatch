#!/usr/bin/env bash
#SBATCH --job-name=zkla-nsys
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=60G
#SBATCH --gres=gpu:2
#SBATCH --time=00:04:00
#SBATCH --output=trace-%j.log
set -eo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.venv/bin:$PWD/.python/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
set -u
export PYTHONUNBUFFERED=1 ZKLA_SLURM_DEVICE_FILES=1
root="$PWD/out/trace-$SLURM_JOB_ID"
mkdir "$root"
py="$(command -v python3.12)"
nsys_bin=${NSYS_BIN:-/work/HPC_software/LMOD/nvidia/packages/cuda-12.6/bin/nsys}
[[ -x "$nsys_bin" ]] || nsys_bin=nsys
{ date -Is; hostname; lscpu; nvcc --version; "$nsys_bin" --version; "$py" -V; go version
  nvidia-smi --query-gpu=index,uuid,name,driver_version,memory.total --format=csv
  printf "CUDA_MPS_PIPE_DIRECTORY=%s\n" "${CUDA_MPS_PIPE_DIRECTORY:-unset}"
  if [[ -S /tmp/nvidia-mps/control ]]; then echo default_mps_socket=present; else echo default_mps_socket=absent; fi
} > "$root/environment.txt"
cd out/trace-build
srun -n1 "$nsys_bin" profile --trace=cuda,nvtx --gpuctxsw=true --sample=none --cpuctxsw=none \
    --export=sqlite --output="$root/kernels" \
    "$py" pipeline/scripts/ablation.py "$root/profile" --profile
date -Is
