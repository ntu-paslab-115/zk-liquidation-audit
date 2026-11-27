# 雙 GPU proving 排程優化與配對實測

> 歷史量測：舊倍率受 CUDA 資源未釋放的累積影響，不再作為最終穩態結論。修補後的統計與驗收狀態見 [COMPLETION.md](COMPLETION.md)。

2026-11-27，Nano 5 job **504437**，節點 **hgpn18**。在相同 **2 張 H100、16 CPU、24 GB RAM** 配置下，
將原本專做前處理的 GPU 也加入 proving pool，得到 **2.475× 配對幾何平均吞吐加速**。
固定 10 組測試全部加速，配對 percentile bootstrap 95% CI 為 **[2.068, 2.919]×**，
雙尾精確配對置換檢定 **p=0.001953125**，通過實驗前設定的門檻。
此結論適用於本次節點內、N=1024、常駐 workers 的測試；吞吐量與加速幅度存在時間變動，沒有測得跨日或跨機器的穩定性。

程式在量測前已提交為 `794c943`，分支為 `feature/pipeline`。
[預先記錄的實驗規則](../results/pipeline/optimization-validation/predeclared-plan.json) 與
[遠端實際 protocol](../results/pipeline/nano5-paired-504437/protocol.json) 保留執行順序和來源雜湊。
原始數據、每批摘要、逐 epoch CSV、host trace 與驗證紀錄位於
[`results/pipeline/nano5-paired-504437/`](../results/pipeline/nano5-paired-504437/)。

## 為何修改這個地方

前次 [H100 初步量測](NANO5_RESULTS.md) 顯示前處理只有約 4 ms，proving 約 285–301 ms。
舊配置讓 GPU0 專做很短的 Merkle/witness，只有 GPU1 執行 proof，額外 GPU 沒有增加主要瓶頸的處理能力。

`pipeline/run.py` 現在提供以下兩種配置：

| 配置 | GPU0 | GPU1 | Prover 的 CPU 配額 |
| --- | --- | --- | --- |
| `--placement dedicated`，修改前 | Merkle + witness | Prover 0 | 1 × 16 threads |
| `--placement shared`，修改後，預設 | Merkle + witness、Prover 0 | Prover 1 | 2 × 8 threads |

兩個 prover 使用獨立程序與 `CUDA_VISIBLE_DEVICES`，共用同一份 proving key，但各自載入。
有空的 prover 從 bounded queue 取得下一個 epoch；每個 epoch 有自己的 witness/proof 檔案。
前處理沿用 pinned buffers、CUDA streams 和 event join，沒有變更成員 1–3 的數學運算或 circuit。
`Runtime` 讓 workers、CUDA contexts 與 keys 常駐，可以完成多個批次而不用反覆啟動和載入。

這是 **GPU 工作分配與 CPU threads 分配一起調整**的端到端效果。兩版總 prover threads 都是 16；
不是純 CUDA kernel 加速，也不能把超過 2× 的結果解讀成雙卡相對單卡的 superlinear scaling。
前次 job 使用不同節點、8 threads/prover，不能與此次數字直接組成配對比較。

## 固定實驗方法

- 兩版皆使用 GPU ICICLE、pipeline mode、overlap 前處理、queue depth 4、同一 keys 和四份 N=1024 健康快照。
- 每批 12 epochs；每組各執行一批 before/after，共 **10 組、240 個計時 proof**。
- Seed `20261127` 在執行前決定每組 AB/BA 順序；沒有因為顯著或不顯著而提前停止、刪除批次或挑選最佳批次。
- 每個 runtime warmup 共 2 個 epoch，涵蓋所有 prover。兩版 workers 在測試開始前全部啟動，保持常駐；
  沒有同時執行兩版的計時批次。閒置版的 workers 仍佔有 context/key 記憶體。
