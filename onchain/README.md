# onchain/：鏈上合約與整合（成員 5）

Foundry 合約、Anvil 模擬（客戶開倉、預言機價格變動、keeper 清算、固定間隔 ZK 稽核）、每期快照匯出與 Gas 量測（區塊鏈報告用）。

## 進度（對照分工文件的時程）

| 日期 | 工作 | 狀態 | 說明 |
|---|---|---|---|
| 11/24 | 在 Anvil 開倉 | ✅ 完成 | 1,024 個客戶各用自己的帳號陸續開倉，押金用 MockUSDC 真的轉帳 |
| 11/25–26 | `PerpMarket`、`AuditRegistry` 合約 | ✅ 完成 | `forge test` 55 個測試全部通過 |
| 11/27 | 用 gnark verifier 測 `submitAudit()` | ✅ 完成 | 從成員 3 的 circuit 匯出 `Verifier.sol`，41 期真證明都通過，假證明全部被擋（見「真的檢查員」）；Anvil 模擬仍用假證明 |
| 11/28 | 從 Anvil 匯出 `accounts.json` | ✅ 完成 | 2026-11-26 在 paslab36（RTX 4090、CUDA 12.6）實測：成員 1 的 GPU Merkle tree（`feature/merkle-tree` 81c201c）和成員 2 的 `gen_witness`（`main`）都能讀取；成員 1 的 GPU root、成員 2 `verify_witness.py --require-root` 重算的 root、我們 `poseidon2_root.py` 的 root 三方一致 |
| 11/29 | 鏈 → GPU → 鏈 | ✅ 11/30 完整實跑通過 | `run_real_epoch.py`：兩期 Anvil 快照經 GPU pipeline，真 proof 回鏈均為 Verified；空白 proof 與重放遭拒絕 |
| 11/30 | Gas 量測、崩盤模擬、稽核延遲 | 🟡 一半 | 全掃描 ✅（N = 2^4–2^16 實測）；稽核延遲 ✅（假證明，見下方）；Groth16 Gas ✅；三種做法的比較表 ✅（見「Gas」） |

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
                      │  ├GnarkVerifierAdapter → Verifier（gnark 匯出的真檢查員）
                      │  └MockVerifier│  假檢查員（Anvil 模擬用）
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
| `contracts/src/Verifier.sol` | gnark 從成員 3 的 circuit 自動匯出的 Groth16 檢查員（n = 1024，金鑰 `gnark/keys1024/`），不要手改 |
| `contracts/src/GnarkVerifierAdapter.sol` | 轉接頭：把 `IVerifier`（bytes 證明、回傳 bool）接到 gnark 的 `Verifier`（uint256[8]、驗不過就 revert） |
| `contracts/src/MockVerifier.sol` | 假 verifier（Anvil 模擬用，永遠通過） |
| `contracts/test/` | 單元測試、fuzz、Gas 量測；`Groth16.t.sol` 用真檢查員測 `submitAudit` |
| `contracts/test/fixtures/proofs_*.json` | 每期快照的真證明（`gnark prove` 產生） |
| `gnark/` | Go 工具：`setup` 產生金鑰並匯出 `Verifier.sol`，`prove` 替快照產生證明（circuit 照抄成員 3 的 `prover/audit/main.go`） |
| `contracts/script/Deploy.s.sol` | 部署全部合約、放資金池 |
| `contracts/script/Roles.sol` | 各角色的私鑰（從 Anvil 助記詞推出） |
| `scripts/run_mock_epoch.sh` | 一鍵啟動 Anvil、部署、跑 `simulate.py`（**假證明**，開發用；不是最後的 Demo） |
| `scripts/simulate.py` | 一個區塊一個區塊地模擬：預言機、keeper、開倉、固定間隔的快照與稽核 |
| `scripts/check_snapshot.py` | 依成員 3 的讀檔規則檢查快照，並用同一條公式重算健康（真證明接上前代替 prover） |
| `scripts/poseidon2_root.py` | 照 `interfaces/zk_interface.json` 算 Poseidon2 Merkle root（每次先用 test vector 自我檢查） |
| `results/epochs_normal.csv`、`results/epochs_skip.csv` | 每一期的摘要（區塊、時間、價格、帳戶數、root、清算數、結果） |
| `results/gas_scan.csv` | 鏈上全掃描 Gas 量測結果 |
| `results/gas_ops.csv` | 單筆操作的 Gas（liquidate、scanAll、commitSnapshot、submitAudit、verifyProof；Anvil 真交易收據） |
| `results/gas_compare.csv` | 合約自己算 vs keeper 鏈外算 vs keeper + ZK 的比較 |
| `scripts/measure_gas_ops.py` | 在 Anvil 上用真交易量單筆操作的 Gas → `results/gas_ops.csv` |
| `scripts/gas_compare.py` | 算三種做法的比較表 → `results/gas_compare.csv` |
| `epochs_normal/`、`epochs_skip/` | 每一期的 `accounts.json` 與 `liquidations.json`、全部清算紀錄（見「每期快照」） |

