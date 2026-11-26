# onchain/：鏈上合約與整合（成員 5）

Foundry 合約、Anvil 開倉、keeper、快照匯出、稽核流程與 Gas 量測（區塊鏈報告用）。

## 進度（對照分工文件的時程）

| 日期 | 工作 | 狀態 | 說明 |
|---|---|---|---|
| 11/24 | 在 Anvil 開倉 | ✅ 完成 | 1,024 個客戶各用自己的帳號開倉，押金用 MockUSDC 真的轉帳 |
| 11/25–26 | `PerpMarket`、`AuditRegistry` 合約 | ✅ 完成 | `forge test` 45 個測試全部通過 |
| 11/27 | 用 gnark verifier 測 `submitAudit()` | ❌ 還沒做 | 目前接的是 `MockVerifier`（假的檢查員） |
| 11/28 | 從 Anvil 匯出 `accounts.json` | ✅ 完成 | 2026-11-26 在 paslab36（RTX 4090、CUDA 12.6）實測：成員 1 的 GPU Merkle tree（`feature/merkle-tree` 81c201c）和成員 2 的 `gen_witness`（`main`）都能讀取；成員 1 的 GPU root、成員 2 `verify_witness.py --require-root` 重算的 root、我們 `poseidon2_root.py` 的 root 三方一致 |
| 11/29 | 鏈 → GPU → 鏈 | ❌ 等成員 4 | |
| 11/30 | Gas 量測、崩盤模擬 | 🟡 一半 | 全掃描 ✅（N = 2^4–2^16 實測）；Groth16 ❌；崩盤模擬 ❌ |

## 架構

```
                    ┌──────────────┐
  管理員改價格 ───→ │  MockOracle  │  報價板：ETH 現在多少錢
                    └──────┬───────┘
                           │ 讀價格
  客戶開倉 ─────→  ┌──────┴───────┐  ←─── keeper 清算
  （付 USDC）      │  PerpMarket  │  銀行櫃台：開倉、判斷健康、清算
                    └──────┬───────┘
                           │ 收押金、發獎金
                    ┌──────┴───────┐
                    │   MockUSDC   │  測試用的錢
                    └──────────────┘

  sequencer 拍快照 ─→ ┌───────────────┐
  稽核員交證明 ────→  │ AuditRegistry │  稽核登記處：記快照、驗證明、標記有問題
                      └──────┬────────┘
                             │ 呼叫檢查
                      ┌──────┴────────┐
                      │  IVerifier    │  檢查員的規格（介面）
                      │  └MockVerifier│  目前的假檢查員
                      └───────────────┘
```

## 檔案

| 路徑 | 內容 |
|---|---|
| `contracts/src/PerpMarket.sol` | 單一資產永續合約：開倉（含 permit 版）、`isLiquidatable`、`liquidate`（轉獎金、記壞帳）、`scanAll`（Gas 對照組）；另有 `closePosition`（自己平倉，Demo 沒用到） |
| `contracts/src/MockUSDC.sol` | 測試用穩定幣（6 位小數，支援 EIP-2612 permit） |
| `contracts/src/AuditRegistry.sol` | `commitSnapshot`（只有 sequencer）、`submitAudit`（防重放、deadline）、`markUnhealthy` |
| `contracts/src/MockOracle.sol` | 可手動改價的預言機 |
| `contracts/src/IVerifier.sol` | verifier 介面，公開輸入順序 `[root, price, block_number]` |
| `contracts/src/MockVerifier.sol` | 假 verifier（開發期，等成員 3 的 `Verifier.sol`） |
| `contracts/test/` | 單元測試、fuzz、Gas 量測 |
| `contracts/script/Roles.sol` | 各角色的私鑰（從 Anvil 助記詞推出） |
| `contracts/script/` | 部署、發錢與開倉、keeper、匯出快照、稽核 |
| `scripts/run_mock_epoch.sh` | 一鍵在 Anvil 跑完整個 epoch（**假證明**，開發用；不是最後的 Demo） |
| `scripts/check_snapshot.py` | 依成員 3 的讀檔規則檢查快照，並用同一條公式重算健康（真證明接上前代替 prover） |
| `scripts/poseidon2_root.py` | 照 `interfaces/zk_interface.json` 算 Poseidon2 Merkle root（每次先用 test vector 自我檢查） |
| `snapshot/accounts.json` | Anvil 匯出的快照（634 個帳戶，n = 1024），給成員 1、2、3 |
| `results/gas_scan.csv` | 鏈上全掃描 Gas 量測結果 |

