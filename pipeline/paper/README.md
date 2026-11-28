# 成員 4 的論文交付片段

`member4.tex` 提供第 4 項的排程方法、實測與限制，供第 6 項整合到團隊 PPoPP 論文。
它不取代全隊 Experiments、CPU baseline、roofline、weak scaling 或整體 LaTeX 排版。
分工與介面見 [HANDOFF.md](../HANDOFF.md)，完整結果見 [COMPLETION.md](../COMPLETION.md)。

目前片段包含 2026-11-28 的 async 修補版：4090 固定 16 CPU 的雙卡／單卡為 1.7996×，
CPU 擴為 32 時為 1.9141×；H100 固定 16 CPU 為 1.7089×，擴為 24 CPU 為 1.7375×。
H100 額外的 12→24 CPU 對照須與較快的單卡16CPU分母分開報告。
初始化不計入吞吐；不同批次大小的實驗不混算倍率。詳細 CI、統計方法與限制在片段及完整報告內。

建議引用的圖（相對 repo root）：

- `pipeline/results/scaling-20261128/y46-256-gpu02/three-way.png`：4090 主比較與全部八組吞吐。
- `pipeline/results/scaling-20261128/nano5-507011/three-way.png`：H100 CPU 資源對照。
- 各目錄的 `stages.png`：逐 epoch 的階段 service time，不是 batch critical path。
- `pipeline/results/step4-completion/profile/cuda-timeline.png`：N=65536 前處理的 CUDA kernel overlap 證據。

重畫圖只讀取資料，不需要 GPU：

```bash
python pipeline/scripts/plot_three_way.py pipeline/results/scaling-20261128/y46-256-gpu02 --title 'RTX 4090'
python pipeline/scripts/plot_three_way.py pipeline/results/scaling-20261128/nano5-507011 --title 'Nano 5 H100'
```

舊四-worker 結果見 [FOUR_WORKER_RESULTS.md](../FOUR_WORKER_RESULTS.md)，
更早的未完整修補測試及初始化 ablation 見 [SCALING_STARTUP_HISTORY.md](../SCALING_STARTUP_HISTORY.md)。
原始 protocol／source snapshots 保留測量當時的路徑與雜湊；2026-11-29 的目錄整理不是新的效能實驗。
所有 PDF 僅保留本機，不納入 Git。
