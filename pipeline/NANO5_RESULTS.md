# Nano 5 H100 實測（2026-11-27）

> 歷史量測：舊倍率受 CUDA 資源未釋放的累積影響，不再作為最終穩態結論。修補後的統計與驗收狀態見 [COMPLETION.md](COMPLETION.md)。

本頁保留第一輪 dedicated 配置的初步測試。後續已完成 shared 配置優化與 10 組配對比較，
幾何平均加速 **2.475×**（95% CI 2.068–2.919×，p=0.00195），見 [OPTIMIZATION_RESULTS.md](OPTIMIZATION_RESULTS.md)。
截至後續 job 504437，兩輪累積估算 7.7778 SU，剩餘估算 219.6222 SU；以下額度是第一輪結束時的紀錄。

已在 Nano 5 跑通 **GPU Merkle → GPU witness → ICICLE GPU Groth16 → verify**，並實測單卡／雙卡排程。
成功 job 為 **504390**，節點 hgpn01，Slurm 狀態 COMPLETED。40 個計時 proof 全部通過驗證；
取回檔案後，也用本機 CPU verifier 全部重新驗證成功。不同配置的 witness bytes 全部一致。

## 額度與規則

只使用 `ACD115218` / `dev`，每次 2 GPU、單一 job，沒有同時執行多個 job、job array、`salloc` 或遠端 AI agent。
程式在本機撰寫，登入節點只做檔案準備、編譯與依賴檢查，工作負載均由 `sbatch` / `srun` 執行。

`wallet ACD115218` 回報 `location has changed!`。執行前使用者提供剩餘 **227.4 SU**，本次設定 **5 SU** 預算。
以下包含所有失敗 job，沒有只計成功測試：

| Job | Slurm 狀態 | 配置秒數 | GPU 數 | 經過與結果 | 估算 SU |
| --- | --- | ---: | ---: | --- | ---: |
| 504377 | FAILED | 1 | 2 | 計算節點沒有登入節點的 Python 3.12 路徑；尚未執行測試 | 0.028 |
| 504382 | FAILED | 25 | 2 | 前 6 項 CTest 通過，第 7 項碰到整組 20 秒保守 timeout | 0.694 |
| 504387 | FAILED | 32 | 2 | 第 7 項 CTest 通過；prover 因 ICICLE CUDA field library 依賴路徑缺漏而停止 | 0.889 |
| 504390 | COMPLETED | 88 | 2 | 完成 5 個量測批次、40 個 proof，達預算停止條件後結束 | 2.444 |
| 合計 | | **146** | | **292 GPU-seconds** | **4.056** |

計算：`146 × 2 × (400 SU / 8 GPU-hours) / 3600 = 4.0556 SU`。
依此估算剩餘 **223.3444 SU**。這是根據課程費率與 Slurm root job 的 `ElapsedRaw` 推算，
**不是 wallet 回傳的官方結餘**。結束時 `squeue --me` 為空。
兩張卡在單卡測量期間仍屬本 job 配置，所以費用全部按兩張卡計。

原始帳務依據：[Slurm accounting](../results/pipeline/nano5-budget/accounting-final.txt)、
[使用量估算](../results/pipeline/nano5-budget/usage-summary.json)。

## 環境與量測方法

- 2 × NVIDIA H100 80GB HBM3，driver 550.127.08，CUDA **12.4.99**，編譯目標 sm_90。
- Intel Xeon Platinum 8480+；job 申請 16 CPU、16 GB RAM，每個 prover 固定 `GOMAXPROCS=8`。
- GCC 11.5.0、CMake 3.31.10、共享目錄的獨立 Python 3.12.15、Go 1.24.4。
- gnark 0.14.0、ICICLE 3.2.2；prover 使用 `CUDA_LAUNCH_BLOCKING=1`，前處理沒有設定此限制。
- N=1024，每批 8 個 epoch，循環使用 4 個不同健康快照，所有模式共用同一 proving key。
- 每個 worker warmup 1 次；初始化、key 載入及 warmup 不包含在批次 throughput，另記錄在 summary。
- 吞吐量包含讀寫、GPU 前處理、Go witness 驗證、proving、proof 驗證以及批次 fill/drain。
- 原規劃 6 批，時間預算保護在第 5 批後停止，**沒有完成第二輪單卡循序基準**。
- 單卡模式只使用配置中的 GPU0；雙卡模式為 GPU0 前處理、GPU1 proving，並非兩個 prover。

