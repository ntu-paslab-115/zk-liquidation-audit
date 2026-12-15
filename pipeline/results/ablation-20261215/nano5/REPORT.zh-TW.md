# H100 單卡消融實驗與 GPU 排程分析

2026-12-15 · Nano 5 · N = 1,024 · 16 CPU · 單張 H100 80GB HBM3

**完整 pipeline 比逐期執行快 2.684×，主要增益來自多個 prover 並行處理不同 epoch。** 保留 8 個 prover、關閉 preparation 與 proving 之間的重疊，仍有 2.588×。開啟全部重疊的額外增益為 3.70%。Nsight 的 GPU context 紀錄支持跨行程分時執行。

## 同一個 job 的比較

所有計時批次都在 Slurm **531054**、hgpn17、同一 GPU UUID 和相同 16 個 CPU 上完成。CPU 為 Xeon Platinum 8480CL。Nano 5 每張 GPU 限配 12 CPU，因此申請 2 張 H100，將全部 worker 固定在第一張。未使用第二張卡做運算。各組各 8 批，每批 48 epochs，循環使用 4 份完整合成快照。各批內設定順序依 seed 20261129 隨機排列。同一份 key 和相同程式用於每個設定。

| 組別 | 排程 | prover × threads | epochs/s | 相對 (a) 的配對加速比 [95% CI] |
| --- | --- | ---: | ---: | ---: |
| (a) | 逐期準備、證明與驗證 | 1 × 16 | 3.533 | 1.000× |
| (b) | 跨 epoch pipeline | 1 × 16 | 3.562 | 1.013× [1.004, 1.024] |
| (c1) | 分兩階段 | 1 × 16 | 3.546 | 1.001× [0.977, 1.026] |
| (c2) | 分兩階段 | 2 × 8 | 5.573 | 1.596× [1.570, 1.627] |
| (c4) | 分兩階段 | 4 × 4 | 7.879 | 2.236× [2.173, 2.311] |
| (c8) | 分兩階段 | 8 × 2 | 9.129 | 2.588× [2.566, 2.616] |
| (d) | 完整 pipeline | 8 × 2 | **9.426** | **2.684× [2.646, 2.731]** |

![8 輪配對結果](ablation.png)

- (a) 完成一張 proof 才準備下一期。(c) 先準備完全部 48 份 witness，再將 48 個請求交給 k 個 prover，兩階段之間有一道 barrier。(a)、(c) 都依序執行 Merkle 和 witness。
- (b)、(d) 都允許 Merkle 和 witness 使用重疊 streams，也允許下一期 preparation 與前一期 proving 重疊。另測 c8-streams，只開啟期內 streams，保留階段 barrier，得到 9.164 epochs/s。c8-streams / c8 為 1.009×，d / c8-streams 為 1.027×，d / c8 為 1.037× [1.024, 1.049]。因此 (b) 對 (a) 同時包含兩種重疊的效果。
- 各個 threads 設定共用一組常駐 worker，閒置者保留 key。每個 pool 暖機 24 張，使用 async launch、sleep wait、queue depth 48。排除載入與暖機。計時包含檔案交接、求解、證明、鏈下驗證、寫檔與整批填充和排空，不含回鏈。
- 吞吐量取 8 批中位數。加速比取每輪吞吐量比值的幾何平均，對 8 個配對重抽 50,000 次求百分位區間。兩欄的統計量不同，直接相除會有差異。區間為逐項估計，反映同一 job 的變異。每一輪都納入。
- 含下列額外控制組，共 11 × 8 × 48 = **4,224 張計時 proof 全數在本機 CPU 重驗通過**。按輸入逐份比較 witness 完全一致，並核對公開 root、price、block 和各階段的時間順序。

## 完整 pipeline 的排程

[中文版](full-pipeline-zh.png) · [英文版](full-pipeline.png) · [繪圖腳本](../../../scripts/plot_full_pipeline.py)

下圖採用 (d) 第 1 輪的主機時間戳。上半部放大前 36.4 ms，下半部列出全部 48 個 epoch。每個 prover 依序處理自己的請求，8 個 prover 分時使用同一張 H100。藍色長條涵蓋載入、CPU 求解、GPU 工作、驗證與寫檔，GPU 排程另見下方的 Nsight 圖。

![完整 pipeline 的工作分配](full-pipeline-zh.png)

## Solver 與超過 2× 的原因

保持單一 prover，直接量測 gnark ICICLE backend 的 `r1cs.Solve` 呼叫。使用相同 phased 排程、相同 16 CPU affinity，將 GOMAXPROCS 與 solver.WithNbTasks 一起設為 2 或 16。每批取 48 張的中位數，再對 8 批取中位數。

| 單一 prover | Solver 中位時間 | 每批平均 solver 時間的中位數 | 吞吐量 |
| --- | ---: | ---: | ---: |
| 2 threads，c1-t2 | 303.118 ms | 304.147 ms | 2.399 epochs/s |
| 16 threads，c1 | 171.689 ms | 171.534 ms | 3.546 epochs/s |

單張 solver 使用 8 倍的執行緒只快約 **1.77×**。在固定 16 CPU 下，同時處理多份工作可以利用單一 solver 平行效率遞減留下的 CPU 資源。逐期執行時，單一 prover 每張消耗約 1,642 CPU-ms，完整 pipeline 降到約 662 CPU-ms。這裡用各 prover 的 user + system CPU 時間，包含載入及驗證等工作。

把 prover 看成固定成本的單一階段時，才會得到兩階段理想重疊最多 2× 的直覺。本次同時改變了 prover 數量和 CPU 分配。以 (c8) 為例，一張請求的服務時間增加到 820.1 ms，平均約 7.75 個請求同時進行，因此每 105.8 ms 就能完成一張。單張等待更久，整批吞吐量卻提高。對 (d) 而言，包含排隊的平均 epoch latency 約 2.84 s，(a) 約 0.283 s。

