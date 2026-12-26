# TransBrief v2 資料核心規則

## 五種資料

1. **來源 Source**：誰提供新聞、屬於台灣或國際、允許哪些網域、授權是綠／黃／紅／未知。
2. **候選 Candidate**：剛抓到、尚未選入版次的新聞。
3. **新聞 Story**：已完成雙語整理、impact 與驗證，可進版次的新聞。
4. **版次 Edition**：某一時段的台灣 7 則＋國際 7 則與首頁選擇。
5. **發布紀錄 Publication Record**：網站、FB、IG、YouTube、Substack 每個發布動作的結果。

JSON Schema 放在 `v2/schemas/`；Python 驗證放在 `v2/transbrief_v2/contracts.py`。
Schema 管欄位形狀，Python 管跨欄位與跨資料規則，例如 7＋7、偽造 sourceId、授權與日期。

## 不可違反的規則

- 版次恰好台灣 7、國際 7；總數 14 但組合錯誤仍不合格。
- 新聞 zone 必須與候選、來源一致。
- sourceId、sourceIndex、原文連結、發布時間必須與候選一致。
- 原文與授權連結必須是 HTTPS，網域必須在來源白名單。
- 紅燈、未知、過期授權來源不可啟用；黃燈只能用事實自撰。
- impact 不可缺失；kind 與 relevant 必須一致。
- 候選不可是未來新聞，也不可超過 48 小時。
- 版次內不可重複 storyId、candidateId、原文連結或中文標題。
- 發布成功必須記錄平台連結；失敗必須記錄原因。

## 狀態機

```text
scheduled -> collecting -> selecting -> generating -> validating
          -> ready -> deploying -> published -> distributing -> completed
```

任一步可進 `retryable_failed`；重試用完進 `failed_keep_previous`，保留上一版。
已發布版次不可倒退回產生或檢查階段，避免默默改已發布內容。

## 冪等

每個發布動作有唯一 `idempotencyKey`，例如 `2026-12-25-0700-facebook`。
已成功就跳過；正在執行就等待；失敗才可重試並增加 attempt。
