# 獨立資料夾整理驗證

2026-11-29，從 `7d1f850` 的程式搬移到 `pipeline/`，沒有更動排程或密碼學演算法。
獨立 CMake build、CPU/GPU adapter 編譯、成員3與成員4的 Go tests 均成功。
新增 circuit AST 一致性檢查，避免與成員3的定義分岔。

- 前處理測試：N=1、2、4、1024 的 serial/overlap、root 重算、bytes 相等及錯誤拒絕。
- CPU e2e：12份proof，含篡改公開輸入、witness及不健康快照的拒絕測試。
- CPU runtime：24份proof，檢查worker子集合切換與重用。
- GPU smoke：N=4、兩個provers、async/sleep，8份proof取出後全部由CPU獨立驗證。
- 裝置映射、初始化與統計單元測試通過。
- 搬移的2,210個非Markdown實測檔案與搬移前Git blob逐位元組相同；歷史protocol與hash未重寫。

`validation.json` 記錄驗證數及GPU proof雜湊；原始proof仍在忽略的 `out/isolation-20261129/`。
這是本機功能回歸測試，沒有重測吞吐，也沒有使用Nano 5額度。
原本前處理CTest依賴隱含的Python搜尋路徑；獨立建置發現後，在test內明確加入pipeline路徑，重跑通過。
分工與接線方式見 [HANDOFF.md](../../HANDOFF.md)。
