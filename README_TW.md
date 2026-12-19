# TransBrief 最終更新包（2026-12-19）

這一版修正了兩個 GitHub Actions 問題：第一，不再呼叫 API 清單不存在的 Gemini 模型；第二，Gemini 若只回傳 5 或 6 則新聞，程式不會直接中止，而是判定回應不合格並自動換下一個有效模型。

程式每次先讀取 Google v1beta 實際模型清單，只使用支援 `generateContent` 的文字模型，並排除 2.5 舊模型、圖片、嵌入、影片、TTS 與音訊模型。優先順序是 `gemini-flash-lite-latest`、`gemini-flash-latest`、`gemini-3-flash-preview`、`gemini-3.1-flash-lite-preview`、`gemini-3.1-pro-preview`。如果模型回應不足 7 則、JSON 不完整或 `sourceIndex` 重複，就會換下一個模型；至少輪替 12 次。JSON 輸出上限已提高到 8192 tokens。

來源入口最多重試 6 次；中文 Wikinews 使用已實測可讀取的 API Atom 入口；澳洲／紐西蘭專用來源會作為有效的大洋洲證據；GitHub Actions timeout 為 30 分鐘。每日產生 7 則雙語新聞，涵蓋台灣、中國相關、歐洲、非洲、北美、南美與大洋洲；NASA 每版最多 1 則。

## 你只要做三件事

1. 解壓縮本 ZIP。
2. 將解壓縮後的全部檔案與資料夾覆蓋 GitHub repository 內同名檔案，Windows 詢問時選「取代」。
3. 到 GitHub **Settings → Secrets and variables → Actions** 確認 `GEMINI_API_KEY` 存在，再到 **Actions → TransBrief scheduled news update → Run workflow** 手動執行一次。

排程是台灣時間每日 07:00、12:00、18:00。Edge TTS 雖然不收費，但商用／再分發權利仍應依服務條款確認。
