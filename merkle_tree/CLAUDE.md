# CLAUDE.md — 成員 1：GPU Merkle tree 模組

這份文件給 Claude Code 讀。它說明我（成員 1）在專題裡負責什麼、規格是什麼、要怎麼幫我。

## 1. 專題背景

專題名稱：**GPU 加速 ZK 清算完整性稽核**（平行程式 PP 期末專題，同時是區塊鏈課的專題）。

一句話：用 GPU 加速零知識證明，讓 DeFi 永續合約協定能定期證明「沒有任何該清算的帳戶被漏掉」。

每個 epoch 的流程：

1. 鏈上（Anvil 測試鏈）的帳戶狀態匯出成 `accounts.json`。
2. **成員 1（我）**：在 GPU 上從全部帳戶建出 Poseidon2 Merkle tree，輸出 `root`。
3. 成員 2：在 GPU 上算每個帳戶的 margin，輸出 `witness.bin`。
4. 成員 3：用 gnark + ICICLE 產生 Groth16 證明。circuit 會在證明裡用同樣的帳戶資料重算 root，並檢查每個帳戶都健康。
5. 成員 5：鏈上合約 `submitAudit()` 驗證證明。
6. 成員 4 把 1、2、3 排進雙 GPU 流水線（GPU0 跑 epoch t 的 Merkle 和 witness，GPU1 同時跑 epoch t−1 的證明）。
7. 成員 6 寫 CPU baseline（OpenMP + AVX-512），拿來跟我的 GPU 版比加速比，並做 profiling。

**root 的意義**：它是全部帳戶的「封條」。任何一個帳戶改了，root 就會變。circuit 靠它確認證明用的是真實的鏈上資料。所以 **我的 root 必須和 circuit、Python 參考實作算出的 root 位元完全一致**。

## 2. 我的任務

做一個 **又對又快** 的 GPU Merkle tree，以 C 介面 `build_merkle()` 交給成員 4 接進流水線，並量出相對 CPU 的加速比。

| 日期 | 工作 | 完成標準 |
|---|---|---|
| 11/25–26 | BN254 有限體運算、GPU 版 Poseidon2、葉節點 kernel、逐層建樹（基本版）、C 介面 | 每一層節點和 root 都和 `interfaces/zk_interface.json` 的 test vector 一致 |
| 11/27–28 | shared memory 子樹融合、減少層間同步、benchmark 程式 | 有優化前後的時間 |
| 11/29 | 成員 4 把我的函式接進端到端程式 | 完整跑完一個 epoch |
| 11/30 | 在 Nano 5 的 H100 上量 N = 2^10 到 2^16；在實驗室不同世代 GPU 上跑同一個 kernel | Merkle 加速比數據（CSV） |
| 12/1–3 | 論文：Related Work（我主筆）、Methodology 我的模組段落、交出 Merkle 加速比的圖 | 投稿截止 12/4 23:59 |
| 12/18 | camera-ready：我模組的 build 和 run script、README | — |

**不是我的工作**（不要幫我寫，除非我要求）：Python 參考實作、合成帳戶產生器、test vector、CPU 版 Merkle（都是成員 6）；witness（成員 2）；gnark circuit 與 ICICLE 的 MSM/NTT（成員 3）；流水線（成員 4）；合約（成員 5）。

## 3. 規格

> **規格的唯一來源是 repo 裡組員已經寫好的共用檔案**，不是這份文件：
> - `interfaces/zk_interface.json`：雜湊、葉節點編碼、樹的結構、round constants、test vector。
> - `example.json`（repo 根目錄）：`accounts.json` 的共用格式範例。
>
> 這一節只是摘要。如果和上面兩個檔案有出入，**以共用檔案為準**，並提醒我更新這份文件。
> 共用檔案不要改；要改的話先告訴我，由我在群組通知相關的人。
> （早期提案的 circomlib Poseidon t=3/t=5、`p − |size|` 編碼都**已不採用**。）

