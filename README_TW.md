TransBrief 更新說明

本版加入 Gemini 模型輪替：遇到 404、429、500、502、503 或網路錯誤時，會自動換下一個模型，至少輪替嘗試 12 次才停止，日誌會顯示「第 x/12 次，嘗試模型」。

來源失敗也會依七洲替補順序繼續嘗試。RNZ／ABC 等大洋洲專用來源會保留來源洲別與國家證據，避免因新聞標題沒有直接寫出紐西蘭或澳洲而誤判。

請以同名檔案覆蓋 GitHub repository，然後在 Actions 手動執行 TransBrief scheduled news update。
