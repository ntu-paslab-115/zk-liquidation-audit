# 成員 4：實測結果與後續實驗

> 歷史量測：舊倍率受 CUDA 資源未釋放的累積影響，不再作為最終穩態結論。修補後的統計與驗收狀態見 [COMPLETION.md](COMPLETION.md)。

2026-11-27，在 **1 張 RTX 4080 SUPER** 上完成真實 GPU Merkle → GPU witness → ICICLE Groth16 → verify。
實作位於 `feature/pipeline`；兩份需求 PDF 僅保留於本機。本頁保留最初的本機量測；後續 Nano 5 H100 單／雙卡實測見 [NANO5_RESULTS.md](NANO5_RESULTS.md)。4 卡仍未測。

最新雙 H100 多 prover 優化已完成固定 10 組配對測試，配對幾何平均加速 **2.475×**，
詳見 [OPTIMIZATION_RESULTS.md](OPTIMIZATION_RESULTS.md)。以下單卡結果保持原始量測值。

最重要的結果：**N=1024 的完整流程沒有可辨識的吞吐提升**。前處理只有約 3 ms，而 proving 約 300 ms。
此結果說明目前瓶頸在證明階段；多卡實驗應把額外卡分配給多個 prover，並同時觀察 CPU solver 是否成為瓶頸。

## 環境與方法

- 主機 paslab44，AMD Ryzen 9 5950X（16 cores / 32 threads），RTX 4080 SUPER 16 GB。
- CUDA **12.4.131**，sm_89，driver 575.57.08，GCC 11.4.0，CMake 3.31.10，Python 3.12.15。
- Go 1.24.4、gnark 0.14.0、gnark-crypto 0.19.0、ICICLE 3.2.2。
- Release build；每個 prover `GOMAXPROCS=8`，GPU prover 設 `CUDA_LAUNCH_BLOCKING=1`，前處理沒有此限制。
- 四份不同且完整填滿的健康快照循環使用；epoch 改變抵押品、price、block number。不是只重複同一 witness。
- 同一組比較共用同一 proving key、相同輸入與參數。key setup、worker 啟動、讀 key、warmup 排除於 batch 吞吐量外。
- N=1024 circuit 有 750,537 constraints；本次 setup 約 40.60 秒，另計。
- 各有三輪 paired trials，順序為 S/P、P/S、S/P。表中是三輪吞吐量中位數，括號為 min–max；不是信賴區間。
- GPU 完整流程每輪 12 epochs、2 warmups、queue depth 2；前處理 N=1024 每輪 100 epochs，N=65536 每輪 30 epochs，各 10 warmups。
- `serial` 與 `pipeline` 都重用 buffers/keys。這是控制過變因的整合循序基準；沒有把舊 audit 反覆 setup 的耗時算作平行化收益。
- 未鎖 GPU clocks；實驗前檢查沒有其他 compute process。小幅差異仍可能受 clock、OS、檔案快取影響。

## 修改前後

| 實測工作 | 循序 epoch/s（min–max） | 流水線 epoch/s（min–max） | 比值 |
| --- | ---: | ---: | ---: |
| 前處理，N=1024 | 404.345（401.974–406.296） | 415.098（409.031–416.806） | **1.027×** |
| 前處理，N=65536 | 10.828（10.779–11.229） | 10.932（10.787–11.274） | **1.010×** |
| 真實 GPU 證明完整流程，N=1024 | 3.166（3.060–3.186） | 3.160（3.152–3.187） | **0.998×** |

前處理兩列含 JSON 讀取、GPU 計算、witness 寫檔；它們**沒有產生 proof**，不可寫成 ZK proving speedup。
N=65536 的範圍高度重疊，不宜據此宣稱穩定加速。完整流程的 0.18% 差異遠小於觀察到的 run-to-run 範圍。

![Measured throughput](../results/pipeline/comparison.png)

原始資料：[完整 GPU 流程](../results/pipeline/rtx4080s-gpu-n1024/comparison.json)、
[前處理 N=1024](../results/pipeline/rtx4080s-prep-n1024/comparison.json)、
[前處理 N=65536](../results/pipeline/rtx4080s-prep-n65536/comparison.json)。
各目錄均保存環境、命令、逐 epoch CSV、host timeline 和每輪 summary；繪圖程式另可產生論文用 PDF，PDF 僅留本機。

## 為何加速不大

以下為完整 GPU 實驗的每版 36 個 timed epochs 之各階段中位數（ms），非只選最好的一輪：

| 階段 | 循序 | 流水線 |
| --- | ---: | ---: |
| 前處理 host wall（整段） | 3.067 | 2.968 |
| 其中 Merkle GPU event | 1.498 | 1.486 |
| 其中 witness GPU event | 0.012 | 0.005 |
| Go witness 讀取、格式檢查與 CPU 重算 root | 15.216 | 14.667 |
| `groth16.Prove`（含 CPU solver 和 ICICLE） | 301.377 | 299.627 |
| proof verify | 0.717 | 0.712 |
| proof 序列化與寫檔 | 0.109 | 0.107 |

