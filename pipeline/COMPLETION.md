# 成員 4：流水線優化與單卡／雙卡實測

分支 `feature/pipeline`，2026-11-28。**RTX 4090 的雙卡／單卡吞吐已提升至約 1.80×（固定 16 CPU），或 1.91×（雙卡搭配 32 CPU）**。
單卡 proposed 本身也提升到 13.35 epochs/s，沒有換成較慢的單卡作為主要分母。
Nano 5 已完成新的 async 實測；以較快的單卡 16 CPU 為分母，雙卡目前為 1.71–1.74×。
H100 的長批次補驗腳本已準備，尚待本輪 SU 上限由 10 提高至 15 的回覆，**尚未提交**。

## 方法與比較條件

baseline 仍是單卡、單 prover，逐 epoch 完成 Merkle → witness → prove → verify。
proposed 是 streams 前處理重疊＋跨 epoch 有界 queue＋常駐多 GPU prover 排程。
平行啟動是共用的初始化設定，與正式計時中的流水線排程不同。

本輪新增跨 stream 同步修補，讓 proving 可以使用 async launches；CUDA 等待改為 host sleep。
每個 prover 的 Go/solver budget 為 2，Linux affinity 限制整個配置實際可使用的 CPU IDs，
包含所有 prover 的所有 OS threads、前處理與排程。**名義 Go thread budgets 總和不等於實際 CPU 配額**。
baseline 與 proposed 使用相同同步修補、密碼學演算法、keys、輸入與 verification。

| 配置 | 活躍 GPU | 活躍 provers | 實際 CPU 配額 |
| --- | ---: | ---: | ---: |
| 單卡 proposed | 1 | 8 | 16 |
| 雙卡 proposed，固定 CPU | 2 | 每卡 12，共 24 | 16 |
| 雙卡 proposed，擴充 CPU | 2 | 每卡 8，共 16 | Y 區 32；Nano 5 24 |
| Nano 5 額外單卡對照 | 1 | 8 | 12 |

正式比較共用一個每卡 12-worker 的常駐 pool，選取不同子集合，避免每種配置另外載入 keys 耗盡 VRAM。
未被選用的 workers 保留 keys，不執行證明。每份 epoch 都重新 prove、verify，沒有 proof cache。

## 主要實測結果

單位為 **verified epochs/s 的中位數**；加速為逐組配對倍率的幾何平均，與直接相除中位數略有差異。

| 平台／條件 | 單卡 CPU | 單卡 proposed | 雙卡 CPU | 雙卡 proposed | 配對加速與 95% CI |
| --- | ---: | ---: | ---: | ---: | --- |
| RTX 4090，GPU 0＋2，固定 CPU | 16 | **13.348** | 16 | **23.824** | **1.7996× [1.760, 1.843]** |
| RTX 4090，GPU 0＋2，擴充 CPU | 16 | **13.348** | 32 | **25.466** | **1.9141× [1.887, 1.943]** |
| Nano 5 H100，固定 CPU | 16 | **9.595** | 16 | **16.389** | **1.7089× [1.628, 1.787]** |
| Nano 5 H100，擴充 CPU | 16 | **9.595** | 24 | **16.566** | **1.7375× [1.673, 1.803]** |
| Nano 5，每張 GPU 固定 12 CPU 的額外對照 | 12 | **8.881** | 24 | **16.566** | **1.8591× [1.841, 1.876]** |

最後一列使用較少 CPU 的單卡，**不能用它宣稱相對單卡 16 CPU 已達 1.86×**。
同樣地，32／24 CPU 結果是 CPU＋GPU 系統擴展，不能歸因於單獨增加 GPU。
事前的「接近兩倍」數值門檻為點估計 ≥1.8 且 CI 下界 >1；4090 固定 CPU 的原始值 1.7996418
略低於嚴格門檻，即使四捨五入顯示 1.800 也不改判定。4090 擴充 CPU 的配置通過。

Y 區每批 256 epochs；Nano 5 每批 48 epochs。兩者皆 N=1024、循環相同四份輸入、queue depth 48、
24 份 warmup，之後固定 8 個隨機順序區塊。各平台內每種配置處理相同工作量；
不同平台的批次大小、CPU 與硬體不同，不能用絕對吞吐比較 GPU 世代。
初始化不計時；I/O、witness 檢查、solver、proving、verification、寫檔、填入及排空均計時。

Y 區三項比較做 Holm 校正後 p=0.0234375。Nano 5 四項比較中，三項單卡→雙卡比較校正後 p=0.03125；
雙卡 24 CPU／雙卡 16 CPU 只有 1.0167×、CI [0.975,1.064]、p=0.5391，**無顯著改善**。
95% percentile bootstrap CI 使用 50,000 次重抽樣，是各別區間，沒有作 simultaneous CI 校正。
統計單位是完整 batch pair，沒有把 epochs 當作獨立樣本，也沒有中途看到 p 值就增減組數。

[4090 protocol／統計](../results/pipeline/scaling-20261128/y46-256-gpu02/)、
[H100 protocol／統計](../results/pipeline/scaling-20261128/nano5-507011/)。

![RTX 4090 long batches](../results/pipeline/scaling-20261128/y46-256-gpu02/three-way.png)

![H100 resource controls](../results/pipeline/scaling-20261128/nano5-507011/three-way.png)

## baseline 與第一輪結果也完整保留

4090 第一輪使用 GPU 0＋1，每批 64 epochs，同樣固定 8 組，得到以下結果；不能與上面的 256-epoch 批次混算配對倍率。