## Eq. 6 可用的量測

repo 未附 Eq. 6 原式。以下保留兩種時間定義，避免把單張請求耗時與整批平均完成間隔混用。時間單位均為 ms，取 8 個批次統計量的中位數。

| k | 每個 prover threads | 單張服務時間 | proving 階段總時間 ÷ 48 | 固定每個 prover 2 threads 時的總時間 ÷ 48 | 固定 2 threads 時的 epochs/s |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 16 | 277.750 | 277.788 | 413.231 | 2.399 |
| 2 | 8 | 351.172 | 175.674 | 238.337 | 4.132 |
| 4 | 4 | 477.055 | 123.202 | 148.231 | 6.585 |
| 8 | 2 | 820.077 | 105.847 | 105.847 | 9.129 |

若以 T_P(k) 表示每期分攤的 proving 階段時間，使用 `span_ms_per_epoch = (max(end_ms) − min(prove_start_ms)) / 48`。這個值已反映並行度，不再除以 k。若表示一張請求的服務時間，使用 `service_mean_ms = mean(end_ms − prove_start_ms)`。兩者都涵蓋載入、solver、GPU proving、verify、proof 寫檔和 worker 通訊。純 Groth16.Prove 呼叫（包含 solver）另存為 `prove_mean_ms`。

設 M = 48，A 為整批準備時間，P 為整批 proving 時間。對有 barrier 的 (c)，批次耗時約為 A + P，另有少量排程成本。若資源競爭不變，理想重疊的下界為 max(A, P)。用 (c8) 的中位數估算，1000 / max(3.713, 105.847) 約為 9.45 epochs/s，接近 (d) 實測的 9.426。這是同批次規模的描述性檢查。

## Nsight Systems 與 §3.5

![H100 prover kernel 與 GPU context switch](timeline.png)

獨立短測 **531085**，hgpn01，單卡 H100、16 CPU、每組 16 epochs。使用 NVTX 界定暖機後的批次，按 PID 合併各 stream 的 CUPTI kernel 起訖區間。另以同一 PID 和 GPU context 配對 restore start、save end，計算每個行程被排程的區間。圖下方放大 (d) 第 530–562 ms，淺灰色為 kernel 起訖區間，彩色為該行程的 GPU context 排程時段。

| 指標 | (a) 1 × 16 | (d) 8 × 2 |
| --- | ---: | ---: |
| prover kernel 數 | 10,832 | 10,832 |
| 批次時間 | 4,419.185 ms | 1,771.720 ms |
| 至少一個 prover kernel 起訖區間覆蓋的時間比例 | 21.78% | 61.86% |
| 跨 PID 的 kernel 起訖區間重疊時間 | 0 ms | 935.989 ms |
| prover GPU context 排程區段數 | 16 | 750 |
| 跨 PID 的 context 排程重疊時間 | 0 ns | 0 ns |

(d) 共有 748 次相鄰 prover 排程區段的 PID 改變。Kernel 開始後可能暫停，再於後續時段繼續執行。本次追蹤支持 **time-slicing**。單一 prover 的 kernel 區間只覆蓋約 22% 的批次時間，表示有長段時間沒有 prover kernel。時間覆蓋率無法量出 kernel 執行期間的 SM occupancy 或峰值算力利用率。參考 [NVIDIA CUDA 12.4 併行執行說明](https://docs.nvidia.com/cuda/archive/12.4.1/cuda-c-programming-guide/index.html#concurrent-kernel-execution) 與 [Nsight Systems 的 GPU context switch 說明](https://docs.nvidia.com/nsight-systems/UserGuide/index.html#gpu-context-switch)。

**建議 §3.5 英文敘述**

> Multiple resident provers let CPU solving for one epoch proceed while another epoch uses the GPU. In a 16-epoch H100 trace, the GPU scheduled the eight prover processes in disjoint time slices. Kernel start-to-end intervals overlapped across processes, but the recorded GPU context intervals did not. With a fixed budget of 16 CPUs, the full pipeline delivered 2.684× the sequential throughput in a separate, unprofiled comparison.

初次 profiling（531054 的獨立步驟）只捕捉到 preparation。補錄用的 Go binary 在 EOF 後經 libc exit，讓 Nsight 寫完緩衝區。531082 驗證可捕捉所有 prover 的 kernel，531085 加上 GPU context switches，以上圖表採用後者。Nsight Systems 2024.5.1 提示 driver 支援 CUDA 13.0，採用其內附 12.6 tracing libraries。實驗使用 CUDA Toolkit 12.4。所有 profiler 結果排除於主表。

## 資料與重現

- [主要設定與輸入雜湊](protocol.json) · [計時原始批次](blocks.json) · [逐批統計](batches.csv) · [逐期計時與 proof SHA-256](epochs.csv.gz) · [統計摘要](statistics.json)
- [追蹤設定](profile-protocol.json) · [GPU 排程區間](context-slices.csv) · [Kernel 起訖區間](kernels.csv.gz) · [追蹤摘要](kernel-statistics.json)
- [正式計時 Slurm 紀錄](sacct-531054.txt) · [補錄](sacct-531082.txt) · [GPU context 追蹤](sacct-531085.txt)。三個 job 皆正常結束。以每 GPU 小時 50 SU 和兩張分配卡估算，共 34.56 SU，實際扣款以帳務系統為準。
- 本機完整資料在 `out/ablation-531054/` 和 `out/trace-531085/`。原始 Nsight 報告為 `out/trace-531085/kernels.nsys-rep`，這些路徑由 Git 忽略。

[建置與執行說明](../../../../README.md) · [英文報告](README.md)