### 3.1 雜湊：Poseidon2（和成員 3、6 共用，三邊必須完全一致）
- 有限體：BN254 scalar field，p = `0x30644e72e131a029b85045b68181585d2833e84879b9709143e1f593f0000001`。
- Poseidon2，width 2，S-box x^5，6 個 full round（前 3 後 3）+ 50 個 partial round，共 56 輪。
- Permutation：
  1. 一開始先對輸入乘一次 M_E。
  2. 第 0–2 輪是 full round：兩個元素都加 round key → 兩個都做 S-box → 乘 M_E。
  3. 第 3–52 輪是 partial round：只有元素 0 加 round key → 只有元素 0 做 S-box → 乘 M_I。
  4. 第 53–55 輪是 full round（同第 2 點）。
- M_E = `[[2,1],[1,2]]`，M_I = `[[2,1],[1,3]]`（只需要加法，不需要乘法）。
- `Compress(left, right)`：`x = Permutation([left, right])`；輸出 `x[1] + right (mod p)`。
- Round keys 在 `zk_interface.json` 的 `params.round_keys`：full round 每輪 2 個，partial round 每輪 1 個。**用腳本從 json 產生 C header，不要手抄。**
- 驗證：`permutation_vectors`、`compress_vectors` 各 2 組。

### 3.2 樹的結構
- `pack = collateral | size_abs<<64 | entry_price<<128 | id<<192 | is_short<<208`（全部是無號整數，低位在前）。pack 是一個 < 2^209 的整數，一定小於 p，直接當有限體元素用。
- 葉節點：`leaf = Compress(pack, 0)`。
- 內部節點：`node = Compress(left, right)`。
- 二元樹；葉節點依 `id` 從 0 到 n−1 排列，n 一定是 2 的次方。
- **補空葉**：`accounts` 陣列可以比 `n` 短（`example.json` 中 n = 1024 但只列 2 個帳戶）。缺的帳戶是**零帳戶，但 id = 索引值**，所以每個空葉的雜湊都不同。
- 驗證：`account_vectors` 有 N = 2 和 N = 4 兩組，包含每個帳戶的 `pack`、`leaf`、每一層的 `levels` 與 `root`。

### 3.3 `accounts.json` 格式（以 `example.json` 為準）

```json
{
  "version": 1,
  "block_number": 123,
  "price": "2000000000",
  "maintenance_margin_bps": 500,
  "decimals": { "collateral": 6, "size": 6, "price": 6 },
  "n": 1024,
  "accounts": [
    { "id": 0, "collateral": "500000000", "size": "1500000",  "entry_price": "1950000000" },
    { "id": 1, "collateral": "200000000", "size": "-800000",  "entry_price": "2010000000" }
  ]
}
```

- 金額是放大 10^6 倍後的**整數字串**，不用浮點數。
- `size` 是有號整數，負數代表空單。進 pack 時拆成 `is_short = (size < 0)` 和 `size_abs = |size|`。
- 範圍限制：collateral、|size|、entry_price、price < 2^64；id < 2^16；decimals 都是 6；bps = 500。
- Merkle tree 只用到 `n` 和每個帳戶的 `id`、`collateral`、`size`、`entry_price`；`price`、`block_number` 是 circuit 的 public input，我的模組不用。

### 3.4 `Account` struct（依照 `example.json` 的帳戶欄位）

```c
// 一個帳戶 = example.json 的一筆 account。32 bytes，GPU 讀取時可以 coalesce。
typedef struct {
  uint64_t collateral;   // "collateral"
  uint64_t size_abs;     // |"size"|
  uint64_t entry_price;  // "entry_price"
  uint32_t id;           // "id"（< 2^16）
  uint32_t is_short;     // "size" < 0 ? 1 : 0
} Account;
```

- `size` 拆成 `size_abs` + `is_short`，而不是存成 `int64_t`。原因是規格允許 |size| 到 2^64 − 1，`int64_t` 放不下；而且 pack 本來就要這兩個欄位。
- 補空葉在 host 端（`io.cpp`）做：交給 GPU 的陣列一定剛好有 `n` 筆。
- **待確認**：成員 2 的 witness kernel 也讀帳戶陣列，最好兩邊共用同一個 `Account` 定義（放在 `interfaces/` 底下的共用 header）。在確認之前，這個 struct 只定義在 `include/merkle.h` 一個地方。