| 配置 | 吞吐中位數 | 對同輪 baseline 的配對加速 |
| --- | ---: | --- |
| 單卡 baseline，16 CPU | 3.769 | 1× |
| 單卡 proposed，16 CPU | 12.509 | 3.316× [3.246,3.387] |
| 雙卡 proposed，16 CPU | 18.597 | 4.756× [4.368,5.050] |
| 雙卡 proposed，32 CPU | 21.324 | 該項未列入同輪預先宣告比較 |

這輪雙卡／單卡為 1.434×（16 CPU）或 1.704×（32 CPU），保留所有較慢的區塊。
後續確認 GPU 1 的 current PCIe width 為 ×8，GPU 0／2 為 ×16，並測試較長批次。
新實驗同時改了 GPU pair 與批次大小，不能把全部改善歸因於單一因素。
探索中相同 256-epoch、32-CPU 雙卡配置由 GPU 0＋1 的 23.98 提升至 GPU 0＋2 的 25.37 epochs/s；
探索樣本未合併進正式 CI。

更早的完整 baseline／單卡／雙卡比較（blocking、12 epochs/batch）封存於
[FOUR_WORKER_RESULTS.md](FOUR_WORKER_RESULTS.md)。舊 H100 baseline 2.909 不是這輪重測值；
不拿它與新 H100 9.595／16.389 直接宣稱新的配對加速。

## 穩定性與成本

主要 4090 實驗的單卡／雙卡16CPU／雙卡32CPU 吞吐 CV 分別為 **2.04%／1.70%／0.95%**，
後半／前半吞吐比分別為 1.0065／1.0033／0.9922，皆通過 ±5% 的描述性檢查。
H100 四配置的後半／前半也都在 ±5% 內，但雙卡16CPU 的 CV 為 6.24%；這項檢查並不保證每批波動小於5%。
沒有跨日穩定性證據。

常駐 pool 的整體初始化＋warmup 在主要 Y 區實驗為 47.92 s，在 Nano 5 為 117.76 s。
這是整個比較 pool 的成本，不是獨立部署每個配置各自的 cold-start 成本。
多 keys 佔用較多 RAM／VRAM，增加 queue 並行度也提高個別 epoch latency；吞吐改善不等於單筆請求更快。

本輪 Nano 5 job **507011** 配置 2 GPU、24 CPU、80 GiB、265 s，COMPLETED，費用 **7.3611 SU**。
32 CPU 的申請在提交時就被拒絕，沒有 job allocation、沒有費用；系統限制為每張 GPU 最多 12 CPU。
原估餘額 206.7333 減本輪費用，估計剩 **199.3722 SU**；wallet 仍故障，非官方結餘。
已準備的長批次 job 最多 4 分鐘／6.6667 SU；若核准，本輪合計上限為 14.0278 SU，落在所詢問的 15 SU 內。
在回覆前不提交這個 job。

## 正確性與可重現性

三場已完成正式實驗共 **9,728 份**計時 proofs，取回後全部獨立 CPU 驗證；同一實驗不同配置的 witness bytes 完全相同。
重新計算統計、核對 keys 雜湊、逐 thread CPU affinity 及活躍 GPU/worker 數均通過。
另有 24 份真實 CPU proofs 驗證 worker pool 子集合的切換、重用與錯誤拒絕。
Compute Sanitizer 的 N=1024 async 測試為 0 errors；覆蓋範圍與修補細節見 [ASYNC_FIX.md](ASYNC_FIX.md)。

CPU profiling 的約 64% 採樣時間落在 gnark `solveR1C`（本機單 prover、2 Go threads 的診斷），
說明 solver 的 CPU 工作仍重要；不是把這個比例當作所有平台的端到端時間比例。
沒有更動 circuit、可信設定、密碼學演算法，也沒有省略驗證。

[全部原始數據索引、探索／失敗紀錄、資源帳務](../results/pipeline/scaling-20261128/README.md)。
大型 proof／witness 原檔與壓縮備份保存在本機 `out/scaling-20261128/`，不 commit；兩份專案 PDF 也不 commit。
Y 區與 Nano 的結果在逐檔 SHA-256 比對後清理，保留清理紀錄。

重現 4090 主比較（確認 GPU 0／2 閒置且 CPU 0–31 可用）：

```bash
CUDA_VISIBLE_DEVICES=0,2 python pipeline/scripts/three_way.py out/epochs-1024/*.json \
  --keys out/keys-1024 --out out/my-long-scaling --trials 8 --epochs 256 --seed 20261130 \
  --single-provers 8 --dual-provers-per-gpu 12 --gpu-safety async --queue-depth 48 \
  --timeout 120 --cuda-wait sleep --cpu-policy shared --worker-threads 2 \
  --shared-pool --system-scaling --system-provers-per-gpu 8 --scaling-only
python pipeline/scripts/verify_three_way.py out/my-long-scaling --keys out/keys-1024
python pipeline/scripts/plot_three_way.py out/my-long-scaling --title 'RTX 4090'
```

Nano 5 只在 Slurm 內執行；`scripts/nano5_scaling.sbatch` 重現 507011，最多 6 分鐘／10 SU。
`scripts/nano5_scaling_long.sbatch` 為待額度回覆的長批次驗證，最多 4 分鐘／6.6667 SU，無自動重提。
英文論文片段見 [paper/member4.tex](paper/member4.tex)。四卡實測已依使用者要求移出範圍。
