# 譯界簡報 TransBrief v2（重建中）

這是整個系統完全免費重建的階段 1–5：資料核心、來源與候選池、AI 產生與內容驗證、出刊管線與雙排程設計、網站前端與語音。

目前建立資料格式、驗證規則、狀態機、冪等、歷史轉換、15 個來源登錄表（Wikinews 六入口已移除、歐盟執委會已加入）與候選池。
它不會出刊、不會改正式網站、不會呼叫 Gemini，也不會發布社群貼文。

## 規則摘要

- 每版固定台灣 7 則＋國際 7 則，8＋6 不合格。
- 每則必須有中英文標題、摘要、內容、impact、原文連結、授權連結與署名。
- 台灣區 impact 是在地影響；國際區必須說明台灣影響傳導路徑，無具體關聯就標記 none 並在網站隱藏。
- 來源只有綠燈、黃燈可啟用；紅燈與未知授權硬擋。
- AI 回傳的 sourceId、zone、原文連結必須與候選新聞一致，偽造或錯配就淘汰。
- 候選新聞不可來自未來，也不可超過 48 小時。
- 同一版不可重複新聞、標題、原文連結或候選 ID。
- 版次失敗保留上一版；同一發布動作重跑不會重複發布。

## 離線測試

在 repo 根目錄執行：

```bash
python3 -m unittest discover -s v2/tests -t v2 -v
```

只使用 Python 標準函式庫，不需付費服務或額外套件。

階段 2 說明見 `v2/docs/sources-and-candidate-pool.md`；階段 3 說明見 `v2/docs/ai-and-content-validation.md`（只用 Mock，不呼叫真實 Gemini）；階段 4 說明見 `v2/docs/publishing-and-scheduling.md`（範本在 `v2/templates/`，未接正式排程、未註冊 Cloudflare）。

階段 5 說明見 `v2/docs/website-and-voice.md`；預覽資料在 `v2/examples/preview-bundle.json`，未正式切換。
