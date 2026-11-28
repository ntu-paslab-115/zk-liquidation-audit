# 三配置完整比較（2026-11-28）

最終主比較：同一主機、N=1024、相同四份快照／keys、總 16 prover threads、queue depth 8、
平行啟動、4 warmup proofs。固定 8 個隨機順序區塊，每個配置每批 12 epochs。
計時包含讀寫、驗證、排程與 fill/drain，排除初始化／warmup。

| 配置 | GPU 數 | Provers | 每 prover CPU threads | 排程／前處理 |
| --- | ---: | ---: | ---: | --- |
| `1gpu-baseline` | 1 | 1 | 16 | serial／serial |
| `1gpu-proposed` | 1 | 4 | 4 | pipeline／overlap |
| `2gpu-proposed` | 2 | 4，每卡 2 | 4 | pipeline／overlap |

三項預先規劃的配對比較採 log speedup 幾何平均、50,000 次 percentile bootstrap 95% CI、
精確雙尾配對置換檢定，並對每個平台的三個 p 值做 Holm 校正。
95% CI 是各比較的區間，未做 simultaneous-CI 校正。
另列「CI 下界 > 1.05」的實務門檻。統計單位是 batch pair，不是批內 epoch。
配對加速與絕對吞吐波動分開報告；`stability.json` 保留未通過 ±5% 描述性檢查的結果。

## 最終資料

- `y46/`：RTX 4090 正式四-prover 方案，8 × 3 × 12 = 288 份計時 proof。
- `nano5/`：H100 正式四-prover 方案，job 506885，另 288 份計時 proof。
- 各目錄 `protocol.json`、`blocks.json`、`statistics.json`、逐批 CSV／trace、GPU telemetry、worker health 與 startup 記錄。
- `offline-validation.json`：全部 288 份 proof 的獨立 CPU 驗證、逐份 SHA-256、witness bytes 一致及統計重算結果。
- `resources.json`、`stage-means.json`：從上述原始資料彙整的記憶體／延遲與階段時間。
- `accounting.txt`、`usage.json`：所有 Nano 5 root jobs（含失敗／超時）的 8.1111 SU 費用估算。
- `y46-cleanup.txt`：結果下載與 CPU 驗證後，只清除本次建立的遠端部署目錄。
- `nano5-cleanup.txt`：1,215 個檔案與本機備份雜湊一致後，清除本輪遠端結果；最終 queue 無 jobs。
- `final-audit.json`：實測來源與本機一致、CPU 配額、兩平台相同 inputs／keys、統計與文件檢查。
- `validation.txt`：本機裝置配置與統計工具的驗證紀錄。

兩平台的正式配置都使用同一版 bounded warmup／resource cleanup。`protocol.json` 保留來源、
binary、backend、inputs 與 keys 的 SHA-256；正式來源對應 commit `6c7ef62`，Nano 5 job script
另在 `869bb5c` 將時限調整為三分鐘。所有計時的 proof 重新驗證；沒有從中挑選較快的 batch。

## 探索、補充與失敗紀錄

- `tuning-single/`：RTX 4090 固定總 16 threads，1／2／4 同卡 workers 各三次的探索；108 份 proofs 獨立 CPU 驗證。選定四個 workers 後，另跑上面八個正式區塊，不把探索樣本混入 CI。
- `tuning-dual/`：四 workers 分到兩卡的三次探索，36 份 proofs 獨立 CPU 驗證。
- `y46-one-prover-supplement/`：先前單卡一 prover、雙卡兩 provers 的完整 12-epoch 實驗，288 份 proofs 全部驗證。單卡加速僅約 1%，不是最終方案。
- `y46-16epochs-supplement/`：最初同樣一 prover／卡、每批 16 epochs 的完整實驗，384 份 proofs 全部驗證。
- `failures/unbounded-warmup/`：原始各自配置一半 free VRAM 的 warmup 導致同卡初始化 AllocationFailed；促成固定 64 MiB 的修補。
- `failures/`：Nano 5 三次 GPU 編號預檢／初始化失敗，以及 job 506876 在 112 秒 timeout 後的部分五組結果。全部保留，不納入正式統計；費用仍計入。

最初每批 16 epochs。在 Nano 5 尚無計時結果時，為控制費用改為每批 12 epochs、維持八組，
並在 RTX 4090 重跑相同設定。使用者接著要求單卡有明顯改善，因此新增多 prover 探索，
選定四個 workers，再在兩台各執行新的完整八組比較。所有舊配置結果保留於上述 supplement。
新配置需載入九份常駐 keys，原本的 112 秒 timeout 不足；最後一個 job 前已說明三分鐘／最多 5 SU，
本輪上限改為 9.1667 SU。正式 job 506885 為 142 秒，連同所有失敗共 8.1111 SU。
沒有根據中途 p 值追加樣本；未完成全部區塊的實驗不產生成功統計。

補充實驗的 `measured-source/` 保存裝置對應修補前的原始腳本，便於重現；不代表最終版本。
proof/witness 本體與 keys 僅保留於本機 `out/three-way-20261128/` 與對應 keys 路徑，不納入版本控制。
彙整與限制見 [COMPLETION.md](../../../pipeline/COMPLETION.md)。
