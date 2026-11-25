# onchain/：鏈上合約與整合（成員 5）

Foundry 合約、Anvil 開倉、keeper、快照匯出、稽核流程與 Gas 量測（區塊鏈報告用）。

## 進度（對照分工文件的時程）

| 日期 | 工作 | 狀態 | 說明 |
|---|---|---|---|
| 11/24 | 在 Anvil 開倉 | ✅ 完成 | 開 1,024 個帳戶 |
| 11/25–26 | `PerpMarket`、`AuditRegistry` 合約 | ✅ 完成 | `forge test` 30 個測試全部通過 |
| 11/27 | 用 gnark verifier 測 `submitAudit()` | ❌ 還沒做 | 目前接的是 `MockVerifier`（假的檢查員） |
| 11/28 | 從 Anvil 匯出 `accounts.json` | 🟡 大致完成 | 格式已照成員 3 定案的規則（成員 6 的範例也是這個格式）；還沒讓成員 1、2 實際讀過 |
| 11/29 | 鏈 → GPU → 鏈 | ❌ 等成員 4 | |
| 11/30 | Gas 量測、崩盤模擬 | 🟡 一半 | 全掃描 ✅（N = 2^4–2^16 實測）；Groth16 ❌；崩盤模擬 ❌ |

## 檔案

| 路徑 | 內容 |
|---|---|
| `contracts/src/PerpMarket.sol` | 單一資產永續合約：`openPosition`、`isLiquidatable`、`liquidate`、`scanAll`（Gas 對照組） |
| `contracts/src/AuditRegistry.sol` | `commitSnapshot`（只有 sequencer）、`submitAudit`（防重放、deadline）、`markUnhealthy` |
| `contracts/src/MockOracle.sol` | 可手動改價的預言機（模擬崩盤） |
| `contracts/src/IVerifier.sol` | verifier 介面，公開輸入順序 `[root, price, block_number]` |
| `contracts/src/MockVerifier.sol` | 假 verifier（開發期，等成員 3 的 `Verifier.sol`） |
| `contracts/test/` | 單元測試、fuzz、Gas 量測 |
| `contracts/script/` | 部署、開倉、keeper、匯出快照、稽核 |
| `scripts/run_mock_epoch.sh` | 一鍵在 Anvil 跑完整個 epoch（**假證明**，開發用；不是最後的 Demo） |
| `scripts/check_snapshot.py` | 依成員 3 的讀檔規則檢查快照，並用同一條公式重算健康（真證明接上前代替 prover） |
| `snapshot/accounts.json` | Anvil 匯出的快照（845 個帳戶，n = 1024），給成員 1、2、3 |
| `results/gas_scan.csv` | 鏈上全掃描 Gas 量測結果 |

## 執行

