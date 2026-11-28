#!/usr/bin/env bash
set -euo pipefail

export PATH="$PATH:$HOME/.foundry/bin"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR/contracts"

PORT="${PORT:-8545}"
export RPC="http://127.0.0.1:$PORT"
export N="${N:-1024}"
export DEADLINE_BLOCKS="${DEADLINE_BLOCKS:-12}"
if [[ -n "${SKIP_ID:-}" ]]; then export TAG="${TAG:-skip}"; else export TAG="${TAG:-normal}"; fi

mkdir -p deployments data
rm -rf broadcast cache/*/31337

echo "== 0. 啟動 Anvil（port $PORT）"
anvil --port "$PORT" --silent --gas-limit 1000000000 --accounts $((N + 10)) --balance 100 >/dev/null 2>&1 &
ANVIL_PID=$!
if [[ "${KEEP_ANVIL:-}" != "1" ]]; then
  trap 'kill $ANVIL_PID 2>/dev/null || true' EXIT
fi
for _ in $(seq 1 150); do cast block-number --rpc-url "$RPC" >/dev/null 2>&1 && break; sleep 0.2; done

echo "== 1. 部署合約"
forge script script/Deploy.s.sol:Deploy --rpc-url "$RPC" --broadcast -q

echo "== 2. 模擬（$N 個客戶陸續開倉、keeper 一直追著清算、固定間隔拍快照稽核，最後崩盤）"
python3 ../scripts/simulate.py

if [[ "${KEEP_ANVIL:-}" == "1" ]]; then
  echo
  echo "Anvil 還開著（port $PORT），可以用 cast 查鏈上資料；查完記得關掉：pkill anvil"
fi
