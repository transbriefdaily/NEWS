TransBrief 更新說明

這版已加入所有編輯區塊的來源替補順序。任一來源發生 403、逾時、非 XML 或 XML 解析錯誤，會印出「自動改用下一個替補來源」，並繼續嘗試同一洲別的下一個來源。

替補區塊包括：台灣、 中國相關、歐洲、非洲、北美洲、南美洲、大洋洲。大洋洲順序為 RNZ → ABC Australia → Australian Government Health → English Wikinews。其他洲別也有對應的 Wikinews、政府或 NASA／UN 備援。

如果整個區塊的所有來源都失敗，程式會安全停止，不會把其他洲的新聞假冒成該洲。

請以同名檔案覆蓋 GitHub repository，然後在 Actions 手動執行 TransBrief scheduled news update。
