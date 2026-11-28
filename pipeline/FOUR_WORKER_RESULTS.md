# 歷史結果：四個 prover、blocking CUDA launches

此頁封存非同步 CUDA 優化前的正式實測；最新結果見 [COMPLETION.md](COMPLETION.md)。

2026-11-28，分支 `feature/pipeline`。兩個平台都已完成單卡 baseline、單卡 proposed、雙卡 proposed 的正式比較。
**單卡 proposed 已有明顯加速：RTX 4090 為 2.098×，Nano 5 H100 為 1.662×。**
這是常駐 workers 的端到端吞吐改善；初始化成本與單筆延遲另外列出。

## baseline 與 proposed

三組共用相同 inputs、keys、circuit、GPU kernels、資源清理修補與總 16 prover CPU threads。

| 配置 | GPU | Provers | 每 prover threads | 工作方式 |
| --- | ---: | ---: | ---: | --- |
| 單卡 baseline | 1 | 1 | 16 | Merkle → witness → prove → verify，完成後才處理下一個 epoch |
| 單卡 proposed | 1 | 4 | 4 | streams 前處理重疊＋epoch queue＋同卡四個 prover 交錯處理 |
| 雙卡 proposed | 2 | 4，平均每卡 2 個 | 4 | 相同四個 prover 平均分配至兩張卡 |

所有配置使用平行啟動；初始化與 warmup 不計入 throughput。
CPU 配額指各 worker 的 GOMAXPROCS／solver task budgets 總和；Nano 5 另有 Slurm 16-CPU affinity 限制。
前處理與 scheduler 的少量 CPU 工作皆包含在端到端時間。

之前每卡只放一個 prover，單卡前處理約 3 ms、proving 約 300 ms，單靠重疊前處理只能改善約 1%。
現在讓不同 epochs 的 CPU witness 檢查、solver 與 GPU proving 在多個程序間交錯，增加常駐 proof 並行度。
每個 worker 的 CUDA context／key／witness 獨立，worker pool 與 epoch queue 有界，全部 proofs 都驗證。
同卡不同 contexts 的 kernels 可能交錯執行；本研究沒有把它說成所有 kernels 同時佔用 GPU。

## 實測表

N=1024、固定四份快照、queue depth 8、4 warmups。每台固定 8 個隨機順序區塊，每種配置每批 12 epochs。
所有 workers 常駐；計時包含 I/O、witness 檢查、proving、verification、寫檔及批次 fill/drain。
每平台每配置 96 份計時 proof，共 288；兩個平台合計 **576 份**，取回後全部再次獨立 CPU 驗證。

| 平台 | 單卡 baseline | 單卡 proposed | 雙卡 proposed |
| --- | ---: | ---: | ---: |
| RTX 4090 工作機 | **3.241** | **6.849** | **8.612** |
| Nano 5 H100，job 506885 | **2.909** | **4.802** | **7.435** |

單位：verified epochs/s，表中為各配置吞吐的中位數。
以下加速是逐組配對後的幾何平均，與直接相除兩個中位數略有差異。

| 比較 | RTX 4090，加速與 95% CI | Nano 5 H100，加速與 95% CI |
| --- | --- | --- |
| 單卡 proposed／單卡 baseline | **2.098× [2.012, 2.194]** | **1.662× [1.625, 1.705]** |
| 雙卡 proposed／單卡 proposed | **1.269× [1.202, 1.335]** | **1.495× [1.370, 1.585]** |
| 雙卡 proposed／單卡 baseline | **2.662× [2.619, 2.708]** | **2.485× [2.263, 2.657]** |

每項比較的 8 組全部加速。精確雙尾配對置換檢定 raw p=0.0078125；
每平台三項比較做 Holm 校正後皆為 **p=0.0234375**。50,000 次 percentile bootstrap 的各別 95% CI
下界均超過 1.05，通過預先設定的實務加速門檻。CI 未作 simultaneous-interval 校正。
統計單位是完整 batch pair，沒有把 12 個 epochs 當成 12 個獨立樣本。

