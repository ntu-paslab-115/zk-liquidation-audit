> 本頁保留完整三配置實測之前的紀錄。最新單卡 baseline／單卡 proposed／雙卡 proposed 比較請見 [COMPLETION.md](COMPLETION.md)。

# 成員 4：單卡／雙卡實作與驗收

分支 `feature/pipeline`。本輪已完成常駐多 GPU 排程的穩定性修補、冷啟動優化、
Y 區 1／2 GPU 實測、H100 最終版本驗證、階段圖與英文論文片段。
依 2026-11-28 更新的交付範圍，本模組以單卡／雙卡為限。

## 單卡 baseline、單卡 proposed、雙卡 proposed

baseline 定義為整合後的循序版：每個 epoch 依序做 Merkle、witness、prove、verify，
全部完成才處理下一個 epoch；仍重用 worker 與 key，並使用相同的 CUDA 資源清理修補。
proposed 啟用 Merkle／witness streams 重疊與跨 epoch 流水線；雙卡版另有兩個獨立 prover。

| 配置 | RTX 4090 同機、最終修補版吞吐中位數 | 比較用途 |
| --- | ---: | --- |
| 單卡 baseline，循序，1 × 16 threads | **尚未量測** | 評估加入流水線的效果 |
| 單卡 proposed，1 × 16 threads | **3.41298 epochs/s** | 已啟用流水線的單卡配置 |
| 雙卡 proposed，2 × 8 threads | **6.12069 epochs/s** | 相對單卡 proposed 為 **1.78996×** 配對加速 |

因此，1.790× 是 proposed 的單卡→雙卡 scaling，不能寫成相對單卡循序 baseline 的加速。
這輪最新資料中的 `2gpu-dedicated-8t` 也不是單卡 baseline：它用了兩張卡，且只有 8 prover threads。

歷史資料另有以下比較，只供理解先前量測，不併入上表：

- RTX 4080 SUPER 舊版：單卡 baseline **3.16569**、單卡 proposed **3.15999 epochs/s**，
  比值 **0.9982×**，當時沒有可辨識的端到端提升；每配置 3 批。
- H100 第一輪舊版：單卡 baseline **3.13009**、單卡 proposed **3.21041**、
  雙卡舊 dedicated pipeline **3.30117 epochs/s**。baseline 只有 1 批，其餘各 2 批，
  且雙卡仍只有一個 prover，不能代表目前的雙 prover proposed。

[RTX 4080 SUPER 原始數據](../results/pipeline/rtx4080s-gpu-n1024/comparison.json)、
[H100 第一輪原始數據](../results/pipeline/nano5-504390/comparison.json)。
完整三配置的公平比較尚需在同機、同版、相同總 CPU 配額下量測單卡 baseline，並與兩個 proposed 配對重跑。

## 最終版本的結果

Y 區 paslab46：Threadripper PRO 5975WX、使用 2 張 RTX 4090，Ubuntu 22.04、driver 580.159.03。
CUDA 12.4.131 編譯 sm_89，執行時使用主機 CUDA runtime 12.9.79。
N=1024、相同四份快照與 proving key、queue depth 4、GPU ICICLE、每個 proof 均 verify。
固定 8 個隨機順序區塊，每種配置每批 24 epochs；總 prover CPU threads 在主要比較中固定 16。
同一比較的 workers 全部常駐，初始化／warmup 排除於穩態時間，批次 fill/drain、I/O、交接與驗證均計入。

| 配置 | Provers × CPU threads | 吞吐中位數（epoch/s） |
| --- | --- | ---: |
| 1 GPU shared | 1 × 16 | **3.41298** |
| 2 GPU shared，最終配置 | 2 × 8 | **6.12069** |
| 2 GPU dedicated，歷史配置控制 | 1 × 8 | 3.18127 |

主要 1→2 GPU 比較：配對幾何平均 **1.78996×**，percentile bootstrap 95% CI **[1.77065, 1.80896]×**，
精確雙尾配對置換檢定 **p=0.0078125**。8 組全部加速，通過預先固定的 p<0.05、CI 下界>1.05× 門檻。
比較的統計單位是整批，而非把批內 epochs 當成獨立樣本。

雙卡吞吐變異係數 **1.35%**；後半段／前半段幾何平均吞吐為 **1.01146**，通過事前設定的 ±5% 描述性穩定檢查。
單卡對應比值 **1.00122**，也沒有出現先前隨證明次數持續變慢的情形。
這是本次固定測試期間的結果，沒有把它說成跨日保證；修補的是可辨識的資源生命週期問題。