## 執行

### 真端到端：Anvil → GPU pipeline → Anvil（11/30 新增）

在 repo 根目錄執行：

```bash
python3 onchain/scripts/run_real_epoch.py --keys out/my-keys
```

這條流程使用**新啟動的本地 Anvil、真 GPU pipeline 與真 Groth16 verifier**，不使用 `MockVerifier`、空白 proof 或預存 proof。預設在鏈上開 8 個真實倉位（含多、空），匯出兩期快照；每期的電路容量為 1024，其餘位置依共用規格補零。需要全部位置都有真實倉位時，可加 `--accounts 1024`，開倉交易會較多。

前提：已依 [專案 README 的建置說明](../README.md) 建好 `build/pipeline/prepare_worker`、`out/pipeline_prover_gpu`、修補過的 `out/icicle-install`，並安裝 Go 1.24.4、Foundry、可供 `forge build --offline` 使用的 Solidity compiler。腳本會重建 CPU adapter，供 verifier 匯出與 proof 轉換；GPU worker 與 GPU preparation 使用現有建置。它會尋找 `$HOME/go-sdk/go/bin/go`，也可使用 PATH 上的 Go。預設使用 pipeline 的修補版 ICICLE，避免誤用舊環境的 `ICI_PREFIX`；其他安裝位置用 `--icicle-prefix` 指定。

`--keys` 必須是 pipeline 的完整金鑰目錄（`n.txt`、`circuit.bin`、`pk.bin`、`vk.bin`），其 n 須與 `--n` 相同。若沒有可重用的金鑰，省略 `--keys`，腳本會在此次輸出目錄產生一組；**只有這一次 Setup，其後 GPU prover 與 Solidity verifier 共用同一組 key**。不要拿只有 `vk.bin` 的 `onchain/gnark/keys1024/` 當作完整 key set。

流程：

1. 從 pipeline 的 `vk.bin` 匯出 `Verifier.sol`，在此次輸出目錄編譯合約，不覆蓋 repo 中既有的 verifier、測試 proof 或 key。
2. 啟動自己專用的 localhost Anvil，部署 `PerpMarket`、真 `Verifier`、`GnarkVerifierAdapter` 與 `AuditRegistry`。
3. 使用 Anvil unlocked accounts 真正 mint、approve、openPosition，再從固定區塊的鏈上 storage 匯出所有未平倉帳戶。保存區塊 hash；不從合成帳戶或現成快照冒充讀鏈。
4. 把快照交給現有 `pipeline/run.py --backend gpu`，執行 GPU Merkle、witness、proving 與鏈下 verify。
5. 用同一 `vk.bin` 再驗一次 proof，轉為 256-byte Solidity proof，檢查 price／block_number 與快照一致。
6. 真正送出 `commitSnapshot`、`submitAudit` 交易；檢查交易成功、`AuditVerified` event、快照內容與最終 `Verified` 狀態。另測空白 proof 與重放會被拒絕。