[RTX 4090 原始統計](../results/pipeline/three-way-20261128/y46/statistics.json)、
[H100 原始統計](../results/pipeline/three-way-20261128/nano5/statistics.json)。

![RTX 4090 complete comparison](../results/pipeline/three-way-20261128/y46/three-way.png)

![H100 complete comparison](../results/pipeline/three-way-20261128/nano5/three-way.png)

## 穩定性、啟動及延遲的限制

配對加速在每組都成立，但絕對吞吐仍有時間變動。事前另列的描述性穩定檢查是
「後半段／前半段幾何平均吞吐在 ±5% 內」；下表保留未通過的項目，不以顯著加速代替穩定性檢查。

| 平台／配置 | 吞吐 CV | 後半／前半 | ±5% 檢查 |
| --- | ---: | ---: | --- |
| RTX 4090 baseline | 0.78% | 1.0086 | 通過 |
| RTX 4090 單卡 proposed | 6.53% | 1.0687 | **未通過** |
| RTX 4090 雙卡 proposed | 2.23% | 1.0086 | 通過 |
| H100 baseline | 3.41% | 0.9982 | 通過 |
| H100 單卡 proposed | 0.94% | 1.0136 | 通過 |
| H100 雙卡 proposed | 10.03% | 1.0866 | **未通過** |

因此可以主張本次八組中穩定有加速方向，不能主張所有配置的絕對吞吐波動都小於 5%，也沒有跨日保證。

| 平台 | 啟動＋warmup，baseline／單卡 proposed／雙卡 proposed | 批內平均 epoch 延遲的中位數，對應三配置 |
| --- | --- | --- |
| RTX 4090 | 6.47／16.44／16.38 s | 309／937／734 ms |
| H100 | 10.43／27.04／27.68 s | 344／1372／874 ms |

多 worker 的記憶體與啟動成本較高：各配置 worker RSS 合計峰值，baseline 約 1.6–1.7 GiB，
proposed 約 6.2–6.3 GiB；本實驗同時保留三組 runtime，因此整場 job 的常駐記憶體更多。
吞吐改善不表示單筆 latency 下降；一次性小批次須把啟動時間算回去。本方法適合常駐服務及連續 epochs。

[RTX 4090 階段均值](../results/pipeline/three-way-20261128/y46/stages.png)、
[H100 階段均值](../results/pipeline/three-way-20261128/nano5/stages.png) 是每個 epoch 的 service time，
排除排隊，不能直接相加推算整批流水線完成時間。
兩平台 CPU、排程與執行環境不同；絕對 throughput 不能單獨當成 GPU 世代效能排名。

## 實作與調參驗證

- 保留並整合成員 1／2／3：可重用 pinned buffers、事件同步、正確 root patch、bounded epoch queue、常駐真實 ICICLE provers。
- 新增 `--provers-per-gpu`。單卡調參固定總 16 threads，探索 1／2／4 workers 各三次，吞吐中位數約 3.3／4.9／6.6 epochs/s；選定四個 workers 後才做獨立八組正式測試。
- 修補同卡多程序初始化配置競爭：gnark 原本的 ICICLE warmup 各配置一半 free VRAM，造成 AllocationFailed。現在每程序先配置 64 MiB、釋放、同步、銷毀 stream，再使用真實 proof warmup。
- baseline 與 proposed 都套用相同的 bounded warmup、NTT streams 與 MSM events／streams 清理；只修補本機副本／Go overlay，原始來源經 SHA-256 檢查。
- 修補 Nano 5 step-local GPU 編號與裝置檔編號的對應，以 CUDA UUID 指派每個 worker；預檢失敗時先停止，不載入大量 keys。
- `test_devices.py`、`test_runtime.py` 通過；24 份真實 CPU proofs 驗證多 worker 重用與錯誤拒絕。另有 8 份同卡雙 prover GPU smoke proofs 獨立驗證。
- 主比較 576 份、調參 144 份 proof 全部獨立 CPU 驗證；三配置 witness bytes 相同。統計重新計算與 keys／來源 SHA-256 核對通過。