![Final throughput and stability](../results/pipeline/step4-completion/y46-final/stability.png)

![Final GPU scaling and stage means](../results/pipeline/step4-completion/y46-final/scaling-and-stages.png)

[原始統計](../results/pipeline/step4-completion/y46-final/statistics.json)、
[穩定性數據](../results/pipeline/step4-completion/y46-final/stability.json)、
[protocol／來源與 binary 雜湊](../results/pipeline/step4-completion/y46-final/protocol.json)。
所有 3 種配置合計 **576 份 proof**，取回後再用 CPU verifier 全部驗證成功。

對 dedicated-8t 的次要比較為 1.92269×，但它只使用 8 prover threads；
因此正式主結果採固定總 CPU 配額的 **1.790×**，不把較大的次要倍率當作純 GPU scaling。

## 逐一啟動／平行啟動是什麼

這項對照改變的是正式處理資料之前的準備方式，兩邊的正式批次都採雙卡 proposed 流水線：

- `--startup serial`：等前處理 worker 準備好，再啟動並等待 GPU0 prover 讀完 key，
  然後啟動並等待 GPU1 prover；各 prover 的 warmup 也逐一完成。
- `--startup parallel`：先啟動所有 workers，讓它們同時建立環境、讀 keys，
  再等待全部就緒；不同 prover 的 warmup 可以同時進行。

這與 `--mode serial/pipeline` 不同；後者決定正式批次內各 epoch 是否能重疊。
3.413／6.121 epochs/s 排除啟動與 warmup；以下 20.180／11.106 秒則包含啟動、warmup 與整批 12 epochs。
兩個加速比測量不同範圍，不能互相替代或相乘。

最終修補版在同一雙 RTX 4090 主機，固定 6 組、每批 12 epochs，比較逐一啟動與平行啟動。
兩版都是 2 provers × 8 threads；每次重新建立程序與 CUDA contexts。磁碟 page cache 沒有刻意清除，
「冷啟動」指新程序，不是冷磁碟快取。key generation 不計入，但讀 key、warmup、完成整批證明都計入。

| 指標，中位數 | 逐一啟動 | 平行啟動 |
| --- | ---: | ---: |
| 啟動＋warmup | 18.142 s | **9.048 s** |
| 啟動至完成 12 epochs | 20.180 s | **11.106 s** |

整體配對加速 **1.81819×**，95% CI **[1.81491, 1.82135]×**，p=**0.03125**，6 組全部較快。
全部 **144 份 proof** 再次以本機 CPU 驗證。
[冷啟動原始資料](../results/pipeline/step4-completion/y46-cold-final/statistics.json)。

![Final fresh-process startup comparison](../results/pipeline/step4-completion/y46-cold-final/cold-start.png)

## 為何先前數據會持續降速

找到並修補 gnark v0.14／ICICLE v3.2.2 的三處資源清理缺漏：
NTT streams、MSM reduction event、分塊 MSM 提早返回時的 streams/events。
修補只作用於本專案的副本／Go build overlay，不修改 Go module cache、circuit 或密碼學演算法。
完整原因、來源 SHA 檢查、CUDA 官方依據與重現步驟見 [LIFETIME_FIX.md](LIFETIME_FIX.md)。

同樣 2 次 warmup＋12 次證明的 Nsight 成功 API 記錄：

| 資源建立數 − 釋放數 | 修補前 | 修補後 |
| --- | ---: | ---: |
| CUDA streams | 84 | 2 |
| CUDA events | 112 | 1 |

再延長至 2 次 warmup＋64 次證明，差值為 **1 stream、0 events**，沒有隨證明數線性增加。
這是 API 追蹤證據，含初始化／程序終止時尚存的資源，沒有冒稱為完整 memory-sanitizer 證明。
[12 次記錄](../results/pipeline/step4-completion/lifetime-fix/nsys-api-lifetimes.json)、
[64 次記錄](../results/pipeline/step4-completion/lifetime-fix/nsys-api-lifetimes-long.json)。

**先前 H100 的 2.475×，以及本輪清理前 H100 2.392×／Y 區 2.214×，均保留為歷史診斷資料，
不再作為最終穩態加速結論。** 單 worker 累積資源較快，會放大多 worker 的表面倍率。
修補後主要結果 1.790× 雖較小，基準更穩定，適合放入正式論文。

## 第 4 項交付對照

