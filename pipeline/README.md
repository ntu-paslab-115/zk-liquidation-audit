# 成員 4：CUDA streams 與跨 epoch 多 GPU 流水線

此模組把成員 1 的 Merkle、成員 2 的 witness、成員 3 的 Groth16 prover 串接起來。
輸入仍為既有 `accounts.json`，產生 gnark 相容的 `witness.bin` 與已驗證的 proof JSON。
分支：`feature/pipeline`。兩份專案需求 PDF 僅保留於本機，不納入版本控制。

完整分工驗收與實驗結果見 [COMPLETION.md](COMPLETION.md)。最終修補版在 Y 區同機 1→2 GPU、
固定總 16 CPU threads，達到 **1.790×**（95% CI **1.771–1.809×**，p=0.0078125），雙卡吞吐變異係數約 **1.35%**。
平行啟動的端到端冷啟動比較為 **1.818×**。最終版 800 份計時 proofs 均重新 CPU 驗證，H100 N=1024 短測試成功。
已修補常駐 prover 的 CUDA 資源清理缺漏；舊 2.475× 數據僅保留為診斷紀錄。
目前交付範圍為單卡／雙卡。上述 1.790× 是 **proposed 單卡→雙卡 scaling**；
同機最終版的單卡循序 baseline 尚未量測，不能將 3.413 epochs/s 當成 baseline。

## 讀完 1、2、3 後的設計判斷

| 現有模組 | 已有能力 | 第 4 項需要補上的部分 |
| --- | --- | --- |
| `merkle_tree/src/merkle_api.cu` | `build_merkle_soa()` 使用 caller 提供的 stream/buffer，無內部同步 | 與 witness 共用一次 SoA 上傳，管理 root 相依性 |
| `witness/src/witness.cu` | `gen_witness()` 非同步，允許 `root_be=nullptr` | 先與 Merkle 同時跑，最後在 GPU 補上 root；使用 pinned staging |
| `prover/audit/main.go` | circuit、CPU/GPU 證明與驗證、讀 witness | 將 circuit 原樣抽到 `prover/circuit`；常駐 worker 重用 key，輸出機器可讀的時間與 proof |
| `prover/zkc/witness.go` | 嚴格驗證 witness，CPU 重算 root | 保留交接檢查並將時間算進端到端耗時 |

注意：GPU witness 是 **circuit 輸入**的計算／序列化，不是 gnark solver 的全部中間 wire。
因此即使啟用 ICICLE，proving 仍含 CPU solver；不能把整段 `prove_ms` 當作 GPU kernel 時間。

## 排程與資料相依性

```mermaid
flowchart LR
  A[epoch t accounts.json] --> H[GPU0 pinned SoA H2D]
  H --> M[Merkle stream]
  H --> W[Witness stream]
  M --> E[event join + GPU root patch]
  W --> E
  E --> D[pinned D2H + witness.bin]
  D --> Q[bounded epoch queue]
  Q --> P0[GPU0 prover + verify]
  Q --> P[GPU1 prover + verify]
```

- 每個前處理 worker 只配置一次 device buffer、pinned host buffer、三條 nonblocking stream 與 events。
- H2D 完成後，Merkle 和 witness 各自等待同一個 event。兩者獨立讀取 SoA。
- witness 暫時寫零 root。transfer stream 等兩者完成，再用 32-thread kernel 將 root 從 little-endian `Fr` 轉成 big-endian bytes，寫到 witness 開頭。
- 只在交給 Go 前同步完成 event；熱路徑沒有 `cudaMalloc`、`cudaFree` 或 `cudaDeviceSynchronize`。
- Python 排程讓 epoch t 的前處理與較早 epoch 的證明重疊；每個 epoch 有獨立檔名，future 完成前不覆寫。
- `--queue-depth` 限制未完成證明數，避免慢速 prover 造成無限排隊。完成的檔案保留供驗證，磁碟使用量仍隨總 epoch 數成長。
- 預設 `--placement shared`：每張 GPU 各有一個 prover，GPU0 另外負責前處理。1／2 GPU 對應 1／2 個 prover。
- `--placement dedicated` 保留舊配置：GPU0 專做前處理，其餘 GPU proving；只有一張卡時仍共用。
- gnark v0.14 的 ICICLE 程式指定程序內 CUDA device 0，因此以獨立程序的 `CUDA_VISIBLE_DEVICES` 指派卡，並尊重既有 Slurm allocation。

現有 Go 接口讀取 host witness 並自行配置 ICICLE buffer，因此交接採 D2H + 檔案 + Go 讀取。
沒有宣稱實作 GPU P2P／NVLink 傳輸。CUDA stream 並行代表允許重疊，實際 kernel 是否同時執行仍受硬體資源限制。
`trace.json` 記錄 **host stage**；若要證明 kernel overlap，須另用 Nsight Systems。

## 建置與執行

先完成根目錄 README 的 Python 3.12 / CUDA 12.4 / Go 1.24.4 環境。