- `CUDA_LAUNCH_BLOCKING=1` 只套用於 ICICLE prover，保留成員 3 的相容性措施；前處理使用原本的非同步路徑。
- 計時包含 JSON/input 讀取、前處理、檔案交接、CPU solver、GPU proving、verify、proof 寫檔、批次 fill/drain。
  Key setup、程序啟動及 warmup 不在 throughput 內，另存於 `startup.json`。
- 成功條件預先固定為：完成全部 10 組、雙尾精確配對 p < 0.05，且 95% CI 下界 > 1.05×。

統計單位是**整批**，不是把同一批內的 12 epochs 當成 12 個獨立樣本。
對每組 `log(after throughput / before throughput)` 求平均再取 exp，得到配對幾何平均加速比。
精確檢定列舉全部 `2^10` 個組內標籤交換；以 50,000 次整組重抽樣計算 percentile bootstrap 區間。
實作的 p 值已與 [SciPy paired sample permutation test](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.permutation_test.html)
交叉核對；區間採 [percentile bootstrap](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.bootstrap.html)，並非 BCa。

## 修改前後結果

| 指標 | 修改前 dedicated | 修改後 shared |
| --- | ---: | ---: |
| GPU 配置數 | 2 | 2 |
| Proving workers | 1 | 2 |
| Prover threads 合計 | 16 | 16 |
| 吞吐中位數（epoch/s） | **1.9795** | **4.8222** |
| 吞吐 min–max（epoch/s） | 1.1003–3.1249 | 3.5312–5.7998 |
| 計時 proof 數 | 120 | 120 |
| 啟動與 warmup（秒，單次觀察） | 9.965 | 27.489 |

上表是兩版各自的中位數；**2.475× 是配對比值的幾何平均，不是兩個中位數相除**。
新配置需要載入兩個 prover，冷啟動較慢，不能將穩態收益直接套用到只有少量 epochs 的單次執行。

| 配對 | 執行順序 | Before epoch/s | After epoch/s | 配對加速比 |
| ---: | --- | ---: | ---: | ---: |
| 1 | After → Before | 3.1249 | 5.7998 | 1.8560× |
| 2 | Before → After | 2.9234 | 4.0483 | 1.3848× |
| 3 | After → Before | 2.6325 | 5.6567 | 2.1488× |
| 4 | Before → After | 2.2930 | 5.3990 | 2.3545× |
| 5 | After → Before | 2.0082 | 5.0455 | 2.5124× |
| 6 | Before → After | 1.9507 | 5.0102 | 2.5684× |
| 7 | Before → After | 1.6843 | 4.6342 | 2.7514× |
| 8 | After → Before | 1.2638 | 3.5312 | 2.7942× |
| 9 | After → Before | 1.1909 | 4.1957 | 3.5232× |
| 10 | After → Before | 1.1003 | 4.1766 | 3.7959× |

![Paired throughput, time trend and speedup](../results/pipeline/nano5-paired-504437/paired-comparison.png)

所有組別的方向一致，最小觀察加速為 **1.385×**。不過 baseline 從 3.1249 降到 1.1003 epoch/s，
optimized 也有波動；**加速方向穩定，不代表倍率或絕對速度固定**。未鎖 clocks、沒有獨佔整台節點，
也沒有量測足以辨識降速原因的 CPU/GPU 遙測，不能指定原因為 thermal throttling 或其他工作。
這些時間變動及相鄰批次可能的相依性，限制了 bootstrap CI 的解讀；CI 不是未來執行的保證或預測區間。
隨機順序配對降低執行先後的偏差，但沒有取代跨節點／跨時段重複實驗。

逐 epoch 階段中位數（每版 120 個 epoch，完整原始值保留在 CSV）：

| 階段，ms | Before | After |
| --- | ---: | ---: |
| Host 前處理及交接 | 3.875 | 3.915 |
| Go witness 載入／檢查 | 14.573 | 14.578 |
| Prove（CPU solver + ICICLE） | 476.978 | 385.328 |
| Verify | 0.742 | 0.737 |
| 單個 epoch latency，含內部排隊 | 1802.116 | 762.006 |