### 3.5 有限體元素的表示（交接介面）
- 一個元素 `Fr` = 4 個 `uint64_t`，little-endian limb 順序（`limb[0]` 是最低位）。
- **模組之間交接一律用標準形式（非 Montgomery）**。kernel 內部可以用 Montgomery 形式或其他 limb 表示（例如 8 × 32-bit），但進出時要轉換。
- 文字格式（JSON、test vector）中的元素是 64 個十六進位字元的 big-endian 字串（`zk_interface.json` 裡**沒有** `0x` 前綴；解析時兩種都要接受）。

### 3.6 `build_merkle()` 介面（給成員 4 和 6）— 提案

```c
// 呼叫端配置記憶體；函式只把工作排進 stream，不自行同步、不自行 malloc
int build_merkle(const Account* d_accounts, uint32_t n,   // 剛好 n 筆（已補空葉）
                 Fr* d_tree,             // 2n−1 個節點，按層攤平：先 n 個葉節點，再 n/2 個……最後是 root
                 cudaStream_t stream);   // 回傳 0 = 成功，其他 = 錯誤碼
```

- 另外提供 host 版包裝，給成員 6 測試比較（已實作，見 `include/merkle.h`）：
  ```c
  // 同步；自己配置、釋放 GPU 記憶體；會先在 host 檢查 id == 索引、is_short 為 0 或 1
  int build_merkle_host(const Account* h_accounts, uint32_t n, Fr* h_root,
                        Fr* h_tree);   // h_tree 可為 NULL（只要 root）
  ```
- n 的限制：2 的次方，1 ≤ n ≤ `MERKLE_MAX_N` = 2^16（因為 id < 2^16）。
- 錯誤碼：`MERKLE_OK` = 0、`MERKLE_ERR_IO`、`MERKLE_ERR_PARSE`、`MERKLE_ERR_INVALID`、`MERKLE_ERR_ALLOC`、`MERKLE_ERR_CUDA`。
- 讀檔：`merkle_load_accounts(path, ...)`／`merkle_parse_accounts(json, len, ...)` 回傳剛好 n 筆、已補空葉的 `Account` 陣列（用 `free()` 釋放）。帳戶依 `id` 放進第 `id` 格，所以順序不限、可跳號；id 重複或 ≥ n 是錯誤。
- **待確認**：成員 3 的 circuit 或成員 5 的合約是否需要 Merkle 路徑。需要的話再加取路徑的函式。
- **待確認**：成員 4 是否同意這個介面。
- `build_merkle()` **不可依賴 ICICLE**，必須能獨立編譯。

## 4. Repo 結構（我的模組）

目錄是 `merkle_tree/`。頂層 `CMakeLists.txt` 已經接上 `add_subdirectory(merkle_tree)`。頂層檔案是共用的：**只能改我自己那一行**，其他部分要改先問我。

頂層目前無法 configure，因為它有 `add_subdirectory(witness)`，但 repo 裡還沒有 `witness/`（成員 2 的）。在那之前，用單獨 build 開發和測試（只編本機 GPU 的架構）：

```bash
source env.sh
cmake -S merkle_tree -B build-merkle && cmake --build build-merkle -j && ctest --test-dir build-merkle
```

