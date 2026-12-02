#!/bin/bash
#SBATCH -A ACD115218
#SBATCH -p dev
#SBATCH --gres=gpu:1
#SBATCH -c 12
#SBATCH --mem=105G
#SBATCH -t 00:03:00
#SBATCH -J zkla-key-vram
#SBATCH -o out/key-vram-20261202-report/slurm-%j.log
set -eo pipefail
module load gcc/11.5.0 cuda/12.4
export ICI_PREFIX="$PWD/out/icicle-install" CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
source pipeline/prover/env_icicle.sh
export GOMAXPROCS=12 ZKLA_TRUSTED_KEY_CACHE=1 ZKLA_STREAM_MSM=0 ZKLA_CUDA_WAIT_MODE=sleep
dir=out/key-vram-20261202-report
test -r out/probe-inputs/n65536.bin
hostname
nvidia-smi --query-gpu=name,uuid,memory.total --format=csv,noheader
printf '{"witness":"out/probe-inputs/n65536.bin","output":"%s/proof.json"}\n' "$dir" |
  srun "$dir/probe" serve out/sizes/keys-65536 gpu
test -s "$dir/proof.json"
