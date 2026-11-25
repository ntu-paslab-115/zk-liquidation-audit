#!/usr/bin/env bash
set -euo pipefail

export PATH="$PATH:$HOME/.foundry/bin"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR/contracts"

PORT="${PORT:-8545}"
RPC="http://127.0.0.1:$PORT"
N="${N:-1024}"
CRASH_PRICE="${CRASH_PRICE:-2700000000}"
EPOCH="${EPOCH:-1}"
DEADLINE_BLOCKS="${DEADLINE_BLOCKS:-20}"
export PRIVATE_KEY="${PRIVATE_KEY:-0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80}"
export DEADLINE_BLOCKS N

mkdir -p deployments data ../snapshot
FS="forge script --rpc-url $RPC --broadcast -q"

echo "== 0. 啟動 Anvil（port $PORT）"
anvil --port "$PORT" --silent --gas-limit 1000000000 &
ANVIL_PID=$!
trap 'kill $ANVIL_PID 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do cast block-number --rpc-url "$RPC" >/dev/null 2>&1 && break; sleep 0.2; done

echo "== 1. 部署合約"
$FS script/Deploy.s.sol:Deploy
MARKET=$(python3 -c "import json;print(json.load(open('deployments/local.json'))['market'])")
ORACLE=$(python3 -c "import json;print(json.load(open('deployments/local.json'))['oracle'])")

echo "== 2. 開 $N 個倉位（開倉期間價格在 2500–3500 隨機波動，開完回到 3000）"
$FS script/OpenPositions.s.sol:OpenPositions

echo "== 3. 崩盤：價格改成 $(python3 -c "print($CRASH_PRICE/1e6)")"
cast send "$ORACLE" "setPrice(uint256)" "$CRASH_PRICE" --private-key "$PRIVATE_KEY" --rpc-url "$RPC" >/dev/null
echo "   鏈上全掃描：不健康帳戶數 = $(cast call "$MARKET" "scanAll()(uint256)" --rpc-url "$RPC")"

if [[ "${SKIP_ID:-}" == "auto" ]]; then
  for ((i = 0; i < N; i++)); do
    if [[ "$(cast call "$MARKET" "isLiquidatable(uint256)(bool)" $i --rpc-url "$RPC")" == "true" ]]; then
      SKIP_ID=$i; break
    fi
  done
fi
if [[ -n "${SKIP_ID:-}" ]]; then export SKIP_ID; echo "   （keeper 會故意漏掉 id $SKIP_ID）"; fi

echo "== 4. keeper 清算"
$FS script/Keeper.s.sol:Keeper
echo "   keeper 之後鏈上全掃描：不健康帳戶數 = $(cast call "$MARKET" "scanAll()(uint256)" --rpc-url "$RPC")"

echo "== 5. 匯出快照 → data/accounts.json"
forge script script/ExportSnapshot.s.sol:ExportSnapshot --rpc-url "$RPC" -q
if [[ -z "${SKIP_ID:-}" ]]; then cp data/accounts.json ../snapshot/accounts.json; fi

echo "== 6. 提交快照（root 目前是佔位值，等成員 1 的 build_merkle）"
ROOT=$(python3 ../scripts/check_snapshot.py data/accounts.json --root-only)
$FS script/Audit.s.sol:Audit --sig "commit(uint256,uint256)" "$EPOCH" "$ROOT"

echo "== 7. 產生證明（目前用 Python 檢查代替；成員 3、4 接上後換成真的 GPU 證明）"
set +e
python3 ../scripts/check_snapshot.py data/accounts.json
CHECK=$?
set -e
if [[ $CHECK -eq 2 ]]; then
  echo "   快照格式錯誤，停止（這是程式問題，不是 keeper 漏報）" >&2
  exit 2
elif [[ $CHECK -eq 0 ]]; then
  head -c 256 /dev/zero > data/proof.bin
  $FS script/Audit.s.sol:Audit --sig "submit(uint256,string)" "$EPOCH" data/proof.bin
else
  echo "   證明產生不出來，等過 deadline（$DEADLINE_BLOCKS 個區塊）"
  cast rpc anvil_mine "$((DEADLINE_BLOCKS + 1))" --rpc-url "$RPC" >/dev/null
  $FS script/Audit.s.sol:Audit --sig "mark(uint256)" "$EPOCH"
fi

echo "== 8. 結果"
forge script script/Audit.s.sol:Audit --sig "status(uint256)" "$EPOCH" --rpc-url "$RPC" -q 2>&1 | grep -i status || \
  forge script script/Audit.s.sol:Audit --sig "status(uint256)" "$EPOCH" --rpc-url "$RPC"