```
merkle_tree/
├── include/
│   ├── fr.cuh            BN254 有限體：8 × 32-bit limb；加、減、CIOS Montgomery 乘法、形式轉換（__host__ __device__）
│   ├── poseidon2.cuh     poseidon2_permute()、poseidon2_compress()（Montgomery 形式），round keys 放 __constant__ memory
│   ├── pack.cuh          account_pack()：Account → pack（標準形式）
│   └── merkle.h          對外 C 介面：Account、Fr、錯誤碼、build_merkle()、build_merkle_host()、讀檔函式
├── params/
│   └── poseidon2_bn254_w2.h   由 scripts/gen_params.py 從 interfaces/zk_interface.json 產生（標準形式 + Montgomery 形式），不要手改；ctest 會檢查是否過期
├── src/
│   ├── io.cpp            自己寫的小 JSON 解析器；讀 accounts.json → Account 陣列（含補空葉）；字串整數 → uint64（不經過浮點數）
│   ├── merkle_internal.h 模組內部宣告（各版本的 launch 函式、MerkleOptions、build_merkle_with），不是公開介面
│   ├── merkle_naive.cu   基本版：葉節點 kernel + 每層 launch 一次；也含 CUDA Graph 對照組（merkle_naive_graph_create）
│   ├── merkle_fused.cu   優化版：每個 block 在 shared memory 建完一棵子樹
│   └── merkle_api.cu     build_merkle()（預設 fused、tile 256）、build_merkle_with()（選版本，給 ablation）、build_merkle_host()
├── tests/
│   ├── test_fr.cu        有限體運算對 Python 大數的結果（CPU + GPU）
│   ├── gen_fr_vectors.py build 時產生 test_fr 的期望值（隨機 + 邊界值）
│   ├── test_merkle.cu    round keys / permutation / compress / pack / 讀檔與補空葉 / 每一層 / API 對 zk_interface.json；所有版本對 test vector 與對 naive（N = 2^0..2^16）
│   └── gen_test_vectors.py  build 時把 zk_interface.json 的 test vector 轉成 C header（只複製，不計算）
├── bench/
│   ├── bench_merkle.cu   計時，輸出 CSV（各版本、各 tile；計時前先檢查結果和 naive 一致）
│   └── bench_icicle.cpp  （選做，待組內決定）ICICLE Merkle tree 對照組
├── scripts/
│   ├── gen_params.py     zk_interface.json → params/*.h
│   ├── run_bench.sh      跑 bench_merkle + record_env，結果放 results/merkle/；GPU 有人在用就拒絕跑
│   ├── run_nano5.sh      （還沒寫）Nano 5 的 Slurm job script：要先查 Nano 5 使用說明
│   └── plot_speedup.py   讀 CSV 畫時間與「對 naive GPU」加速比；對 CPU 的加速比等成員 6 的 CSV 格式
├── CMakeLists.txt
└── README.md
```

## 5. 實作計畫

**順序：先對，再快。** 每一步都要先通過測試，才進下一步。

### 階段 1：正確的基本版（11/25–26）

> **進度（11/25）**：第 0–5 步完成，全部測試通過（N = 2、N = 4 每一層和 root 都和 `zk_interface.json` 一致）。剩第 6 步的「較大 N 對成員 6 的 Python 版」，等成員 6 提供參考 root。`example.json`（n = 1024）目前的 root 是 `2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688`，**尚未經獨立驗證**（只確認 GPU 和 CPU 跑同一份程式結果一致）。
0. 目錄骨架、`CMakeLists.txt`（CUDA C++17，架構設定沿用頂層 CMake，見第 7 節）、`scripts/gen_params.py`。
1. `fr.cuh`：BN254 模加、模減、Montgomery 乘法、標準形式 ↔ Montgomery 形式轉換。
   - GPU 原生是 32-bit 整數乘法，64-bit 乘法是模擬出來的。常見做法是 8 × 32-bit limb 搭配 PTX 進位指令（`mad.lo.cc`、`madc.hi` 等）。先寫出正確的版本，效能之後再調。
   - 可以參考公開實作（例如 supranational/sppark），**但要先確認授權，並在程式註解和論文中註明出處**。
   - 測試：拿隨機數跟 host 端的大數運算結果比對（可以用 Python 產生期望值）。
2. `poseidon2.cuh`：permutation 與 compress。round keys 從 `params/` 載入 `__constant__` memory。測試：`permutation_vectors`、`compress_vectors`。
3. `io.cpp`：解析 `accounts.json`、補空葉。測試：`account_vectors` 的 `pack`。
4. `merkle_naive.cu`：每個 thread 算一個雜湊（葉節點的 thread 先組 pack 再 compress）；每層 launch 一次 kernel（kernel 邊界就是全域同步）。
5. `merkle_api.cu` + `merkle.h`。
6. 測試：N = 2、N = 4 的 test vector **逐層比對**（不只比 root）→ 較大 N 與成員 6 的 Python 版比對。

### 階段 2：優化（11/27–28）