```bash
source env.sh
cmake -S . -B build -DZKLA_CUDA_ARCHS=89  # RTX 4080/4090；H100 改 90
cmake --build build -j 8
bash pipeline/scripts/build_prover.sh cpu
# GPU 路徑：從 go.mod 指定的 ICICLE v3.2.2 編譯，安裝到 out/，不用 sudo
bash pipeline/scripts/build_prover.sh gpu
export ICI_PREFIX="$PWD/out/icicle-install"
source prover/env_icicle.sh

python pipeline/scripts/gen_epochs.py --n 1024 --out out/my-epochs
GOMAXPROCS=8 out/pipeline_prover setup 1024 out/my-keys
python pipeline/run.py out/my-epochs/*.json --keys out/my-keys \
  --backend gpu --prover out/pipeline_prover_gpu --gpus 0 \
  --mode pipeline --epochs 12 --out out/my-run
out/pipeline_prover verify out/my-keys out/my-run/epoch-000000.json
```

`setup`、輸入產生器、run 的輸出目錄須是新路徑，以免重用舊結果。
keys 每個 N 建一次，同一比較內所有 worker 共用同一份；worker 常駐並完成 warmup 後才開始計時。
預設 `--startup parallel` 同時啟動 workers、讀取 keys，並讓不同 prover 平行 warmup；
`--startup serial` 保留逐一啟動的對照。每個 worker 內的請求仍保持循序，`workers/startup.json` 記錄各階段。
預設每個 prover `GOMAXPROCS=8`，多卡請配置足夠 CPU，避免 CPU solver 爭搶掩蓋 GPU scaling。
雙卡推薦 `--gpus 0,1 --placement shared --prover-threads 8 --queue-depth 4`，配置 16 CPU。
`Runtime.batch()` 可在同一組常駐 workers 上處理多批；CLI 的單次 `run.py` 仍只執行一批。

`--backend cpu`：真實 CPU Groth16 + GPU 前處理；`--backend gpu`：真實 ICICLE Groth16 + GPU 前處理；
`--backend none`：只量前處理，**不產生證明**。CPU binary 請求 GPU 時直接失敗，不會暗中 fallback。
GPU 預設 `--gpu-safety blocking`，只在 prover 程序設定 `CUDA_LAUNCH_BLOCKING=1`，對應成員 3 記錄的重複 prove 問題。
`--gpu-safety async` 是實驗選項；若 crash 整批失敗，不能拿失敗批次做吞吐量。

proof JSON 是 `gnark-v0.14-bn254-groth16-write-to-v1` 格式，含 `proof_hex` 與 `public_witness_hex`；
可用上述 verify 指令重新驗證，**尚非 Solidity calldata**。鏈上提交屬成員 5 的整合範圍。

## 公平比較、ablation 與多卡測試

比較本次修改前後的雙卡配置，使用固定批次數與隨機配對順序的腳本：

```bash
python pipeline/scripts/paired_benchmark.py out/my-epochs/*.json \
  --keys out/my-keys --gpus 0,1 --threads 16 --pairs 10 --epochs 12 \
  --out out/my-paired-comparison
```

此比較固定總 prover threads 為 16，測量 dedicated 的 1 × 16 與 shared 的 2 × 8。
Workers 只啟動一次；每批 proof 都驗證、兩版 witness 逐位元組比較；未完成全部批次就不產生成功統計。
統計單位為 batch pair，不能把批內 epochs 當成獨立樣本。輸出包含預先固定的 protocol、逐批結果、CI 和精確配對 p 值。
Nano 5 對應 `scripts/nano5_optimized.sbatch`，2 GPU / 16 CPU / 3 分鐘，最多 5 SU；需手動確認餘額後提交。

若要比較同一 placement 的 serial/pipeline 排程效果，使用原有腳本：

```bash
python pipeline/scripts/benchmark.py out/my-epochs/*.json \
  --keys out/my-keys --backend gpu --gpus 0 --epochs 12 --trials 3 \
  --out results/pipeline/my-comparison --work out/my-comparison
python pipeline/scripts/plot.py results/pipeline/my-comparison --out results/pipeline/my-figure
```

`serial` 在每個 epoch 完成證明後才處理下一個，前處理也依序做 Merkle / witness；
`pipeline` 使用 streams + epoch 重疊。兩者使用相同 kernels、key、輸入順序、worker 數與 CPU threads。
為隔離 epoch 排程的效果，可在 benchmark 加 `--prep-mode overlap`，固定兩版都使用並行前處理。
三組 trial 交替 serial→pipeline／pipeline→serial；報告 median、min/max，保留逐 epoch CSV。
這是相對於**整合後的循序版**，不是把舊 `audit` 每次重做 setup 的時間拿來計算加速比。