[資源修補細節](LIFETIME_FIX.md)、[全部 protocol／調參／失敗紀錄](../results/pipeline/three-way-20261128/README.md)。
沒有替換 circuit、減少驗證、快取 proof，或重用舊 proof 冒充新的工作量。

## Nano 5 費用與清理

| Job | 結果／原因 | 配置秒數，均配置 2 GPU | SU |
| --- | --- | ---: | ---: |
| 506820 | GPU 裝置編號初始化失敗，無計時結果 | 32 | 0.8889 |
| 506835 | CUDA 預檢發現只看到一張卡，立即停止 | 2 | 0.0556 |
| 506852 | NVML minor-number 查詢欄位不支援，改採 XML | 1 | 0.0278 |
| 506876 | 新四-worker 配置的載入成本超出 112 秒保護上限；僅完成 5/8 組，不作正式統計 | 115 | 3.1944 |
| 506885 | **完整八組，COMPLETED** | **142** | **3.9444** |
| 合計 | | **292** | **8.1111** |

最初設定 5 SU；新增單卡多 prover 優化後，最後一個完整 job 需要三分鐘，提交前已說明本輪上限調整為 9.1667 SU。
實際本輪 8.1111 SU，含全部失敗／超時。累積估算 20.6667 SU，以使用者先前提供的 227.4 SU 推算剩餘
**206.7333 SU**。wallet 仍故障，這不是官方結餘。使用 root job 的 ElapsedRaw 計算，不把 steps 重複相加。

[Slurm 帳務](../results/pipeline/three-way-20261128/accounting.txt)、[計算明細](../results/pipeline/three-way-20261128/usage.json)。
Y 區兩次部署均已在結果取回與驗證後清除，未刪除其他檔案；[清理紀錄](../results/pipeline/three-way-20261128/y46-cleanup.txt)。
Nano 5 的本輪輸出亦已在 1,215 個檔案與本機備份 SHA-256 比對一致後清理，最終 queue 沒有 jobs；
[清理紀錄](../results/pipeline/three-way-20261128/nano5-cleanup.txt)。
所有 PDF、keys、proof／witness 本體不納入 commit。

## 重現與第 4 項交付

先依 [README](README.md) 建置 GPU backend 與來源 overlay，準備相同 N=1024 keys／snapshots。
在授權的雙卡工作機執行（GPU 必須閒置）：

```bash
CUDA_VISIBLE_DEVICES=0,1 python pipeline/scripts/three_way.py out/epochs-1024/*.json \
  --keys out/keys-1024 --trials 8 --epochs 12 --out out/my-three-way
python pipeline/scripts/verify_three_way.py out/my-three-way --keys out/keys-1024
python pipeline/scripts/plot_three_way.py out/my-three-way --title 'My workstation'
```

Nano 5 在登入節點編譯 sm_90 版本，實測只用 `sbatch pipeline/scripts/nano5_three_way.sbatch`。
先確認額度，單 job 最多三分鐘／5 SU；沒有自動重提。不要在登入節點執行 CUDA 預檢或 benchmark。

本次範圍包含端到端程式、streams 與 epoch 排程、單卡／雙卡比較、階段 CSV／圖表、正式配對統計、
驗證工具與英文論文片段 [paper/member4.tex](paper/member4.tex)。
先前的初始化 ablation／前處理 Nsight 實測保留於 [歷史紀錄](SCALING_STARTUP_HISTORY.md)，
不與本次吞吐量混算。團隊全文、作者資料與海報仍由各成員整合。