輸出位於新建的 `out/anvil-e2e-*/`，包括 snapshots、pipeline proof／witness、產生的 verifier、部署資料、calldata、交易 receipts 與 `summary.json`。**只有全部期數都成功回鏈驗證，才寫入 `status: PASS` 與 `onchain_verified_epochs`。**失敗時為非零退出碼並保存 `FAILED.json`，不會偷偷退回 CPU。腳本結束後只關閉自己啟動的 Anvil；既有節點不受影響。

此流程不改動下方的 `run_mock_epoch.sh`；後者仍是長時間 keeper／價格變動的 mock 模擬。真端到端目前示範健康快照的完整提交路徑，並未把 mock 模擬中的所有清算情境搬進新 runner。原有「root 由 sequencer 提交」的安全假設仍存在：合約不自行重算市場帳戶 root。

### 雙 4090 的公平配對比較

兩張卡存在不表示執行時都有使用；以 `summary.json` 的 `gpu_count`、`prover_workers` 為準。先前兩期 demo 使用的是 1 GPU／1 prover，不能拿它和成員 4 的 2 GPU／24 prover 結果直接比較。

以下設定對齊成員 4 的雙卡配置：兩張 GPU、每卡 12 個 provers、每個 prover 2 個 Go threads，共用固定 16 個邏輯 CPU。請在兩張卡空閒時執行：

```bash
CUDA_VISIBLE_DEVICES=0,1 python3 onchain/scripts/run_real_epoch.py \
  --compare --keys out/my-keys --gpus 0,1 \
  --provers-per-gpu 12 --prover-threads 2 --cpu-budget 16 \
  --queue-depth 48 --warmup 24 --epochs 48 --snapshot-count 4 --trials 3
```

同一個程序會建立 Anvil／快照一次，再初始化並暖機**同一個** GPU worker pool。每組依預先記錄的順序跑兩個 case：

- `pipeline-only`：成員 4 的原始 `Runtime.batch`，重新產生並驗證 48 張 proof。
- `with-chain`：完全相同的 `Runtime.batch`，也重新產生 48 張 proof，再轉換成 Solidity 格式、提交真交易並檢查 receipt／event／Verified 狀態。

共 3 組配對、288 張計時 proof，其中 144 張回鏈提交。兩邊的資料、key、GPU、prover pool、CPU affinity、queue、warmup 與同步設定相同；每組另檢查兩邊 witness bytes 完全一致。空白 proof／重放的負向測試在計時前做，不混入提交效能。

輸出：`comparison-protocol.json`、`comparison-blocks.json`、各 case 的 `case-timing.json`、逐期 proof／receipt，以及最後 `summary.json`。它會同時列出兩個 case 的 **pipeline 本身吞吐量**與**整個 case 吞吐量**，另外列回鏈耗時，避免把純 pipeline 與包含交易的工作混為一談。初始化、部署、快照匯出在共同前置時間另列。

這是本機同設定的 3 組描述性比較，不取代成員 4 的正式統計實驗。預設仍開 8 個真實倉位、其餘補零；兩個 case 使用相同資料，但與歷史正式數據的帳戶內容不同。當前實作先完成整批 proof 再逐張回鏈，不宣稱已將 proof 產生與鏈上提交重疊執行。

若兩張卡正在被使用，腳本會在部署之前停止並列出 PID、使用者、程式名稱、顯存與 `gpu-busy.json`；worker 啟動前再檢查一次。CUDA 探測子程序結束後最多重查一秒，以排除 NVML 暫留紀錄，不會忽略持續存在的工作，也不會自動終止程序。11/30 的首次配對嘗試因兩個 `VLLM::EngineCore` 佔用兩張卡而未開始；後續背景等待於 12/1 完成，三組結果全部 PASS。

同機同設定的中位數：純 pipeline 為 **19.54 epochs/s**；回鏈 case 的 pipeline 部分為 **18.62 epochs/s**，加上轉換與真交易提交後為 **6.40 epochs/s**。288 張計時 proof 通過鏈下驗證，其中 144 張全部回鏈成功。完整設定、各組時間與限制見 [雙卡配對報告](../results/e2e/20261201_matched_4090.md)。

要等卡釋出後在背景自動執行上述配置，在可存取 GPU 的主機終端執行：

