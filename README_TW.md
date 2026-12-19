TransBrief 更新說明

本版加入官方／區域替補與重試：每個 RSS 入口最多重試 6 次；6 次仍失敗就自動改用下一個入口。南美洲新增巴西 Planalto 與巴西 MDIC 官方 RSS，作為 Wikinews 失敗時的替補。

Gemini 遇到 404、429、5xx、逾時、JSON 錯誤或任何未預期例外，都會繼續換下一個模型，至少輪替 12 次才停止。

請以同名檔案覆蓋 GitHub repository，然後在 Actions 手動執行 TransBrief scheduled news update。
