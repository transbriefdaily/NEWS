# TransBrief 最終網站優化更新包（2026-12-19）

本版在既有新聞抓取、模型輪替、部分新聞累積、歷史補位與逐則最多補位一次規則上，新增網站層優化：每則新聞頁加入 Schema.org `NewsArticle` 結構化資料，包含標題、摘要、發布時間、更新時間與主要頁面網址；首頁與新聞頁支援清楚顯示歷史補位新聞；正常新聞版不會顯示假的補位標籤；補位新聞會標示「最近成功版本補位，並非本時段新抓取內容」。

同時保留語意 HTML、canonical、Open Graph、Twitter metadata、響應式手機版、鍵盤 focus、跳至主要內容、延遲 JavaScript、WebP 浮水印與旁白降級。Gemini 最多嘗試 10 次並累積有效部分新聞；每一則歷史新聞最多只能被拿來補位一次；來源入口最多重試 6 次；GitHub Actions timeout 為 30 分鐘。

## 你只要做三件事

1. 解壓縮本 ZIP。
2. 將解壓縮後的全部檔案與資料夾覆蓋 GitHub repository 內同名檔案，Windows 詢問時選「取代」。
3. 到 GitHub **Settings → Secrets and variables → Actions** 確認 `GEMINI_API_KEY` 存在，再到 **Actions → TransBrief scheduled news update → Run workflow** 手動執行一次。

排程是台灣時間每日 07:00、12:00、18:00。Edge TTS 雖然不收費，但商用／再分發權利仍應依服務條款確認。