## 修改前後與 GPU 數比較

| 配置 | 完成批次 | 計時 proof 數 | throughput 中位數（epoch/s） | 批次 min–max | 相對單卡循序 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 GPU，循序 | 1 | 8 | **3.1301** | 3.1301–3.1301 | 1.000× |
| 1 GPU，流水線 | 2 | 16 | **3.2104** | 3.1850–3.2358 | 1.026× |
| 2 GPU，流水線 | 2 | 16 | **3.3012** | 3.2344–3.3679 | **1.055×** |

原始資料：[comparison.json](../results/pipeline/nano5-504390/comparison.json)，同目錄有各批 summary、逐 epoch CSV 與 host trace。

![Nano 5 comparison](../results/pipeline/nano5-504390/comparison.png)

**這是節省額度的初步硬體驗證，不足以宣稱穩定 5.5% 加速。** 循序基準只有一批，樣本數不平衡，
小幅差異可能受 CPU/GPU 時脈、共享主機及快取影響。不能把此數字直接寫成已充分驗證的 strong scaling 結論。

階段中位數（ms，取各模式全部計時 epoch）：

| 階段 | 單卡循序 | 單卡流水線 | 雙卡流水線 |
| --- | ---: | ---: | ---: |
| 前處理 wall | 4.421 | 4.396 | 4.092 |
| Go witness 讀取／驗證與 CPU 重算 root | 14.310 | 14.049 | 14.060 |
| Prove（含 CPU solver 與 GPU ICICLE） | 301.168 | 296.041 | 284.812 |
| Verify | 0.716 | 0.719 | 0.718 |
| epoch latency，含內部排隊 | 321.898 | 613.580 | 596.141 |

前處理僅約 4 ms，而 proving 約 285–301 ms。把前處理移到另一張卡，仍然只有一個 proving worker，
所以不應期待 2 倍吞吐量。雙卡模式比單卡流水線的中位數只多約 2.8%，並且使用兩倍配置 GPU。
在此第一輪資料下，若重視額度與單筆延遲，單卡循序較合適；多 prover 排程已於後續獨立實驗完成，詳見頁首連結。

## 此次修正的部署問題

1. **Python 路徑**：登入節點的 `/usr/bin/python3.12` 在計算節點不存在。
   將獨立 Python 放在共享 `.python/`，job 使用絕對路徑，CMake 設定
   `-DPython3_EXECUTABLE="$PWD/.python/bin/python3.12"`。
2. **保守 timeout**：本機全部 CTest 約 6 秒，但 H100 的 pipeline.prepare 含多次 CUDA context 啟動，
   實際約 15.89 秒；先前整組 20 秒不足。前 6 項與第 7 項已分別通過，合計涵蓋全部 7 項。
3. **ICICLE 動態依賴**：CUDA curve backend 依賴同目錄的 CUDA field backend。
   舊設定只有 `lib/`，能否載入完整 backend 會受到遞迴掃描順序影響。
   `prover/env_icicle.sh` 現在也加入 `lib/backend/bn254/cuda` 與 `lib/backend/cuda`；
   用 `ldd -r` 確認無缺漏依賴後，GPU proving 才開始成功。

[修正後的依賴檢查](../results/pipeline/nano5-budget/backend-dependencies-fixed.txt) 與各次失敗紀錄均保留，沒有將失敗批次放入效能結果。

## 後續重跑

保留的遠端建置在 `/work/yuhan0916/zkla-pipeline-20261127`；目前沒有任何待執行或執行中的 job。
未來重跑可直接使用已完成的 binaries、keys、Python，省去首次建置時間。
`scripts/nano5.sbatch` 現在的上限為 **110 秒、2 GPU（最多約 3.06 SU）**。
該腳本的短測試只重跑 witness.unit，完整七項測試的證據來自上述 504382 與 504387。

上述為第一輪的停止點。後續雙卡配對測試已另存於 OPTIMIZATION_RESULTS.md；
Nano 5 的此課程權限最多 2 GPU，4 GPU scaling 必須到允許的實驗室主機進行。
