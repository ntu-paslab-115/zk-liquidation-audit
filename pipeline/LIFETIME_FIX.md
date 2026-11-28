# 常駐 prover 的 CUDA 資源清理

後續 async proving 的跨 stream 同步、NTT persistent allocation、G2 completion 及 CPU 等待修補，見 [ASYNC_FIX.md](ASYNC_FIX.md)。

原本的長批次實驗發現 proving 隨同一程序處理過的 epoch 數持續變慢。這不能只用「時脈變動」解釋。
檢查固定版本與 Nsight 後，找到三處應釋放但未釋放的 CUDA 資源：

1. gnark v0.14.0 的 `computeH` 每次建立三條 NTT streams，完成同步後沒有 DestroyStream。
2. ICICLE v3.2.2 的 bucket reduction 建立 `event_finished_reduction`，正常返回前沒有 destroy。
3. 同一 MSM 實作的 `return_buckets` 分塊路徑，會在一般 cleanup 前提早返回，留下 points／large-bucket streams 和 events。

`patch_icicle_lifetimes.py` 對版本來源驗證 SHA-256，僅在 `out/` 的副本修補：
Go 使用 build overlay；C++ 修補本機 ICICLE source。Go module cache、數學運算、circuit 與檔案格式均不變。
不符合已檢查的來源雜湊或本機有額外修改時，工具會拒絕覆寫。

NTT stream 在同步完成後釋放；reduction event 在最後使用已入列後釋放；
分塊路徑沿用 ICICLE 原有的同步／非同步 cleanup 方法。
CUDA 允許 destroy 尚有排程工作的 event／stream，待工作完成再釋放資源：
[CUDA 12.4 stream API](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-runtime-api/group__CUDART__STREAM.html)、
[event API](https://docs.nvidia.com/cuda/archive/12.4.0/cuda-runtime-api/group__CUDART__EVENT.html)。

建置沿用 `bash pipeline/scripts/build_prover.sh gpu`，會自動套用修補。
ICICLE 的 CMake 會自行選 clang；若因此重設 cache，原本的安裝路徑可能被清除。
建置腳本重新套用設定，並在 install 前確認 prefix 是本專案 `out/icicle-install`，不需要 sudo。
Nano 5 登入節點建置時設定 `ZKLA_ICICLE_ARCH=90`；RTX 4090 可用預設 `native`。

既有 2.475×、以及清理前 H100/Y 區的多卡倍率都保留為歷史資料。
它們受到不同 worker 累積未釋放資源的影響，不能作為最終穩態加速倍率；正式結果應以清理後的實測為準。

重跑 profiling（需 Nsight Systems，所有 GPU 工作在授權的工作機或 Slurm allocation 內）：

```bash
nsys profile --trace=cuda --sample=none --cpuctxsw=none --output=out/prove-profile \
  python pipeline/run.py out/epochs-1024/*.json --keys out/keys-1024 \
  --backend gpu --prover out/pipeline_prover_gpu --epochs 12 --out out/profile-proofs
nsys export --type sqlite --output=out/prove-profile.sqlite out/prove-profile.nsys-rep
python pipeline/scripts/analyze_lifetimes.py out/before.sqlite out/prove-profile.sqlite \
  --out results/pipeline/lifetimes.json
```

API 數量包含初始化和程序結束時仍存在的資源，不能單靠總數宣稱 memory-sanitizer 檢查通過。
應同時檢查長批次吞吐、GPU/host 記憶體、所有 proofs 的獨立驗證，以及本模組原有測試。

## 同卡多 prover 的初始化配置競爭

後續單卡優化把不同 epochs 分配給同一 GPU 的多個 proving processes。
原本 `device.go` 呼叫的 `WarmUpDevice` 會取得當下 free memory，配置其中一半再非同步釋放。
多個程序同時讀到相近的 free memory 時，這些配置會競爭 VRAM；本機與 RTX 4090 的測試均出現
`EIcicleError.AllocationFailed`，尚未開始正式計時。

Go overlay 現在也修補固定版本 `device.go`：預熱配置固定 **64 MiB**，檢查釋放結果，
同步並銷毀 warmup stream，等待預熱完成才返回。正式 proof warmup 仍在計時前執行，
會真正走過所需的 MSM／NTT 工作集；初始化配置上限不限制正式 proof 的記憶體。
baseline 與 proposed 都使用相同修補。沒有改動 witness 檢查、circuit 或證明算法。

## Slurm 的裝置編號

Nano 5 實際記錄曾同時出現 step-local `CUDA_VISIBLE_DEVICES=0,1` 與
global `SLURM_STEP_GPUS=4,6`。本機 `pipeline/cuda_devices.py` 在獨立程序中確認 CUDA 裝置可初始化，
再以 UUID 綁定每個 prover。Nano 5 腳本明確設定 `ZKLA_SLURM_DEVICE_FILES=1`，依該叢集
`gres.conf` 的 `/dev/nvidia[0-7]` 配置，使用 NVML XML 的 minor number 對應配發的裝置檔。
不會擴大使用者明確縮小的 device mask；查不到任一已配發裝置就停止。
使用 XML 是因為目前 `nvidia-smi --query-gpu` 不支援 `minor_number` 欄位。

[Slurm GRES 文件](https://slurm.schedmd.com/gres.html) 說明 cgroup 內外編號可能不同，
[CUDA 環境變數文件](https://docs.nvidia.com/cuda/cuda-programming-guide/05-appendices/environment-variables.html)
說明 UUID 可用於 `CUDA_VISIBLE_DEVICES`。其他 Slurm 安裝若沒有相同的裝置檔配置，不能直接套用 Nano 5 的轉換選項。
