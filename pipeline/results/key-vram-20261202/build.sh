#!/bin/bash
set -eo pipefail
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.go/bin:$PWD/.python/bin:$PATH" GOPATH="$PWD/.gopath" ICI_PREFIX="$PWD/out/icicle-install"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
source pipeline/prover/env_icicle.sh
python3.12 out/key-vram-20261202-report/build.py
