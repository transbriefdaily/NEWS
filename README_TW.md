# TransBrief 最終更新包（2026-12-19 部分新聞累積版）

這一版已按照實際需求修正：Gemini 每次不必一次回傳完整 7 則。只要本次回傳的新聞有有效 `sourceIndex`、來源存在、沒有重複，且來源／類別上限允許，就會先保留；下一次再繼續抓缺少的新聞。程式會持續累積，直到滿 7 則，再進行七大洲、來源集中度、類別集中度與 NASA 上限的最終驗證。整個 Gemini 累積迴圈最多 10 次。

例如第一輪取得 4 則、第二輪取得 4 則，其中 1 則重複，程式會保留第一輪 4 則與第二輪新增的 3 則，合併成 7 則，不會把前面成功的新聞全部丟掉。

模型每次先讀取 Google v1beta 實際清單，只使用支援 `generateContent` 的文字模型，排除圖片、嵌入、影片、TTS、音訊與 Gemini 2.5 舊模型。優先使用 `gemini-flash-lite-latest`、`gemini-flash-latest`、`gemini-3-flash-preview`、`gemini-3.1-flash-lite-preview`、`gemini-3.1-pro-preview`。輸出上限為 8192 tokens。來源入口最多重試 6 次；GitHub Actions timeout 為 30 分鐘。

## 你只要做三件事

1. 解壓縮本 ZIP。
2. 將解壓縮後的全部檔案與資料夾覆蓋 GitHub repository 內同名檔案，Windows 詢問時選「取代」。
3. 到 GitHub **Settings → Secrets and variables → Actions** 確認 `GEMINI_API_KEY` 存在，再到 **Actions → TransBrief scheduled news update → Run workflow** 手動執行一次。

排程是台灣時間每日 07:00、12:00、18:00。Edge TTS 雖然不收費，但商用／再分發權利仍應依服務條款確認。