> **進度（11/26）**：第 1–4 步完成，全部測試通過。開關：`MerkleOptions`（版本、tile、compact）、CMake `MERKLE_FUSED_MIN_BLOCKS`（暫存器上限，1 = 關掉）。
> RTX 4080 SUPER、nvcc 12.0 的開發量測（`results/merkle/paslab57_*_20261126_141641.csv`，**不是論文正式數字**）：
>
> | kernel 中位數 (ms) | 2^10 | 2^12 | 2^14 | 2^16 |
> |---|---|---|---|---|
> | naive | 1.594 | 1.847 | 2.213 | 3.205 |
> | naive + CUDA Graph | 1.588 | 1.839 | 2.203 | 3.184 |
> | fused, tile 256 | 1.344 | 1.576 | 1.822 | 3.173 |
> | fused, strided, tile 256 | 1.782 | 2.014 | 2.258 | 6.734 |
>
> 發現：**瓶頸是單一雜湊的延遲，不是 launch 開銷。** 1 個 thread 算 1 個 Poseidon2 約 125 µs；樹每高一層就多約 125 µs（n = 1, 2, 4, 8 → 0.125, 0.251, 0.377, 0.502 ms，不管 launch 幾次）。所以 CUDA Graph 只快 <1%，fused 快 1–21%（2^10–2^14 約 15–21%，2^16 只剩 1%；省掉的是形式轉換和 global memory 來回），strided 比 compact 慢（2^16 慢 2 倍）。2^16 時 fused 原本比 naive 慢（3.70 vs 3.20 ms），因為 80 暫存器時 GPU 一次放不下 65536 個 thread，block 又會佔著位置爬完整棵子樹；限制到 64 暫存器後變 3.16 ms。
> 下一個真正有效的優化是**加快 `fr_mont_mul`**（例如 PTX 進位鏈），因為它直接縮短每一層的時間。
1. `merkle_fused.cu`：每個 block 處理例如 512 個葉節點，在 shared memory 中建完子樹，層間用 `__syncthreads()`；葉節點雜湊也合併進同一個 kernel；子樹 root 再用一個小 kernel 建最上面幾層。N = 2^16 時總共只需 launch 2 次。
2. 寫成 `if (t < n)`，讓工作的 thread 集中在前面，上層閒下來的是整個 warp，避免 warp divergence。
3. 對照組：基本版用 CUDA Graph 錄起來一次送出，用來區分「只減少 launch 開銷」和「shared memory 融合」各自的效果。
4. 每項優化都要能用開關關掉，方便做 ablation（成員 6 會用）。

### 階段 3：量測（11/30）

> **進度（11/26）**：`bench_merkle`、`scripts/run_bench.sh`、`scripts/plot_speedup.py` 完成，在 A1（4080 SUPER）跑過一次。**還沒做**：用 CUDA 12.4 編、Nano 5 H100 與其他世代 GPU 的量測（`run_nano5.sh` 要先查 Nano 5 使用說明）、對成員 6 CPU 版的加速比。
- `bench_merkle.cu`：
  - N = 2^10, 2^11, …, 2^16。
  - 版本：naive、naive + CUDA Graph、fused（之後可能再加其他）。
  - 先暖機再計時，用 `cudaEvent`，每組重複多次取中位數。
  - **資料從 CPU 傳到 GPU 的時間和 kernel 時間分開記錄。**
  - 輸出 CSV，欄位至少包含：GPU 型號、版本、N、重複次數、H2D 時間、kernel 時間、總時間。
- 每次量測都記錄環境（repo 有 `tools/record_env.sh`）：`nvidia-smi`（驅動版本、CUDA 版本）、編譯參數、git commit。

## 6. 可能被問的問題（寫論文時用）

- ICICLE 本身也有 GPU 版 Poseidon2 和 Merkle tree。和它的差別：
  1. **相容性**：**待確認**：ICICLE 的 Poseidon2 round constants、compress 方式（`x[1] + right`）與 Merkle 模式是否和 `zk_interface.json`（看起來是 gnark-crypto 的參數）一致。不一致的話，它算出的 root 不能直接給 circuit 用。
  2. **規模**：我們的 N 只到 2^16，每個 epoch 重建，瓶頸可能是 launch 開銷和同步，不是運算量。
  3. **從帳戶資料開始**：我的版本包含 pack 和葉節點雜湊，ICICLE 只從已算好的葉節點建樹。
  4. **可分析**：每項優化都能做 ablation、用 Nsight 分析。