witness 本來就很短，與 Merkle 重疊能藏掉的工作有限。兩卡各只放一個前處理／prover 時，
用本機單卡階段時間代入理想模型，`A≈3.07 ms`、`B≈317 ms`，重疊上限僅約 `1+A/B≈1.010×`。
**這是模型推估，不是雙卡量測，也沒有假定兩張卡一定能達到該值。**

N=65536 的前處理循序版，JSON 解析與 host staging 中位數約 **74.18 ms**、GPU span **3.88 ms**、
寫 witness **10.38 ms**。瓶頸已在 CPU parsing / I/O；streams 無法消除這些成本。
未來可另做「預先載入快照」ablation，或和資料來源負責人協調 binary snapshot，並把其收益與 CUDA 排程分開。

![Mean stage breakdown](../results/pipeline/comparison-stages.png)

階段圖使用 **循序版的平均值**，因此可以堆疊；並行版不同階段可能重疊，不能直接相加。

完整流程單個 epoch 的 latency 中位數從約 **317.6 ms** 變成 **629.9 ms**（queue depth 2）。
排隊使 latency 上升，但此單卡工作量沒有換到吞吐提升；目前單卡偏重 latency 時，建議使用 `--mode serial`。
這不代表流水線程式未重疊：host timeline 已顯示跨 epoch 重疊，只是可重疊工作佔比很小。

![Host service timeline](../results/pipeline/comparison-timeline.png)

## 正確性與完成範圍

- CTest **7/7**：原有 Merkle/witness 測試及新增的 pipeline 前處理整合測試。
- `go test ./...` 通過，原有 audit CLI 繼續使用同一套抽出的 circuit。
- 新增端到端測試：**12 個 CPU Groth16 真實證明**全部驗證；循序與流水線的 witness bytes 一致；
  獨立讀回 proof 驗證、篡改 root/public input、拒絕不健康帳戶、CPU binary 拒絕 GPU 標籤均通過。
- 正式比較的 **72 個 timed GPU proofs**全部 verify；存檔後另以 CPU binary 全部讀回驗證通過。另有每輪 warmup，未計入 72。
- CUDA compute-sanitizer 2024.3.0.0，對四個連續 N=1024 快照：memcheck **0 errors**，
  racecheck **0 hazards**，synccheck **0 errors**。記錄在 `results/pipeline/validation/`。
- N=65536 兩版產生的 witness 另做逐位元組比較，並挑一個用 Python 獨立重算完整 root。

| 第 4 項交付 | 狀態 |
| --- | --- |
| 讀懂並接上成員 1、2、3 | 已完成，真實端到端 proof 驗證通過 |
| CUDA streams / event join / pinned buffers | 已完成，本機測試通過 |
| 有界 epoch pipeline、跨 GPU worker 指派 | 已實作；單卡實測，H100 跨兩張實體卡已驗證 |
| 修改前後吞吐、階段拆解、可重現腳本 | 已完成，CSV + PNG + host trace；PDF 僅本機 |
| Nano 5 測試 job | 已完成 H100 正確性、初步量測及雙卡固定 10 組配對比較，詳見 OPTIMIZATION_RESULTS.md |
| 1→2→4 GPU 真實 scaling 圖 | 已有 1／2 卡初步數據與雙卡配置比較；同節點 1→2→4 卡正式 scaling 仍待實驗室機器 |

## 下一步如何完成正式多卡交付

1. 在同一台四卡主機跑相同 snapshots、N=1024，分別 `--gpus 0`、`0,1`、`0,1,2,3`。
   四卡 shared 配置使用 `--queue-depth 8`、每個 prover 8 threads，至少配置 32 個可用 CPU 執行緒並記錄 CPU 利用率。
2. 比較 1 卡 serial 與 1／2／4 卡 pipeline 的 throughput。另用 `--prep-mode overlap` 固定前處理，隔離 epoch 排程效果。
3. 增加到 N=4096、8192，再按記憶體餘量擴大；每輪包含 fill/drain，增加 epochs 到 24–48 避免短批次低估穩態。
4. 用 Nsight Systems 驗證 GPU0 前處理與 GPU0–3 proving 的實際重疊，區分 CUDA API blocking、CPU solver 和 kernel 時間。
5. H100 雙卡優化結果已另列 OPTIMIZATION_RESULTS.md。兩／四卡 scaling 不能直接由本機單卡比例宣稱。

論文可直接使用的英文描述：

> We implement a bounded epoch pipeline with persistent proving workers and reusable CUDA buffers.
> Merkle construction and input-witness generation share one SoA upload and use event-ordered streams.
> On one RTX 4080 SUPER, preprocessing throughput improves by 1.027× at N=1024, while end-to-end
> ICICLE proving throughput remains unchanged within the observed trial range (0.998× ratio of medians).
> Stage measurements identify proof generation, rather than GPU preprocessing, as the dominant cost.
> Subsequent two-GPU worker-placement measurements are reported separately in OPTIMIZATION_RESULTS.md.
