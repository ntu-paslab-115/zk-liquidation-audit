# 第 4 項的檔案範圍與組員交接

2026-11-29：第 4 項的 tracked 變更集中於 `pipeline/`，分支為 `feature/pipeline`。
與本機 `main`（`9b235521`）比較，共用的根目錄 CMake／README、`prover/audit/main.go`、
`prover/env_icicle.sh` 皆恢復一致；Git 內的 `.gitignore` 也恢復一致。
使用者尚未提交的 `.gitignore` 內容保留在工作目錄，兩份需求 PDF 不納入提交。

## 目錄

| 路徑 | 用途 |
| --- | --- |
| `pipeline/run.py`、`cuda_devices.py` | epoch queue、worker pool、GPU 指派、錯誤處理 |
| `pipeline/src/prepare.cu` | pinned buffers、CUDA streams、Merkle/witness 事件同步 |
| `pipeline/prover/` | 獨立 Go module `zkpipeline`，常駐 CPU/GPU prover adapter 與專用 ICICLE 環境 |
| `pipeline/prover/circuit/` | 與第 3 項相同的 circuit 定義及同步檢查 |
| `pipeline/scripts/` | 建置、benchmark、profiling、圖表、Slurm jobs、本機第三方來源修補 |
| `pipeline/tests/` | 前處理、排程、輸入拒絕、proof 驗證與統計測試 |
| `pipeline/results/` | 所有第 4 項實測數據與驗證紀錄 |
| `pipeline/paper/member4.tex` | 第 4 項的論文素材，交由第 6 項整合 |

舊路徑 `prover/pipeline/` 已移到 `pipeline/prover/`；`prover/circuit/` 移到
`pipeline/prover/circuit/`；`results/pipeline/` 移到 `pipeline/results/`。
產生的 binary、keys、proof/witness 大檔仍由指定的 `build/`、`out/` 路徑管理，不納入 Git。
既有原始 protocol、hash、CSV、log 與 source snapshots 保留測量當時的內容；其中舊路徑不重寫。
歷史數據對應搬移前的 commit，搬移後只做功能驗證，沒有重跑或捏造新的效能數字。

## 與成員 1、2、3 的依賴

獨立資料夾是隔離維護範圍，沒有複製整個團隊專案。
CUDA 建置使用原本的 `merkle`／`zkla_witness` libraries；Go module 用 local replace 依賴
`prover/zkc`，沿用 witness 檢查及介面常數。`prover/go.mod` 與 `go.sum` 不修改。

第 3 項的 circuit 原本放在 `package main`，不能直接 import。因此 adapter 保存一份相同 circuit，
`TestMember3CircuitUnchanged` 比對兩者的 Account、AuditCircuit 與 Define 語法樹；
組員更新 circuit 後若不同，測試會要求同步並審查，不會自動覆寫第 3 項的程式。

ICICLE／gnark 的同步修補只寫入本機 `out/icicle-src` 與 `out/gnark-overlay`，由第 4 項建置套用；
不修改 Go module cache，也不修改成員 3 的 source。修補細節見 [ASYNC_FIX.md](ASYNC_FIX.md)。

## 第 5 項：鏈上合約與整合

需求 PDF 第 6–7 頁將 PerpMarket、AuditRegistry、Anvil 快照、`submitAudit()`、
鏈上 verifier、Gas 比較及崩盤模擬分配給第 5 項。這些功能沒有在本分支實作或改動。

第 4 項提供中間的 GPU 流程：輸入既有格式的 `accounts.json`，輸出 `witness.bin` 與已經離線驗證的 proof。
root、price、blockNumber 的公開輸入順序沿用第 3 項，`interfaces/` 的格式沒有修改。

交接時由第 5 項負責 Anvil → snapshot，以及 proof → Solidity calldata → `submitAudit()`。
目前 `epoch-*.json` 的格式為 `gnark-v0.14-bn254-groth16-write-to-v1`，包含 `proof_hex` 與
`public_witness_hex`；它是 gnark 序列化 artifact，不能直接當作 Solidity calldata。
adapter 的 `verified: true` 表示離線 Groth16 驗證通過，鏈上驗證仍需第 5 項實際接線測試。

## 第 6 項：CPU baseline 與效能分析

需求 PDF 第 7–8 頁將 CPU OpenMP＋AVX-512、1–36 核心 scaling、全專案 strong/weak scaling、
roofline、ablation，以及 Experiments 整合／LaTeX 排版分配給第 6 項。
本分支沒有修改他的 Python reference、test vectors、CPU baseline 或共用分析程式。

有交集的是第 4 項為了驗收自己的流水線，已提供吞吐比較、CPU 配額對照、profiling、
配對統計與圖表；這些是第 6 項可引用的素材，並不代表上述完整效能分析已做完。
`member4.tex` 是可納入總論文的片段，沒有接管全隊 Experiments 或排版。

流水線的「single-GPU baseline」指單卡循序排程；第 6 項的「CPU baseline」指 CPU 上的參考／最佳化實作。
兩者是不同對照。固定 N=1024 的排程比較，也不能代表已完成所有 N 的 weak scaling 或 roofline。
第 6 項可直接讀取 `pipeline/results/` 的 protocol、epochs.csv、statistics.json；
CPU 16→32／24 的列須標示系統擴展，不能全部歸因於增加 GPU。

## 給組員的建置方式

從 repo root 執行，無須修改根目錄 CMakeLists：

```bash
source env.sh
cmake -S pipeline -B build/pipeline -DCMAKE_CUDA_ARCHITECTURES=89
cmake --build build/pipeline --target prepare_worker -j 4
bash pipeline/scripts/build_prover.sh cpu
go -C pipeline/prover test ./...
python pipeline/tests/test_e2e.py
# GPU backend 另用：bash pipeline/scripts/build_prover.sh gpu
```

H100 的 architecture 改成 90；Nano 5 的執行仍必須在 Slurm allocation 內。
CPU prover 的整合測試也含 GPU 前處理，不能在 Nano 5 login node 執行。