```bash
bash onchain/scripts/queue_compare.sh
```

它以 `nohup` 啟動同一條比較指令，另加 `--wait-gpus`，每秒檢查一次，兩張卡的 compute processes 都消失後繼續。關閉終端仍會等待；啟動時印出 PID 與獨立的 `out/compare-queue.*.log` 路徑，用印出的 `tail -f` 指令查看。等待狀態寫入此次產物目錄的 `gpu-wait.json`。如需取消，對印出的排隊 PID 發送 `kill PID`，程式會清理自己啟動的子程序。

同一 repo 的檔案鎖避免重複排隊／執行，過程不終止其他人的工作。這是本機的空閒偵測，不是全實驗室的正式 GPU 預約系統，無法保留下一個時段；啟動 workers 前會再檢查是否有人先用。GPU 查詢失敗時直接報錯，不會把看不到 GPU 當成空閒。

### 整合驗證

已驗證新生成的真 proof、key 不一致的拒絕、公開輸入竄改的拒絕，以及真 Solidity verifier／adapter／registry 的 EVM 提交流程。另以 `out/my-run/epoch-000000.json` 的既存 GPU proof 和 `out/my-keys` 在 Foundry EVM 成功驗證並提交。

```bash
export PATH="$HOME/go-sdk/go/bin:$HOME/.foundry/bin:$PATH"
cd pipeline/prover
ZKLA_TEST_EVM=1 go test -v ./...
```

這些 EVM 測試可在沒有 GPU 或 RPC listener 的環境執行，但不是新 Anvil／GPU 執行的替代結果。11/30 隨後在 paslab36 實際完成兩期 GPU／Anvil 執行，結果保存在 `out/anvil-e2e-xirjdcea/`：兩期交易成功、`Verified` 狀態與 `AuditVerified` event 均通過檢查，事後獨立驗證兩張 proof 亦通過。時間拆解與成員 4 的比較見 [執行報告](../results/e2e/20261130_paslab36.md)。

### 原 mock 模擬