## 執行

需要 [Foundry](https://getfoundry.sh)（forge 1.10.0）與 Python 3。

```bash
cd onchain/contracts
forge install foundry-rs/forge-std --no-git   # 第一次（lib/ 不進 git）
forge test                                    # 45 個測試（全掃描 Gas 只量到 2^12，約 1 秒）
cd ..
./scripts/run_mock_epoch.sh                   # 正常 epoch → Verified，更新 snapshot/accounts.json（約 5 分鐘）
SKIP_ID=auto ./scripts/run_mock_epoch.sh      # keeper 一直故意漏一個 → Unhealthy（不覆蓋 snapshot/）
KEEP_ANVIL=1 ./scripts/run_mock_epoch.sh      # 跑完不關鏈，可以用 cast 查鏈上資料（查完 pkill anvil）
python3 scripts/poseidon2_root.py snapshot/accounts.json   # 算快照的 Poseidon2 root

# 完整 Gas 量測（全掃描 2^4–2^16，約 11 分鐘）
cd contracts && SCAN_MAX_K=16 forge test --match-contract GasBench -vv && cp data/gas_scan.csv ../results/
```

同一個資料夾一次只能跑一個 `run_mock_epoch.sh`（forge 的送交易紀錄會互相衝突）。

## 角色與資金流向

每個角色用不同的 Anvil 帳號（同一組公開測試助記詞推出）：

| Anvil 帳號 | 角色 | 做的事 |
|---|---|---|
| 0 號 | 管理員 | 部署合約、管理報價板、發 USDC 給客戶、放 5,000,000 USDC 進市場當資金池 |
| 1 號 | sequencer | `commitSnapshot`（合約只接受這個帳號） |
| 2 號 | keeper | `liquidate`，清算獎金轉進這個帳號 |
| 3 號 | 稽核員 | `submitAudit`、`markUnhealthy` |
| 10 號起 | 客戶 | 第 i 個客戶用 10 + i 號開倉 |

| 動作 | USDC 怎麼動 |
|---|---|
| 開倉 | 客戶用 EIP-2612 permit 簽名授權，押金從客戶轉進市場合約（一筆交易） |
| 清算 | keeper 拿 min(押金 × 10%, 被清算者剩下的錢)，獎金只從被清算者剩下的錢出，協議不倒貼；其餘留在市場。若清算太晚、虧損超過押金，超出部分記為壞帳（`totalBadDebt`） |

## accounts.json

格式依成員 3 的 `Guiedline.md` §3.1（讀檔程式 `zkc.Load`），可直接給 `go run ./audit file accounts.json`。

```json
{
  "version": 1,
  "block_number": 2198,
  "price": "2700000000",
  "maintenance_margin_bps": 500,
  "decimals": { "collateral": 6, "size": 6, "price": 6 },
  "n": 1024,
  "accounts": [
    { "id": 0, "position_id": 1, "collateral": "...", "size": "...", "entry_price": "..." }
  ]
}
```

- `id` 等於陣列位置（0 起連號）；`n` 是 ≥ 帳戶數的最小 2 的冪，尾端由讀檔程式補零帳戶。
- `position_id` 是鏈上 `PerpMarket` 的倉位編號（額外欄位，`zkc.Load` 會忽略）。已清算的倉位不放進快照，所以 `position_id` 會跳號。
- 大數字是十進位字串；`size` 帶號（正 = 多、負 = 空）。
- 每次跑 `block_number` 可能略有不同（Anvil 打包交易進區塊的方式不固定），帳戶內容和 root 相同。

健康公式（和 circuit 相同，§3.4）：
```
margin_scaled = (collateral·10^6 + size·(price − entry_price))·10000 − |size|·price·500 ≥ 0
```

## Mock epoch 條件與結果

`run_mock_epoch.sh` 的鏈上流程和 root 是真的，但下列兩項是假的，換成真的之後才是正式 Demo：

| 項目 | 現在 | 之後換成 |
|---|---|---|
| 證明 | `check_snapshot.py` 判斷全部健康就交空白 proof | 成員 3／4 的 GPU Groth16 證明 |
| 檢查員 | `MockVerifier`（永遠通過） | 成員 3 的 `Verifier.sol` |

條件：
- 1,024 個客戶（押金 100–10,000 USDC、槓桿 2–15 倍、多空隨機、SEED=42），錢包裡的 USDC 比押金多 0–50%。
- 開倉期間每開一張單之前價格隨機走一步（±0.4%，限制在 3000 ± 2%），所以開倉價幾乎都不同。
- keeper 一直在運作：開倉期間和崩盤期間，價格每變一次就檢查所有開著的倉位，該清算就清算。
- 崩盤：從當時的市價每步跌 1%，跌到 2700。每步跌幅小於維持保證金 5%，keeper 每步都清算就不會有人虧到負的。
- deadline 20 blocks。

| 情境 | 開倉 | 開倉期間清算 | 崩盤前還開著 | 崩盤期間清算 | 快照帳戶 | keeper 獎金 | 壞帳 | 結果 |
|---|---|---|---|---|---|---|---|---|
| 正常 | 1,024 | 91 | 933 | 299 | 634 | 200,265.40 USDC | 0 | Verified |
| keeper 一直漏掉 position 862 | 1,024 | 91 | 933 | 298 | 635 | 199,603.60 USDC | 0 | Unhealthy |

- 正常版本快照：634 筆、629 種不同開倉價（2,941.70–3,059.04）；做多 225、做空 409。
- 快照 root（Poseidon2）= `01f3ade74563ab7649300745cb7058d4582f7acc60049e4321c2772ce8762bee`；成員 1 的 GPU Merkle tree、成員 2 的 `verify_witness.py` 算出相同的 root。
- 漏報版本：被漏掉的 position 862 在快照裡是 id 525，`check_snapshot.py` 判定它不健康，證明交不出來，逾期後被標記為 Unhealthy。

## Gas（執行 Gas，不含 21,000 基本費與 calldata）

鏈上全掃描 `scanAll()`，N = 2^4–2^16 全部實測（`results/gas_scan.csv`）：

| N | Gas | 每帳戶 |
|---|---|---|
| 16 | 125,537 | 7,846 |
| 256 | 1,845,824 | 7,210 |
| 1,024 | 7,347,546 | 7,175 |
| 4,096 | 29,376,049 | 7,171 |
| 16,384 | 117,472,114 | 7,169 |
| 65,536 | 469,869,998 | 7,169 |

- 全掃描每帳戶約 7,170 Gas，完全線性；30M gas 的區塊最多掃約 4,180 個帳戶，N = 2^16 約需 16 個區塊。
- N > 約 4,180 時，一次 `scanAll` 在真實鏈上無法用一筆交易完成；表中數字是在測試環境把 gas 上限調高（`foundry.toml` 的 `gas_limit = "max"`）量出的執行 Gas。
- 量測方法：Foundry 測試中以 `gasleft()` 差值量測，量測前 `vm.cool()` 把 storage 設為冷狀態，模擬新交易第一次讀取。

## 限制

- 還沒有 Groth16 verifier 的實測 Gas；目前 `AuditRegistry` 接的是 MockVerifier。
- 證明暫時由 `check_snapshot.py` 代替。
- 只稽核一次（一個 epoch）；還沒有定期、多個 epoch 的稽核。
- root 由 sequencer 提交，合約不檢查它是否符合鏈上真實帳戶；`position_id` 也不在 root 承諾內。
- `poseidon2_root.py` 是 CPU 參考版，成員 1 的 GPU Merkle tree 接上後改用它的輸出。
- 預言機是可手動改價的 MockOracle；單一資產、簡單 margin 公式；清算後剩餘押金全部留在市場（沒有保險基金、沒有部分清算）。
- Anvil 收到交易立刻出塊，價格會等 keeper 做完才變動；沒有模擬出塊時間、網路壅塞造成的清算延遲。崩盤每步 1% 也比實際預言機更新粗。

## 待辦

- [ ] 換上成員 3 的 `Verifier.sol`（寫 adapter 實作 `IVerifier`），量 Groth16 驗證 Gas，和全掃描比較
- [ ] 評估鏈上維護 Poseidon2 `accountsRoot` 的方式、Gas 與快照綁定（成員 3 的待辦 §6）
- [ ] 定期稽核：開倉後、崩盤中途、崩盤後各一個 epoch
- [ ] 崩盤模擬：keeper 清算延遲（晚幾步才生效）時的影響
- [ ] 11/29 端到端整合的資料夾約定（成員 4）
- [ ] keeper 由誰負責
