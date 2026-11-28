# 非同步 proving 與 CPU 等待策略

先前的 GPU prover 以 `CUDA_LAUNCH_BLOCKING=1` 避開非同步錯誤，卻也限制了 CPU/GPU 重疊。
本輪先修正跨 stream 的資料相依性，再以 `--gpu-safety async --cuda-wait sleep` 執行。
所有配置使用相同修補、circuit、keys 與完整 verification。

## 修補內容

`scripts/patch_icicle_lifetimes.py` 保留原本的資源清理，另外處理：

1. gnark 的 G2 MSM 與 KRS/G1 分支都完成後，才回傳 proof、釋放共用 wire buffer；等待清理完成才接受下一份工作。
2. persistent key/domain 初始化完畢後，作一次 device 同步，才將 key 交給正式 proving。
3. MSM reduction 的初始化 kernel 明確使用指定 stream；以 event 建立主 stream 與 reduction stream 的 fork/join 相依性。
4. large-bucket stream 等待輸入就緒，在自己的 stream 配置索引；host 讀取非同步複製的計數前先同步。主 stream 在釋放 sorted arrays **之前**等待 large-bucket 完成。
5. 跨 stream 共用的 NTT twiddle tables 改成在 domain 初始化時同步配置。正式 proof 的其他非同步配置保留。

先前只有資源清理的版本，在 async 模式仍會報 illegal memory access。
Compute Sanitizer 接著定位到 MSM stream-ordered use-after-free；修補後還找到 NTT table 的 use-before-allocation。
最終版本在本機 N=1024、1 warmup + 8 timed proofs 的
`memcheck --track-stream-ordered-races all --error-exitcode 99` 檢查為 **0 errors**，8 份計時 proofs 另經 CPU 驗證。
這是該測試路徑的證據，不代表已窮盡所有 circuit sizes、GPU 型號或 CUDA race 類型。

所有改動只套用於 SHA-256 核對過的版本及本機副本／Go overlay，不改 module cache。
patch 工具只在內容變更時寫檔，避免無謂重編大型 CUDA templates。

## 釋放等待中的 CPU 時間

`pipeline/prover/backend_gpu.go` 在建立 primary context 前設定
`CU_CTX_SCHED_BLOCKING_SYNC`，並讀回 flags 確認設定成功。
`--cuda-wait sleep` 讓等候 GPU 的 host thread 休眠，把 CPU 留給其他 epochs 的 solver、witness 檢查及 verification。
這與 `CUDA_LAUNCH_BLOCKING` 不同：前者設定 host 等待方式，後者改變 kernel launch 的同步行為。

官方說明：[CUDA 12.4 並行執行](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-c-programming-guide/index.html#concurrent-execution-between-host-and-device)、
[primary-context flags](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__PRIMARY__CTX.html)。

## CPU 與 worker 配置

在同一張 4090 放太多獨立 keys 會耗盡 VRAM；探索中 16 provers/card 的配置失敗，因此未採用。
共用 key 的單程序並行原型雖較省初始化時間，吞吐低於獨立程序，也未納入最終程式。

最終比較保留一個有界常駐 pool，單卡／雙卡選用不同子集合，未使用的 workers 只保留 keys。
每個被選中的 worker 都重新為其 epoch 執行 prove 與 verify，沒有 proof cache。
Linux affinity 限制 scheduler、前處理、所有 prover 的所有 OS threads；每批前後檢查，並保存每個 thread 的 mask。
每個 prover 的 Go/solver budget 為 2；這是程序內並行度，不等於實際分配的 CPU 總數。

固定 16 CPU 的比較衡量 GPU 數量與 worker 排程擴展。
另外的 32 CPU 配置把每張 GPU 分配 16 CPU，衡量 GPU 與 CPU 同時擴充的效果。
兩者分開命名與統計，不把 32 CPU 結果稱為固定 CPU 的 GPU scaling。

預設 CLI 保留 `blocking/auto` 以相容既有環境；使用 async 前須重新建置修補後的 Go 與 C++ backend：

```bash
source env.sh
bash pipeline/scripts/build_prover.sh gpu
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
taskset -c 0-15 python pipeline/run.py out/epochs-1024/*.json --keys out/keys-1024 \
  --backend gpu --prover out/pipeline_prover_gpu --gpus 0 --provers-per-gpu 8 \
  --prover-threads 2 --gpu-safety async --cuda-wait sleep --queue-depth 48 \
  --epochs 64 --warmup 24 --out out/my-async-run
```

`taskset` 的 CPU IDs 必須取自實際 allocation；此例是 Y 區的 0–15，不能直接套到任意 Slurm job。