需要 [Foundry](https://getfoundry.sh)（forge 1.10.0）與 Python 3。

```bash
cd onchain/contracts
forge install foundry-rs/forge-std --no-git   # 第一次（lib/ 不進 git）
forge test                                    # 45 個測試（全掃描 Gas 只量到 2^12，約 1 秒）
cd ..
./scripts/run_mock_epoch.sh                   # 正常：每一期都 Verified，每期檔案寫到 epochs_normal/（約 10 秒）
SKIP_ID=auto ./scripts/run_mock_epoch.sh      # keeper 一直漏掉一個 → 他不健康的那幾期 Unhealthy，寫到 epochs_skip/
EPOCH_MS=2000 ./scripts/run_mock_epoch.sh     # 改成每 2 秒拍一次快照
KEEP_ANVIL=1 ./scripts/run_mock_epoch.sh      # 跑完不關鏈，可以用 cast 查鏈上資料（查完 pkill anvil）
python3 scripts/poseidon2_root.py epochs_normal/epoch_00041/accounts.json   # 算某一期快照的 Poseidon2 root
python3 scripts/check_snapshot.py epochs_normal/epoch_00041/accounts.json   # 依成員 3 的規則檢查格式與健康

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

## accounts.json 與 liquidations.json

`accounts.json` 格式依成員 3 的 `Guiedline.md` §3.1（讀檔程式 `zkc.Load`），可直接給 `go run ./audit file accounts.json`。

```json
{
  "version": 1,
  "block_number": 165,
  "price": "2700000000",
  "maintenance_margin_bps": 500,
  "decimals": { "collateral": 6, "size": 6, "price": 6 },
  "n": 1024,
  "accounts": [
    { "id": 0, "position_id": 0, "collateral": "...", "size": "...", "entry_price": "..." }
  ]
}
```

- `n` 固定 1024（circuit 大小），每一期都能用同一個 circuit 與 `Verifier.sol`；尾端由讀檔程式補零帳戶。
- `id` 等於陣列位置（0 起連號）；`position_id` 是鏈上 `PerpMarket` 的倉位編號（額外欄位，`zkc.Load` 會忽略）。已清算的倉位不放進快照，所以 `position_id` 會跳號。
- 大數字是十進位字串；`size` 帶號（正 = 多、負 = 空）。

`liquidations.json`（每期資料夾裡）與 `liquidations_all.json`（整段模擬）：每筆被清算的帳戶，記錄倉位內容（`collateral`、`size`、`entry_price`）、開倉與清算的區塊／時間戳記／模擬毫秒、清算價格、keeper、獎金、清算時的權益（`equity_at_liquidation`）、壞帳，以及它第一個消失的快照期數（`epoch`）。每期資料夾裡的只含「上一期到這一期之間」被清算的人，並多記 `from_block`、`to_block`。

健康公式（和 circuit 相同，§3.4）：
```
margin_scaled = (collateral·10^6 + size·(price − entry_price))·10000 − |size|·price·500 ≥ 0
```

## 模擬方式

預言機、keeper、ZK 稽核各自用自己的節奏：

| 角色 | 節奏 | 做什麼 |
|---|---|---|
| 預言機 | 每個區塊（0.25 秒，類似 Layer 2） | 更新價格，一秒 4 次 |
| keeper | 每個區塊 | 在鏈下用新價格算，該清算就送清算交易，緊跟在價格更新後面 |
| 客戶 | 開倉階段每個區塊 | 隨機 5–12 個客戶開倉 |
| ZK 稽核 | 每 1 秒（4 個區塊） | 拍快照 → sequencer 登記 root → 稽核員交證明；有人不健康就交不出證明，3 秒（12 個區塊）後標記 Unhealthy |

每個區塊裡的交易順序用手續費高低控制：預言機 → keeper → 新客戶開倉 → 稽核交易。鏈上時間戳記只到整數秒，同一秒的 4 個區塊共用同一個時間戳記；模擬內部用毫秒計時。

快照間隔的依據：用成員 3 的 prover（`feature/prover` bfbb5fb）在 paslab36 的 RTX 4090 上，對我們的鏈上快照（1,024 個帳戶）產生真證明並驗證通過：

| | 時間 |
|---|---|
| GPU 證明，`CUDA_LAUNCH_BLOCKING=1`（穩定） | 第 1 次 0.57 秒；之後 0.27–0.31 秒 |
| GPU 證明，不加（較快） | 第 1 次 0.54 秒；之後 0.23–0.27 秒 |
| CPU 證明 | 約 0.60 秒 |
| circuit 編譯 + setup（一次性） | 約 5 秒 |

證明約 0.3 秒，所以每 1 秒拍一次跟得上；前提是 prover 一直開著、重用金鑰（每期重開要多約 5 秒的編譯）。模擬裡證明延遲設 0.3 秒（2 個區塊）。

假的部分（換成真的之後才是正式 Demo）：

| 項目 | 現在 | 之後換成 |
|---|---|---|
| 證明 | 快照全部健康就交空白 proof | 成員 3／4 的 GPU Groth16 證明 |
| 檢查員 | `MockVerifier`（永遠通過） | `GnarkVerifierAdapter` + `Verifier`（已做好並測過，見下一節） |

## 真的檢查員（gnark Verifier）

`gnark/main.go` 用成員 3 的 circuit（照抄 `prover/audit/main.go` bfbb5fb；他的 circuit 在 `package main`，沒辦法 import）：

```
cd gnark && go build -o gnarktool .                          # 需要 repo 根目錄的 prover/（go.mod 的 replace）
./gnarktool setup <keydir> 1024                              # 產生 pk.bin、vk.bin、Verifier.sol（只做一次）
./gnarktool prove <keydir> out.json epochs_normal/epoch_*/accounts.json   # GPU=1 用 ICICLE
```

- **金鑰只能有一組**：setup 用了隨機數，每跑一次金鑰和 `Verifier.sol` 都不同。鏈上的 `Verifier.sol` 只認得同一組 `pk.bin` 產生的證明。這組的 `vk.bin` 在 `gnark/keys1024/`；`pk.bin` 282 MB 不進 git，放在 paslab36 `/mnt/data1/s990123/zk_test/keys1024/`。正式整合時成員 3／4 的 prover 要用這組 `pk.bin`，或由他們重新 setup 再交出新的 `Verifier.sol`。
- circuit：n = 1024，750,537 條限制式；編譯 5.2 秒、setup 7.3 秒；證明 256 bytes（8 個 uint256），沒有 commitment。
- 證明（paslab36 CPU）：每期約 0.58 秒。正常版本 41 期全部產生得出；漏報版本只有第 1–31 期產生得出，第 32–41 期（有人不健康）產生不出，和模擬的 Unhealthy 期數一致。

`Groth16.t.sol`（11 個測試全部通過）：

| 測試 | 結果 |
|---|---|
| 正常版本 41 期的真證明 | 全部 Verified |
| 漏報版本第 1–31 期的真證明 | 全部 Verified |
| 之前模擬交的 256 個 0 | 拒絕 |
| 證明改 1 個 bit | 拒絕 |
| 真證明，但登記的價格、root 或區塊差 1 | 拒絕 |
| 第 33 期登記，交第 1 期的證明 | 拒絕 |
| 長度不是 256 bytes | 拒絕 |
| 同一期交兩次 | 第二次拒絕 |

## 結果（paslab36，2026-11-27）

條件：1,024 個客戶（押金 100–10,000 USDC、槓桿 2–15 倍、多空隨機、SEED=42）；開倉階段價格每個區塊隨機變動 ±0.1%，限制在 3000 ± 2%；開完後崩盤，每個區塊跌 0.25%，跌到 2700（每步跌幅遠小於維持保證金 5%，keeper 每步都清算就不會有人虧到負的）。

| 情境 | 模擬時間 | 快照期數 | 崩盤期間清算 | 最後快照帳戶 | keeper 獎金 | 壞帳 | 結果 |
|---|---|---|---|---|---|---|---|
| 正常 | 開倉 30.5 秒 + 崩盤 9.8 秒（168 個區塊） | 41 | 329 | 695 | 168,881.00 USDC | 0 | 41 期全部 Verified |
| keeper 一直漏掉 position 206 | 179 個區塊 | 41 | 328 | 696 | 168,536.20 USDC | 0（潛在壞帳 2,002.24 USDC） | Verified 31、Unhealthy 10 |

- **稽核延遲**：position 206 在 30.75 秒（區塊 127）變成該清算，31.25 秒的快照（第 32 期）就拍到，區塊 143 標記 Unhealthy，**從該清算到被標記 16 個區塊 ≈ 4 秒**（快照間隔 1 秒 + 證明期限 3 秒）。之後第 32–41 期都是 Unhealthy。
- 漏報版本的帳面壞帳是 0，但被漏掉的人已經虧超過押金（潛在壞帳 2,002 USDC）：合約看不出來，ZK 稽核看得出來。
- 快照 root 由 `poseidon2_root.py` 計算；曾用同一份規格與成員 1 的 GPU Merkle tree、成員 2 的 `verify_witness.py`、成員 3 的 prover 比對，四方一致。

**開倉速度（paslab36，Threadripper PRO 7965WX）**：1,024 個客戶開完約 6.3 秒（實際時間，包含期間每秒一次的快照與 root 計算）；整個模擬（發錢、開倉、崩盤、收尾）約 8 秒。開倉是 Anvil 處理交易，只用 CPU，跟 GPU 無關。

## 每期快照

`epochs_normal/`、`epochs_skip/` 各 41 期、約 3.3 MB，給組員一期一期跑 ZK：

```
epochs_normal/
  epochs.csv                      每一期的索引
  epoch_00001/accounts.json       第 1 期的快照
  epoch_00001/liquidations.json   上一期到這一期之間被清算的人
  ...
  epoch_00041/                    最後一期
  liquidations_all.json           整段模擬全部被清算的帳戶（正常版本 329 筆）
```

要重新產生就跑 `run_mock_epoch.sh`（同樣的 SEED 每次結果相同，只有區塊時間戳記會不同）。

## Gas

### 比較：合約自己算 vs keeper 鏈外算 vs keeper + ZK

```
python3 scripts/measure_gas_ops.py   # Anvil 真交易量單筆操作 → results/gas_ops.csv
python3 scripts/gas_compare.py       # 算比較表 → results/gas_compare.csv
```

三種做法（Gas 都是**整筆交易**：執行 Gas + 21,000 基本費 + calldata，也就是實際要付的）：

| 做法 | 誰找該清算的人 | 鏈上要付什麼 |
|---|---|---|
| 合約自己算 | 合約：每次價格更新都把所有倉位掃一遍 | `scanAll` + 找到的人在同一筆交易裡清算 |
| keeper 鏈外算 | keeper 在自己電腦上算（免費） | 只有清算交易，每人一筆 `liquidate` |
| keeper + ZK | 同上，再由 ZK 每期稽核 keeper 有沒有漏 | 清算交易 + 每期 `commitSnapshot` + `submitAudit` |

單筆操作（`results/gas_ops.csv`）：

| 操作 | 整筆交易 | 執行 Gas |
|---|---|---|
| `liquidate`（一般：有獎金、keeper 已有餘額） | 67,626 | 46,422 |
| `liquidate`（keeper 第一次領獎金） | 84,714 | 63,522 |
| `liquidate`（虧超過押金：沒有獎金、記壞帳） | 52,416 | 31,212 |
| `scanAll`（沒有倉位） | 29,015 | 7,951 |
| `scanAll` 每多一個未平倉／已平倉倉位 | — | +7,168／+2,488 |
| `commitSnapshot` | 137,092 | 115,060 |
| `submitAudit`（真證明） | 256,376 | 230,796 |
| gnark `Verifier.verifyProof`（直接呼叫） | 227,566 | 201,578 |

**表一：一次價格更新，其中 3 人要清算**

| 倉位數 N | 合約自己算 | keeper 鏈外算 | 省幾倍 | 合約自己算塞得進一個區塊（30M）嗎 |
|---|---|---|---|---|
| 16 | 282,969 | 202,878 | 1 倍 | 可以 |
| 256 | 2,003,289 | 202,878 | 10 倍 | 可以 |
| 1,024 | 7,508,313 | 202,878 | 37 倍 | 可以 |
| 4,096 | 29,528,409 | 202,878 | 146 倍 | 勉強可以 |
| 16,384 | 117,608,793 | 202,878 | 580 倍 | 不行（要 4 個區塊） |
| 65,536 | 469,930,329 | 202,878 | 2,316 倍 | 不行（要 16 個區塊） |

**表二：每 1 秒（4 次價格更新、1 期 ZK），市場平靜沒人要清算**

| 倉位數 N | 合約自己算 | keeper 鏈外算 | keeper + ZK |
|---|---|---|---|
| 16 | 574,812 | 0 | 393,468 |
| 256 | 7,456,092 | 0 | 393,468 |
| 1,024 | 29,476,188 | 0 | 393,468 |
| 4,096 | 117,556,572 | 0 | 393,468 |
| 16,384 | 469,878,108 | 0 | 393,468 |
| 65,536 | 1,879,164,252 | 0 | 393,468 |

**表三：整段正常模擬**（`epochs_normal/` 實際資料逐區塊重算：163 個區塊 ≈ 41 秒、最多 1,024 個倉位、329 人被清算、41 期 ZK）

| 做法 | 總 Gas | 單一區塊最多 | 相對 keeper + ZK |
|---|---|---|---|
| 合約自己算 | 740,028,851 | 8,426,259 | 19.3 倍 |
| keeper 鏈外算 | 22,248,954 | — | 0.6 倍 |
| keeper + ZK | 38,381,142 | 1,962,994 | 1.0 倍 |

- 合約自己算的成本跟**倉位總數**成正比，而且每次價格更新都要付；keeper 的成本只跟**清算人數**有關，沒人要清算就是 0。
- ZK 稽核每期固定 393,468，跟 N 無關。N ≥ 10 時，keeper + ZK 每秒的成本就比合約自己算低；N = 65,536 時低約 4,800 倍。
- 合約自己算在 N 約 4,180 以上，一次掃描就塞不進一個 30M 的區塊，不是貴不貴的問題，是做不到。
- 整段模擬裡，加上 ZK 後的總 Gas 是只有 keeper 的約 1.7 倍，換來每秒一次「keeper 沒有漏人」的數學保證；仍只有合約自己算的約 1/19。
- 模型：`scanAll` = 29,015 + 7,168 × 未平倉 + 2,488 × 已平倉（已清算的倉位 `scanAll` 也要讀一次）；合約自己算時清算在同一筆交易裡，只加 `liquidate` 的執行 Gas。還開著的倉位沒有記開倉區塊，用它第一次出現的快照區塊代替，會讓「合約自己算」略為低估。
- 30M 是以太坊主網的區塊上限；L2 的上限不同。Gas 價格另計，這裡只比 Gas 數量。
- 量測方法：每個操作都是 Anvil 上一筆獨立交易，從收據的 `gasUsed` 扣掉 21,000 和 calldata 得到執行 Gas。之前在 Foundry 測試裡用 `gasleft()` 量，會把測試合約自己的呼叫開銷算進去，寫入資料的操作約多算 2.4–2.7 萬（例如 `submitAudit` 量成 257,548），已改用真交易收據；`submitAudit` 整筆 256,376 和成員 3 在 GPU 端到端流程量到的一致。

### 鏈上全掃描隨 N 的變化（執行 Gas）

`scanAll()`，N = 2^4–2^16 全部實測（`results/gas_scan.csv`，全部是未平倉倉位）：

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
- 量測方法：Foundry 測試中以 `gasleft()` 差值量測，量測前 `vm.cool()` 把 storage 設為冷狀態，模擬新交易第一次讀取。每帳戶 7,169 和 Anvil 真交易量到的 7,168 一致（`scanAll` 不寫資料，測試的額外開銷只有約 3,000）。

## 限制

- 長時間的 keeper／價格模擬（`run_mock_epoch.sh`）還是接 MockVerifier、交空白 proof，稽核延遲裡的「證明時間」用實測的 0.3 秒代入。真證明回鏈由 `run_real_epoch.py` 完成，但只有 8 個健康倉位，沒有清算與 Unhealthy 的情境；`Groth16.t.sol` 則用每期快照（含漏報版本）的真證明測過。
- `gnark/main.go` 的 circuit 是照抄的，成員 3 改 circuit 時要跟著改並重新 setup。
- 證明的點不在曲線上時，BN254 precompile 會吃掉轉給它的全部 Gas（`GnarkVerifierAdapter` 仍回傳 false、交易 revert），交壞證明的人自己付這筆 Gas。
- root 由 sequencer 提交，合約不檢查它是否符合鏈上真實帳戶；`position_id` 也不在 root 承諾內。
- `poseidon2_root.py` 是 CPU 參考版，成員 1 的 GPU Merkle tree 接上後改用它的輸出。
- 預言機是可手動改價的 MockOracle；單一資產、簡單 margin 公式；清算後剩餘押金全部留在市場（沒有保險基金、沒有部分清算）。
- keeper 緊跟在價格更新後面、每個區塊都清算，沒有模擬網路壅塞造成的清算延遲。
- 每個區塊都更新價格，比真實預言機（價格變動超過一定幅度才更新）更密。

## 待辦

- [ ] Anvil 模擬改交真證明（每期呼叫 `gnarktool prove`，部署時接 `GnarkVerifierAdapter`）
- [ ] 和成員 3 約定金鑰由誰產生、circuit 搬到 `zkc` 套件共用（避免照抄的 circuit 不同步）
- [ ] 評估鏈上維護 Poseidon2 `accountsRoot` 的方式、Gas 與快照綁定（成員 3 的待辦 §6）
- [ ] 崩盤模擬：keeper 清算延遲（晚幾個區塊才生效）時的影響
- [ ] 11/29 端到端整合的資料夾約定（成員 4）
- [ ] keeper 由誰負責
