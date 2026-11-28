# 成員 4 的論文交付片段

`member4.tex` 可合併至團隊 PPoPP 模板的 Methodology、Experiments、Conclusion，沒有作者身分資料。
完整論文與海報仍需其他成員資料；本片段不代填未知貢獻。

正式採用 2026-11-28 的三配置比較：單卡循序 baseline、單卡四個 provers、雙卡每卡兩個 provers，
總 prover CPU threads 固定 16。RTX 4090 單卡／雙卡相對 baseline 為 **2.098×／2.662×**；
Nano 5 H100 為 **1.662×／2.485×**。這是排除啟動與 warmup 的端到端吞吐，不是單筆延遲改善。
配對統計、波動、初始化／記憶體代價與重現步驟見 [COMPLETION.md](../COMPLETION.md)。

正式圖表（路徑相對 repo 根目錄）：

- `results/pipeline/three-way-20261128/y46/three-way.png`：RTX 4090 三配置吞吐中位數與全部八組的時間變化。
- `results/pipeline/three-way-20261128/nano5/three-way.png`：H100 的相同比較。
- 各目錄 `stages.png`：每 epoch 的階段 service time，不能相加解讀為流水線批次時間。
- `results/pipeline/step4-completion/profile/cuda-timeline.png`：獨立 N=65536 前處理的實際 CUDA kernel 時序。

上述圖表由保留的原始數據重建，不啟動 GPU 工作：

```bash
python pipeline/scripts/plot_three_way.py results/pipeline/three-way-20261128/y46 --title 'RTX 4090 workstation'
python pipeline/scripts/plot_three_way.py results/pipeline/three-way-20261128/nano5 --title 'Nano 5 H100'
```

舊的 2.475× 受未釋放資源累積影響，不作結論。先前每卡一個 prover 的 1→2 GPU 1.790×、
冷啟動 1.818× 是不同實驗，保存於 [歷史紀錄](../SCALING_STARTUP_HISTORY.md)，不與正式四-prover 結果混算。
所有 PDF（需求、圖、論文）僅保留本機，不納入版本控制。