| PDF 的要求 | 交付與驗收 |
| --- | --- |
| 把成員 1／2／3 接成真實端到端程式 | 已完成；Merkle → witness → ICICLE proof → verify |
| CUDA streams、event join、pinned buffers | 已完成；原有 7 項 CTest 通過，另有實際 CUPTI kernel 時序 |
| 跨 GPU 與跨 epoch 排程 | 已完成；dedicated/shared、bounded queue、獨立程序／device 指派 |
| Nano 5 H100 跑通 | 最終修補版 job **504659**，N=1024，4 份計時 proof 驗證成功 |
| 階段拆解、吞吐量 | 最終版 CSV、host trace、PNG、配對統計與穩定性數據均已交付 |
| 單卡／雙卡 proposed 實測 | 同機、固定總 CPU 配額，已完成 8 組配對比較 |
| 單卡 baseline／單卡 proposed／雙卡 proposed | 同機最終版尚缺單卡循序 baseline；舊版結果另列，不混用 |
| 冷啟動與長時間降速改善 | 平行啟動已驗證；資源生命週期修補通過長批次測試 |
| 本模組英文方法／結論、build/run scripts | `paper/member4.tex`、README 與 `scripts/` 已備妥 |

Nsight 在本機四個 N=65536 前處理 epochs，觀察到 Merkle／witness kernels 在不同 streams 上重疊，
累計交集 642.978 微秒。這只是前處理，沒有宣稱完成 N=65536 的 Groth16 proving。
[全部四個 epochs 的 GPU 時序圖](../results/pipeline/step4-completion/profile/cuda-timeline.png)。

最終修補版的 576 份 scaling proof、144 份冷啟動 proof、76 份本機 profiling proof、4 份 H100 proof，
合計 **800 份計時 proof** 均獨立 CPU 驗證成功。另有原有 CTest 7/7、12 份端到端 proof、
24 份常駐多 worker proof，以及平行 readiness／啟動失敗程序回收測試。

## 額度與磁碟

| 本輪 Nano 5 job | 用途 | 配置時間 | GPU 數 | 估算 SU |
| --- | --- | ---: | ---: | ---: |
| 504640 | 清理前 1／2 GPU 對照與遙測 | 162 s | 2 | 4.5000 |
| 504659 | 最終版 N=1024 相容性短測試 | 10 s | 2 | 0.2778 |
| 合計 | | **172 s** | | **4.7778** |

本輪仍低於 5 SU，沒有自動重提或為顯著性追加批次。累積估算 12.5556 SU，
由使用者先前回報的 227.4 SU 推算剩餘 **214.8444 SU**；wallet 故障，這不是官方結餘。
結束時 `squeue --me` 為空。[Slurm 帳務](../results/pipeline/step4-completion/final-accounting.txt)、
[用量計算](../results/pipeline/step4-completion/usage.json)。

H100 的最後短測試只驗證最終版本的正確性與相容性，**不是清理後的 H100 雙卡統計實驗**。
正式穩態倍率採 Y 區的修補後結果；若需要新的 H100 配對倍率，須另外安排預算。

Y 區只部署必要 binaries、函式庫、keys、快照，起始約 250 MB。
全部結果取回並驗證後，已刪除本次建立的 `/home/yuhan/zkla-step4-20261127`，
沒有刪除其他使用者或既有檔案。[清理紀錄](../results/pipeline/step4-completion/y46-cleanup.txt)。
兩個遠端連線皆已關閉。需求 PDF、proof/witness 本體與 keys 都沒有納入 commit。

## 重現單卡／雙卡結果

依 README 準備相同環境、快照及 keys，在授權的實驗室主機執行：

```bash
bash pipeline/scripts/lab_scaling.sh out/lab-scaling-final
```

腳本固定 8 組、每批 24 epochs，1／2 卡各配置 16／8 prover threads，固定總 CPU 配額。
會驗證所有 proof、比較 witness、記錄遙測並產生 scaling／階段圖；GPU 不足或有人使用時拒絕執行。
此腳本比較 proposed 的 GPU 數，不包含單卡循序 baseline。

重跑冷啟動比較（授權的實驗室主機）：

```bash
python pipeline/scripts/cold_start.py out/epochs-1024/*.json --keys out/keys-1024 \
  --gpus 0,1 --trials 6 --epochs 12 --prover-threads 8 --out out/cold-final
```

團隊全文、camera-ready 作者資料及海報還需其他成員整合；本次交付的是成員 4 可直接合併的英文片段與圖表。
