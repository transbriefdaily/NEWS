# 舊資料轉換規格

## 原則

- 只讀舊 `news.json` 與封存，不修改、不刪除舊資料。
- 轉換後仍須通過 v2 契約驗證；轉不過就保留封存並列入人工檢查，不硬塞。
- 舊資料的 `verified` 不直接沿用。來源必須先登錄 v2 來源表並確認授權，才可標記 verified。
- 舊的 `newsList`／`stories` 雙複本只選一份作轉換輸入，並記錄來源檔案與版次時間，避免雙複本漂移。

## 欄位對應

| 舊欄位 | v2 欄位 |
|---|---|
| `id` | `storyId = legacy-{id}`、`candidateId = legacy-candidate-{id}` |
| `sourceIndex` | `sourceIndex` |
| `sourceId` | `sourceId`，必須存在於 v2 來源登錄表 |
| `zone` | `zone`，必須與來源一致 |
| `category/title/summary/content/impact` | 同名欄位，重新驗證雙語與 impact |
| `url` 或 `source.url` | `source.url` |
| `publishedAt` 或 `source.publishedAt` | `source.publishedAt` |
| `source.licenseUrl` | `source.licenseUrl` |
| `source.attribution` 或 `source.license` | `source.attribution` |

## 抽樣轉換

`v2/transbrief_v2/legacy.py` 是參考實作；`v2/tests/test_state_and_legacy.py`
用一則依舊格式抽樣的農業部新聞驗證：輸入不被修改、合格來源可轉成 verified，
未知來源只能 needs_review 且驗證失敗。

正式大量遷移不在階段 1 執行，等來源登錄完成後另行批准。
