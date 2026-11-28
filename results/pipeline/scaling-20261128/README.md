# Async proving 與雙卡擴展：2026-11-28

主要結果與完整解讀見 [COMPLETION.md](../../../pipeline/COMPLETION.md)。

| 實驗 | 用途 | 批次／固定組數 | 獨立 CPU 驗證的計時 proofs |
| --- | --- | --- | ---: |
| [y46-64-gpu01](y46-64-gpu01/) | 四配置：baseline、單卡16CPU、雙卡16CPU、雙卡32CPU | 64 × 8 × 4 | 2,048 |
| [y46-256-gpu02](y46-256-gpu02/) | 最終4090：單卡16CPU、雙卡16CPU、雙卡32CPU | 256 × 8 × 3 | 6,144 |
| [nano5-507011](nano5-507011/) | H100：單卡16CPU、雙卡16CPU、雙卡24CPU、單卡12CPU | 48 × 8 × 4 | 1,536 |
| 合計 | 三場完整正式實驗 | | **9,728** |

每場的 `protocol.json` 在載入 keys 前寫出，包含固定順序、CPU/worker 配置、GPU UUID、CPU topology、
inputs、keys、binary、backend libraries 與來源 SHA-256。`blocks.json` 保留所有批次，
`statistics.json` 是完整配對統計，`stability.json` 包含未通過的描述性穩定檢查。
不同批次大小與 GPU pair 的實驗不合併計算加速、CI 或 p 值。

`epochs.csv` 為逐 epoch 階段時間，`trace.json` 為 host-stage timeline，不能當作 kernel overlap 證據。
`cpu-affinity.json` 是每批開始前每個 OS thread 的實際 mask；`cpu-affinity-policy.json` 是對應的配置政策。
程式在每批結束後再次檢查所有 threads 的 mask。`worker-health.json` 保存 RSS/HWM/thread 數。

版本庫不保存大型 proof/witness 本體；它們與完整壓縮備份保留於本機 `out/scaling-20261128/`。
`offline-validation.json` 保存每份 proof 的 SHA-256 與獨立 CPU 驗證數；
`raw-artifact-sha256.json` 覆蓋完整原始結果及本機產生的驗證／圖表。
版本庫中的 affinity、health、trace JSON 僅將空白壓縮，JSON 資料與原始檔完全相同，
因此這幾個版本庫檔案的位元組雜湊不等於 raw manifest；核對 manifest 應使用本機 raw 備份。

`source-snapshots/` 保存三場實驗各自的 driver 版本，SHA-256 與 protocol 一致。
第一場之後增加 Nano 5 的24CPU/12CPU對照，最後增加待補驗的單一比較選項；
來源快照供核對，重現時應放回 `pipeline/scripts/three_way.py`，不是直接在結果目錄執行。
其他 production source hashes 可對照 repository 檔案。

## 探索與失敗也保留

[exploration/summary.json](exploration/summary.json) 列出所有已完成的探索配置與每次吞吐，
各目錄保存 protocol、probe 和失敗標記／錯誤摘錄。探索通常只有2–3批，不作正式顯著性推論。
共 **4,664** 份探索產物另經 CPU 驗證，包括失敗實驗在失敗前已成功產出的 proofs；
這不表示失敗配置合格，也不把它們併入正式統計。

- 最早的 blocking 探索只有名義 Go/solver budgets 加總16，未限制整個程序的 affinity；不得稱為硬性16CPU上限。
- G2 join 修補本身不足以啟用 async；早期測試仍出現 illegal memory access。
- Compute Sanitizer 找出 MSM sorted arrays 的跨 stream use-after-free，以及 NTT persistent table 的 use-before-allocation；全部修正後才採用 async。
- `async-fixed-sleep`、`shared-cpu` 是完整NTT修補前的探索，雖產物通過驗證，仍不作最終正確性依據。
- 單卡16個獨立provers發生VRAM不足；沒有把失敗或超時批次當作有效吞吐。
- 共用key的並行原型較慢，已移除，保留 `shared-key-eight`／`shared-key-divided` 的探索結果。CPU race detector 的診斷也曾通過，但不是採用它的理由。
- 長批次探索的單卡配置實際使用32CPU；**正式4090分母重新用16CPU測量**，沒有沿用這個不同資源配置。
- GPU 0＋2 的 PCIe pair 與長批次改善在獨立八組實驗驗證；[topology](y46-topology.txt) 記錄 GPU 1 的 current ×8、GPU 0／2 的 ×16。

[sanitizer/](sanitizer/) 保存最終0-error檢查、source/build manifest與8份proof的獨立驗證。
本機 sanitizer 使用相同修補來源的 `icicle-ntt-validate` 安裝副本；最終安裝的 library RPATH 不同，
不把該診斷說成每台遠端的相同 library binary 都跑過 sanitizer。
[cpu-profile.txt](cpu-profile.txt) 是本機單prover、2 Go threads、16 timed proofs的診斷：`solveR1C`累計約63.6% CPU samples。
[runtime-tests.log](runtime-tests.log) 包含真實CPU proofs、worker subset、初始化重疊、錯誤退出及GPU UUID mapping測試。

## 費用、清理與待核准測試

[accounting.txt](accounting.txt) 使用 root job 的 ElapsedRaw，不重複計算 steps。
[usage.json](usage.json) 記錄 job 507011 的 **7.3611 SU**；目前仍在本輪10SU內。
32CPU的申請被Slurm的每GPU12CPU限制拒絕，未配置資源、未計費。

下一份長批次腳本已準備但尚未提交：6固定組 ×128epochs、單卡16CPU對雙卡24CPU、每卡8個provers。
最多4分鐘／6.6667SU，待使用者回覆是否把本輪上限提高至15SU。
若不增加預算，保留507011的完整結果，不能聲稱較快的單卡16CPU分母已在H100達近2倍。

Y區探索7,294個檔案及其餘正式／長批次結果20,149個檔案均與本機備份逐檔SHA-256一致，之後清除本次部署。
Nano 5的3,343個原始結果檔亦核對一致後清除。詳見 `*-cleanup*.json`。
工具鏈、PDF與使用者其他檔案未納入這些清理範圍。