- **不要假設會比 ICICLE 快。** 如果量出來 ICICLE 比較快，照實報告。

## 7. 機器與環境

| 機器 | GPU | 架構 | 用途 |
|---|---|---|---|
| Nano 5（NCHC） | H100 | `sm_90` | 論文正式數據（Slurm 排隊） |
| 實驗室 Y 區四卡主機 | 4× RTX 4090 | `sm_89` | 日常開發 |
| 實驗室 A1 | RTX 4080 SUPER | `sm_89` | （成員 6 的 CPU baseline 在這台） |
| 實驗室 B2、D2、D4、D5 | RTX 2080 Ti、3090、5090 | `sm_75`、`sm_86`、`sm_120` | 跨世代比較 |

- 工具鏈統一用頂層的 `env.sh`（固定 CUDA 12.4）和頂層 `CMakeLists.txt` 的架構設定；不要在我的模組裡另外寫死架構。CUDA 12.4 不能產生 `sm_120` 的原生碼，會用 compute_90 PTX 由驅動 JIT 編譯（結果正確，但 5090 上的時間不是原生的，論文要註明）。
- 我的 Mac 上沒有 `nvcc` 和 `cmake`：**程式的編譯、測試都在實驗室機器上做**。
- 實驗室 A1 系統裝的 `nvcc` 是 **12.0**，不是 12.4（`env.sh` 會警告）。開發和正確性測試沒問題，但**正式 benchmark 數字要用 12.4 編**（Nano 5 的 `module load cuda/12.4`，或 repo 內的 `.cuda-12.4`）。
- H100 只有 80 GB 記憶體（Merkle tree 用量很小，不受影響，但成員 3 的 circuit 可能受影響）。
- **實驗室機器是共用的**：跑長時間實驗前先用 `nvidia-smi` 看有沒有人在用；不要用 `sudo`；遵守實驗室的 Docker 規定。
- Nano 5 通常不能直接用 Docker，環境用 `module load` 載入。寫 job script 前先查 Nano 5 的使用說明，不要猜參數。

## 8. 怎麼幫我

- **用繁體中文解釋。** 我還在學 Merkle tree、有限體、Poseidon，遇到新概念請先用一兩句話解釋，再寫程式。
- **小步前進**：一次完成一個小目標，寫完就編譯、跑測試，確認通過再繼續。
- **先對再快**：在 root 和 test vector 一致之前，不要開始優化。
- **不要編造結果**：效能數字一定要是真的跑出來的。沒跑過就說沒跑過。
- **不確定就問**：規格中標「待確認」或沒寫到的地方，先問我，或留下清楚的 `TODO(待確認: ...)`，不要自己決定。
- **不要改其他成員的東西**：`interfaces/`、`example.json`、頂層 `CMakeLists.txt`、`env.sh` 要改的話，先告訴我，由我在群組通知相關的人。
- **程式要好讀**：我要在 Methodology 裡解釋這些程式，重要的平行化設計請在程式註解中說明原因。
- **參考別人的程式碼要註明**：寫出來源和授權，論文要用。
- 每完成一個階段，幫我整理一段簡短說明：做了什麼、為什麼這樣做、量到什麼。這些之後會變成論文的材料。

## 9. 還要跟組員確認的事

- [x] 雜湊與樹的規格 → 以 `interfaces/zk_interface.json` 為準（Poseidon2 width 2）。
- [x] `accounts.json` 格式 → 以 `example.json` 為準。
- [x] test vector 位置 → `interfaces/zk_interface.json` 的 `account_vectors`（含每一層）。
- [ ] 成員 2：`Account` struct 是否兩邊共用同一個 header（見 3.4）。
- [ ] 成員 3：circuit 是否需要 Merkle 路徑。
- [ ] 成員 3：用哪個 ICICLE 版本、裝在哪裡（如果要做 ICICLE 對照組）；ICICLE 的 Poseidon2 參數是否和 `zk_interface.json` 相同。
- [ ] 成員 4：`build_merkle()` 的介面定案。
- [ ] 成員 6：較大 N（2^10 以上）的 Python 參考 root 放在哪裡。
- [ ] 全組：要不要把 ICICLE Merkle tree 對照組放進論文。
