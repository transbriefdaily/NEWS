# TransBrief 更新包（2026-12-19 模型穩定版）

這一版已修正 GitHub Actions 顯示的 Gemini 模型錯誤。程式不再寫死不存在的 `gemini-3.5-flash-lite`，每次會先讀取 Google v1beta 實際回傳的模型清單，只使用當次清單中支援 `generateContent` 的文字模型，並排除 2.5 舊模型、圖片、嵌入、影片、TTS 與音訊模型。

目前優先順序是：`gemini-flash-lite-latest`、`gemini-flash-latest`、`gemini-3-flash-preview`、`gemini-3.1-flash-lite-preview`、`gemini-3.1-pro-preview`。如果 GitHub Secret 裡設定了不存在的 `GEMINI_MODEL`，程式會記錄警告並自動改用當次清單中的有效模型，不會再呼叫不存在的 ID。

來源入口仍最多重試 6 次；Gemini 只在 API 實際列出的有效文字模型中輪替至少 12 次，並使用短退避；GitHub Actions timeout 已提高到 30 分鐘。中文 Wikinews 使用已實測可讀取的 API Atom 入口；澳洲／紐西蘭專用來源會作為有效的大洋洲地理證據。每日仍產生 7 則雙語新聞，涵蓋台灣、中國相關、歐洲、非洲、北美、南美與大洋洲；NASA 每版最多 1 則。

## 你只要做三件事

1. 解壓縮本 ZIP。
2. 將解壓縮後的全部檔案與資料夾，覆蓋 GitHub repository 內同名檔案。Windows 詢問覆蓋時選「取代」。
3. 到 GitHub 的 **Settings → Secrets and variables → Actions**，確認 `GEMINI_API_KEY` 仍存在；再到 **Actions → TransBrief scheduled news update → Run workflow** 手動執行一次。

排程是台灣時間每日 07:00、12:00、18:00。Edge TTS 雖然不收費，但聲音服務的商用／再分發權利仍應依服務條款確認，不能宣稱無限制商用。
