# 成員 4 的論文交付片段

`member4.tex` 可合併至團隊 PPoPP 模板的 Methodology、Experiments、Conclusion，沒有姓名、學號或個人 GitHub 連結。
完整論文、camera-ready 作者資料及團隊海報仍需其他成員資料；本片段不代填未知貢獻或身分。

正式採用圖表（以下路徑相對 repo 根目錄）：

- `results/pipeline/step4-completion/y46-final/scaling-and-stages.png`：同機 1／2 GPU 吞吐與階段均值。
- `results/pipeline/step4-completion/y46-final/stability.png`：全部 8 組吞吐、時間變動及配對加速。
- `results/pipeline/step4-completion/profile/cuda-timeline.png`：四個 epochs 的實際 CUDA kernel 時序。
- `results/pipeline/step4-completion/y46-cold-final/cold-start.png`：最終版冷啟動比較；同目錄保留原始數據。

舊的 2.475× 受到未釋放資源累積的影響，不作為最後的穩態主結果。
最終主結果是 proposed 固定總 CPU 配額的 1→2 GPU **1.790×**；冷啟動策略比較為 **1.818×**。
同機最終版尚缺單卡循序 baseline，因此不能將 1.790× 寫成相對循序版的加速。
交付範圍為單卡／雙卡；重跑腳本與完整方法見 `pipeline/COMPLETION.md`。
所有 PDF（需求、圖、論文）僅保留本機，不納入版本控制。

從原始數據重建正式圖表（不啟動 GPU 工作）：

```bash
python pipeline/scripts/plot_scaling.py results/pipeline/step4-completion/y46-final
python pipeline/scripts/plot_stability.py results/pipeline/step4-completion/y46-final
python pipeline/scripts/plot_cold_start.py results/pipeline/step4-completion/y46-cold-final
```