需要 [Foundry](https://getfoundry.sh)（forge 1.10.0）與 Python 3。

```bash
cd onchain/contracts
forge install foundry-rs/forge-std --no-git   # 第一次（lib/ 不進 git）
forge test                                    # 30 個測試（全掃描 Gas 只量到 2^12，約 1 秒）
cd ..
./scripts/run_mock_epoch.sh                   # 正常 epoch → Verified，更新 snapshot/accounts.json
SKIP_ID=auto ./scripts/run_mock_epoch.sh      # keeper 故意漏一個 → Unhealthy（不覆蓋 snapshot/）

# 完整 Gas 量測（全掃描 2^4–2^16，約 11 分鐘）
cd contracts && SCAN_MAX_K=16 forge test --match-contract GasBench -vv && cp data/gas_scan.csv ../results/
```

## accounts.json

格式依成員 3 的 `Guiedline.md` §3.1（讀檔程式 `zkc.Load`），可直接給 `go run ./audit file accounts.json`。

```json
{
  "version": 1,
  "block_number": 60,
  "price": "2700000000",
  "maintenance_margin_bps": 500,
  "decimals": { "collateral": 6, "size": 6, "price": 6 },
  "n": 1024,
  "accounts": [
    { "id": 0, "position_id": 1, "collateral": "9690000000", "size": "19781565", "entry_price": "2939100000" }
  ]
}
```

- `id` 等於陣列位置（0 起連號）；`n` 是 ≥ 帳戶數的最小 2 的冪，尾端由讀檔程式補零帳戶。
- `position_id` 是鏈上 `PerpMarket` 的倉位編號（額外欄位，`zkc.Load` 會忽略）。已清算的倉位不放進快照，所以 `position_id` 會跳號。
- 大數字是十進位字串；`size` 帶號（正 = 多、負 = 空）。
- 每次跑 `block_number` 可能略有不同（Anvil 打包交易進區塊的方式不固定），帳戶內容相同。

健康公式（和 circuit 相同，§3.4）：
```
margin_scaled = (collateral·10^6 + size·(price − entry_price))·10000 − |size|·price·500 ≥ 0
```

## Mock epoch 條件與結果

`run_mock_epoch.sh` 的鏈上流程是真的（部署、開倉、清算、匯出、`commitSnapshot`、`submitAudit`／`markUnhealthy`），但下列三項是假的，換成真的之後才是正式 Demo：

| 項目 | 現在 | 之後換成 |
|---|---|---|
| 證明 | `check_snapshot.py` 判斷全部健康就交空白 proof | 成員 3／4 的 GPU Groth16 證明 |
| 檢查員 | `MockVerifier`（永遠通過） | 成員 3 的 `Verifier.sol` |
| root | sha256 取模的佔位值 | 成員 1 的 Poseidon2 Merkle root |


1024 個倉位（押金 100–10,000 USD、槓桿 2–15 倍、多空隨機、SEED=42）；開倉期間每 8 個倉位價格隨機走一步（±3%，限制 2500–3500，實際開倉價 2,535–3,070）；開完回到 3000，再崩盤到 2700；deadline 20 blocks。

| 情境 | 該清算 | 已清算 | 快照帳戶 | 結果 |
|---|---|---|---|---|
| 正常 | 179 | 179 | 845 | Verified |
| keeper 漏一個 | 179 | 178 | 846 | Unhealthy |

## Gas（執行 Gas，不含 21,000 基本費與 calldata）

鏈上全掃描 `scanAll()`，N = 2^4–2^16 全部實測（`results/gas_scan.csv`）：

| N | Gas | 每帳戶 |
|---|---|---|
| 16 | 125,582 | 7,848 |
| 256 | 1,845,869 | 7,210 |
| 1,024 | 7,347,591 | 7,175 |
| 4,096 | 29,376,094 | 7,171 |
| 16,384 | 117,472,159 | 7,169 |
| 65,536 | 469,870,043 | 7,169 |

- 全掃描每帳戶約 7,170 Gas，完全線性；30M gas 的區塊最多掃約 4,180 個帳戶，N = 2^16 約需 16 個區塊。
- N > 約 4,180 時，一次 `scanAll` 在真實鏈上無法用一筆交易完成；表中數字是在測試環境把 gas 上限調高（`foundry.toml` 的 `gas_limit = "max"`）量出的執行 Gas。
- 量測方法：Foundry 測試中以 `gasleft()` 差值量測，量測前 `vm.cool()` 把 storage 設為冷狀態，模擬新交易第一次讀取。

## 限制

- 還沒有 Groth16 verifier 的實測 Gas；目前 `AuditRegistry` 接的是 MockVerifier。
- `commitSnapshot` 的 root 目前是佔位值（sha256 取模），不是 Poseidon2 Merkle root。
- 證明暫時由 `check_snapshot.py` 代替。
- root 由 sequencer 提交，合約不檢查它是否符合鏈上真實帳戶；`position_id` 也不在 root 承諾內。
- 抵押品只記帳、不搬代幣；所有倉位由同一個 Anvil 測試帳號開。

## 待辦

- [ ] 換上成員 3 的 `Verifier.sol`（寫 adapter 實作 `IVerifier`），量 Groth16 驗證 Gas，和全掃描比較
- [ ] 用 Poseidon2 算真 root（照 `interfaces/zk_interface.json` 的 test vector 對答案），取代佔位 root
- [ ] 評估鏈上維護 Poseidon2 `accountsRoot` 的方式、Gas 與快照綁定（成員 3 的待辦 §6）
- [ ] 11/29 端到端整合的資料夾約定（成員 4）
- [ ] keeper 由誰負責