- `elapsed_ms`：整批首個 epoch 開始至最後一個驗證／寫檔完成，含 fill/drain、JSON parse、I/O、交接、驗證、排程等待。
- `startup_and_warmup_ms`：worker 啟動、讀 key、warmup，獨立記錄；setup 由 setup 命令獨立量測。
- `epochs_per_second = E / batch_seconds`。`mean_latency_ms` 從開始前處理到驗證完成，含內部排隊，不含尚未被 admission 的等待。
- CUDA event 的 `merkle_ms` / `witness_ms` 可能重疊，不能相加當總耗時；`gpu_ms` 是 H2D 開始到 D2H 完成的跨度，包含中間空檔。
- witness 格式與 bytes 必須相同；Groth16 證明有隨機性，不要求 proof bytes 相同，改為每個都 verify。

正式比較應在同一台雙卡機器上，固定 inputs、keys、N、E、queue depth 與總 16 prover threads：

| 配置 | `--gpus` | `--mode` | `--prep-mode` | `--prover-threads` |
| --- | --- | --- | --- | ---: |
| 單卡 baseline | `0` | `serial` | `serial` | 16 |
| 單卡 proposed | `0` | `pipeline` | `overlap` | 16 |
| 雙卡 proposed | `0,1` | `pipeline` | `overlap` | 8 |

三者使用相同的資源清理修補，均採 `--startup parallel` 並在 warmup 後才計算吞吐。
單卡 baseline→單卡 proposed 衡量流水線本身；單卡 proposed→雙卡 proposed 衡量 GPU scaling。
最新實測只包含後一項，完整三配置比較仍缺同機 baseline。
`--startup serial/parallel` 只控制初始化與 warmup，不等同於 `--mode serial/pipeline` 的計時批次排程。
詳細數字與啟動時間的定義見 [COMPLETION.md](COMPLETION.md)。
Nano 5 課程規則限制 `ACD115218` / `dev`、每個 job 至多 2 GPU、6 分鐘，禁止 `salloc`。
`scripts/nano5.sbatch` 已縮限為 2 GPU、1 分 50 秒（最多約 3.06 SU），只執行已編譯的程式。
先在登入節點編譯，從本機複製 keys 與 inputs；所有測試必須在 Slurm job 內執行。
登入與計算節點的 Python 安裝不同，須在共享目錄 `.python` 準備獨立 Python 3.12，並將
CMake 的 `Python3_EXECUTABLE` 設為該絕對路徑。ICICLE 的 backend 子目錄也必須加入
`LD_LIBRARY_PATH`，不能依賴動態庫掃描的檔案順序。
提交前先查 `wallet ACD115218`，確認餘額；禁止批次提交／自動重試。

理想兩階段模型，前處理 A、證明 B、E 個 epoch：

- 循序：`E × (A+B)`。
- 兩卡 dedicated 流水線、只有一個 prover：`A+B+(E−1)×max(A,B)`。
- 若 `B >> A`，一張卡專做 proving 時的重疊上限只有 `1+A/B`；不應預期 2 倍。
- P 個獨立 prover 的穩態吞吐上限約 `min(1/A, P/B)`，另受 CPU solver、讀檔和記憶體頻寬限制。

## 驗證

```bash
ctest --test-dir build --output-on-failure
(cd prover && go test ./...)
python pipeline/tests/test_e2e.py
python pipeline/tests/test_runtime.py  # 需先有 out/keys-4；以兩個 CPU provers 測共用排程路徑
# 可選本機統計驗證，需要 requirements-analysis.txt 中的 SciPy
python pipeline/tests/test_statistics.py
```

前處理測試涵蓋 N=1,2,4,1024、變動快照、big-endian root、逐位元組比較與 Python 獨立重算；
端到端測試涵蓋 12 個真實證明、重新讀取驗證、篡改 root/public input、拒絕不健康帳戶與錯誤 backend。
CUDA memcheck / racecheck / synccheck 可對 `prepare_worker` 執行； stdin 每行為兩個 quoted paths（輸入 JSON、輸出 witness）。
worker 錯誤、timeout、證明失敗會停止整批，輸出 `FAILED.txt`，不產生成功 summary。

## CUDA 官方依據

- [CUDA 12.4 Programming Guide：streams、events、nonblocking streams](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-c-programming-guide/index.html#streams)
- [CUDA 12.4 Best Practices：pinned memory 與 copy/compute overlap](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-c-best-practices-guide/index.html#asynchronous-and-overlapping-transfers-with-computation)
- [CUDA 12.4 Programming Guide：多裝置與 stream/event 的 device 關聯](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-c-programming-guide/index.html#multi-device-system)

最終修補版的雙卡統計、冷啟動、驗收狀態與額度見 [COMPLETION.md](COMPLETION.md)。
早期診斷紀錄保留於 [RESULTS.md](RESULTS.md)、[NANO5_RESULTS.md](NANO5_RESULTS.md)
與 [OPTIMIZATION_RESULTS.md](OPTIMIZATION_RESULTS.md)，其中未修補資源清理的倍率不作為最終結論。