吞吐提升主要來自同時處理多個 proof；前處理時間沒有改善。CPU threads 配置、每份 proof 的耗時與時間變動也影響結果，
本次未另外執行「單 prover 8 vs 16 threads」ablation，因此不能把所有差異歸因於 GPU 數量。

## 正確性與額度

- 原有 CTest **7/7**、12 份端到端真實 proof 測試通過。
- 新增常駐多 prover 測試：3 批共 **24 份真實 proof**，確認兩個 worker 都收到工作、PID 保持不變，並拒絕不健康輸入。
- 遠端 **240/240** 個計時 proof 通過驗證，取回後再以本機 CPU verifier **240/240** 重新驗證。
- **120 組**對應 witness 逐位元組一致；每個 optimized 批次都實際使用兩個 prover。
- 統計測試涵蓋零效果、不完整實驗及與 SciPy 精確檢定的一致性；實際結果也再次核對。
- [本機驗證與 artifact SHA-256](../results/pipeline/nano5-paired-504437/local-validation.json)；
  [程式測試紀錄](../results/pipeline/optimization-validation/)。Proof/witness 本體留在忽略的 `out/`，沒有把 keys 納入版本控制。

只有一個新增 job，`ACD115218 / dev`，2 GPU，3 分鐘硬上限；沒有自動重試或額外計費實驗。
Slurm root job `ElapsedRaw=134`，狀態 `COMPLETED`，exit `0:0`。
依課程費率估算 `134 × 2 × 50 / 3600 = 3.7222 SU`，低於本輪 **5 SU** 上限。
加上先前 4.0556 SU，累積估算 **7.7778 SU**；由使用者回報的 227.4 SU 推算剩餘 **219.6222 SU**。
`wallet` 仍無法提供結餘，這不是官方帳戶餘額。結束時 `squeue --me` 為空。
[Slurm 帳務與佇列](../results/pipeline/nano5-paired-504437/accounting-and-queue.txt)、
[SU 計算](../results/pipeline/nano5-paired-504437/usage-summary.json)。

## 重現與使用

已備妥 binaries、keys 和四份快照的雙卡環境，可直接使用新配置：

```bash
source prover/env_icicle.sh
python pipeline/run.py out/epochs-1024/*.json --keys out/keys-1024 \
  --backend gpu --prover out/pipeline_prover_gpu --gpus 0,1 \
  --placement shared --prover-threads 8 --queue-depth 4 \
  --epochs 120 --out out/shared-run
```

上述是一般雙卡機器的執行命令；Nano 5 工作負載必須透過 Slurm。
遠端路徑 `/work/yuhan0916/zkla-pipeline-20261127` 已備妥環境；需重跑時先確認餘額，再手動提交一次：

```bash
sbatch pipeline/scripts/nano5_optimized.sbatch
```

該 job 執行 `paired_benchmark.py`，固定 10 組、每批 12 epochs，最多 5 SU。
本機統計測試與重新繪圖不需要遠端 GPU 額度：

```bash
python -m pip install -r pipeline/requirements-analysis.txt
python pipeline/tests/test_statistics.py
python pipeline/scripts/plot_paired.py results/pipeline/nano5-paired-504437
```

目前只驗證到 2 GPU、N=1024；4 GPU scaling 與更大 circuit 需要在允許的硬體和預算下另外量測。
報告可使用以下文字：

> On a fixed allocation of two H100 GPUs and 16 CPUs, assigning a proving worker to the preparation GPU
> increased steady-state end-to-end throughput by a paired geometric mean of 2.475× over the dedicated
> preparation configuration (10 randomized-order batch pairs; percentile bootstrap 95% CI [2.068, 2.919];
> exact paired two-sided p = 0.00195). All 240 timed proofs were verified remotely and reverified locally.
> Each pair favored the shared configuration, although throughput drifted during the session.
> These within-node results combine GPU worker placement and CPU thread allocation; they do not establish
> cross-session stability, cold-start speedup, or one-to-two-GPU scaling.
