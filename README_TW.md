TransBrief 更新說明

Gemini 請求、HTTP 錯誤、JSON 回應、內容解析與未預期例外全部納入模型輪替。任何模型失敗都會換下一個，至少輪替 12 次才停止；只有使用者中斷或系統退出才會立即停止。

RSS 來源每個入口最多重試 6 次，仍失敗就換下一個官方／區域替補來源。南美洲包含巴西 Planalto 與 MDIC 官方 RSS，大洋洲包含 RNZ、ABC Australia 與澳洲政府 RSS。

請以同名檔案覆蓋 GitHub repository，然後在 Actions 手動執行 TransBrief scheduled news update。
