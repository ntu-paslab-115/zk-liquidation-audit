#!/usr/bin/env bash
# Start exactly one waiting comparison in the user's GPU-capable host shell.
set -euo pipefail
queue_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$queue_root"
mkdir -p out
queue_log="$(mktemp "$queue_root/out/compare-queue.XXXXXX.log")"
nohup env CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0,1}" \
  python3 -u onchain/scripts/run_real_epoch.py \
  --compare --wait-gpus --keys out/my-keys --gpus 0,1 \
  --provers-per-gpu 12 --prover-threads 2 --cpu-budget 16 \
  --queue-depth 48 --warmup 24 --epochs 48 --snapshot-count 4 --trials 3 \
  "$@" >"$queue_log" 2>&1 < /dev/null &
queue_pid=$!
sleep 1
if ! kill -0 "$queue_pid" 2>/dev/null; then
  cat "$queue_log"
  exit 1
fi
printf 'Waiting comparison started: PID %s\nLog: %s\n' "$queue_pid" "$queue_log"
printf 'Follow progress: tail -f %q\n' "$queue_log"
