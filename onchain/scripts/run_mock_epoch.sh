#!/usr/bin/env bash
set -euo pipefail

export PATH="$PATH:$HOME/.foundry/bin"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR/contracts"

PORT="${PORT:-8545}"
RPC="http://127.0.0.1:$PORT"
N="${N:-1024}"
CRASH_PRICE="${CRASH_PRICE:-2700000000}"
STEP_PCT="${STEP_PCT:-1}"
EPOCH="${EPOCH:-1}"
DEADLINE_BLOCKS="${DEADLINE_BLOCKS:-20}"
ADMIN_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
export DEADLINE_BLOCKS N

mkdir -p deployments data ../snapshot
rm -rf broadcast cache/*/31337
FS="forge script --rpc-url $RPC --broadcast -q"

echo "== 0. 啟動 Anvil（port $PORT）"
anvil --port "$PORT" --silent --gas-limit 1000000000 --accounts $((N + 10)) --balance 100 >/dev/null 2>&1 &
ANVIL_PID=$!
if [[ "${KEEP_ANVIL:-}" != "1" ]]; then
  trap 'kill $ANVIL_PID 2>/dev/null || true' EXIT
fi
for _ in $(seq 1 150); do cast block-number --rpc-url "$RPC" >/dev/null 2>&1 && break; sleep 0.2; done

echo "== 1. 部署合約"
$FS script/Deploy.s.sol:Deploy
dep() { python3 -c "import json;print(json.load(open('deployments/local.json'))['$1'])"; }
MARKET=$(dep market); ORACLE=$(dep oracle); USDC=$(dep usdc); REGISTRY=$(dep registry); KEEPER=$(dep keeper)

echo "== 2. $N 個客戶各自開倉（每張開倉價都不同，價格在 3000 ± 2% 內波動；keeper 一直在運作）"
$FS script/OpenPositions.s.sol:OpenPositions --sig "fund()"
BATCH="${BATCH:-128}"
for ((s = 0; s < N; s += BATCH)); do
  $FS script/OpenPositions.s.sol:OpenPositions --sig "openRange(uint256,uint256)" "$s" "$BATCH"
  printf "   已開倉 %d / %d\r" "$(( s + BATCH < N ? s + BATCH : N ))" "$N"
done
echo

echo "== 3–4. 崩盤：價格從當時的市價每次跌 ${STEP_PCT}%，跌到 $(python3 -c "print($CRASH_PRICE/1e6)")；每跌一次 keeper 就清算一次"
echo "   崩盤前還開著的倉位 = $(cast call "$MARKET" "openCount()(uint256)" --rpc-url "$RPC")"
PRICE=$(cast call "$ORACLE" "price()(uint256)" --rpc-url "$RPC" | cut -d' ' -f1)
TOTAL_LIQ=0
while (( PRICE > CRASH_PRICE )); do
  PRICE=$(( PRICE * (100 - STEP_PCT) / 100 ))
  (( PRICE < CRASH_PRICE )) && PRICE=$CRASH_PRICE
  cast send "$ORACLE" "setPrice(uint256)" "$PRICE" --private-key "$ADMIN_KEY" --rpc-url "$RPC" >/dev/null
  BAD=$(cast call "$MARKET" "scanAll()(uint256)" --rpc-url "$RPC" | cut -d' ' -f1)

  if [[ "${SKIP_ID:-}" == "auto" && "$BAD" -gt 0 ]]; then
    for ((i = 0; i < N; i++)); do
      if [[ "$(cast call "$MARKET" "isLiquidatable(uint256)(bool)" $i --rpc-url "$RPC")" == "true" ]]; then
        SKIP_ID=$i; break
      fi
    done
    echo "   （keeper 會一直故意漏掉 id $SKIP_ID）"
  fi
  [[ -n "${SKIP_ID:-}" && "${SKIP_ID}" != "auto" ]] && export SKIP_ID

  OPEN_BEFORE=$(cast call "$MARKET" "openCount()(uint256)" --rpc-url "$RPC" | cut -d' ' -f1)
  if (( BAD > 0 )); then $FS script/Keeper.s.sol:Keeper >/dev/null; fi
  OPEN_AFTER=$(cast call "$MARKET" "openCount()(uint256)" --rpc-url "$RPC" | cut -d' ' -f1)
  LIQ=$(( OPEN_BEFORE - OPEN_AFTER )); TOTAL_LIQ=$(( TOTAL_LIQ + LIQ ))
  printf "   價格 %8.2f：該清算 %3d，keeper 清算 %3d\n" "$(python3 -c "print($PRICE/1e6)")" "$BAD" "$LIQ"
done
[[ "${SKIP_ID:-}" == "auto" ]] && unset SKIP_ID
echo "   keeper 共清算 $TOTAL_LIQ 個；最後鏈上全掃描：不健康帳戶數 = $(cast call "$MARKET" "scanAll()(uint256)" --rpc-url "$RPC")"

echo "== 5. 匯出快照 → data/accounts.json"
forge script script/ExportSnapshot.s.sol:ExportSnapshot --rpc-url "$RPC" -q
if [[ -z "${SKIP_ID:-}" ]]; then cp data/accounts.json ../snapshot/accounts.json; fi

echo "== 6. sequencer 提交快照（root = Poseidon2 Merkle root）"
ROOT=$(python3 ../scripts/poseidon2_root.py data/accounts.json --decimal)
echo "   root = $(python3 -c "print(f'{$ROOT:064x}')")"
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
echo "   keeper 賺到的清算獎金 = $(cast call "$USDC" "balanceOf(address)(uint256)" "$KEEPER" --rpc-url "$RPC" | cut -d' ' -f1 | python3 -c "import sys;print(f'{int(sys.stdin.read())/1e6:,.2f} USDC')")"
echo "   累計壞帳             = $(cast call "$MARKET" "totalBadDebt()(uint256)" --rpc-url "$RPC" | cut -d' ' -f1 | python3 -c "import sys;print(f'{int(sys.stdin.read())/1e6:,.2f} USDC')")"
forge script script/Audit.s.sol:Audit --sig "status(uint256)" "$EPOCH" --rpc-url "$RPC" -q 2>&1 | grep -i status || \
  forge script script/Audit.s.sol:Audit --sig "status(uint256)" "$EPOCH" --rpc-url "$RPC"

if [[ "${KEEP_ANVIL:-}" == "1" ]]; then
  echo
  echo "Anvil 還開著（port $PORT），可以用 cast 查鏈上資料："
  echo "  MARKET=$MARKET  ORACLE=$ORACLE  USDC=$USDC  REGISTRY=$REGISTRY"
  echo "查完記得關掉：pkill anvil"
fi
