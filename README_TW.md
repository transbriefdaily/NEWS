# TransBrief 更新包（2026-12-19）

這一版已完成最後修正：中文 Wikinews 改用已實測可讀取的 API Atom 入口；澳洲／紐西蘭專用來源會被視為有效的大洋洲地理證據；來源每個入口最多重試 6 次，失敗會換下一個；Gemini 遇到 HTTP、JSON、解析或其他未預期錯誤會繼續輪替至少 12 次；每日固定產生 7 則雙語新聞，涵蓋台灣、中國相關、歐洲、非洲、北美、南美與大洋洲；NASA 每版最多 1 則。

## 你只要做三件事

1. 解壓縮本 ZIP。
2. 將解壓縮後的檔案與資料夾，覆蓋 GitHub repository 內同名檔案。若 Windows 詢問是否覆蓋，選擇「取代」。
3. 到 GitHub 的 **Settings → Secrets and variables → Actions**，確認仍有 `GEMINI_API_KEY`；接著到 **Actions → TransBrief scheduled news update → Run workflow** 手動執行一次。

排程仍是台灣時間每日 07:00、12:00、18:00（GitHub Actions 使用 UTC）。Edge TTS 為免費工具，但其聲音服務的商用／再分發權利仍應依服務條款確認，不能宣稱無限制商用。

中文 Wikinews API：
`https://zh.wikinews.org/w/api.php?action=feedrecentchanges&feedformat=atom&namespace=0&limit=20`
