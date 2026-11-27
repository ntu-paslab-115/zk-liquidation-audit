# 常駐 prover 的 CUDA 資源清理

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
