# 階段 2：來源、授權與候選池

## 來源登錄

- 登錄表：`v2/data/sources.json`，共 15 個來源（2026-12-25 移除 Wikinews 六入口、加入歐盟執委會 Press Corner）。
- 台灣 7 個、國際 8 個；綠燈 10 個、黃燈 5 個。
- 黃燈：農業部、國科會、勞動部、NASA、Beehive。只用事實、自撰摘要，不保留原文摘要，生成摘要須通過相似度檢查。
- 紅燈與未知授權來源不登錄為可啟用來源，抓取時硬擋；已移除的 RNZ、BBC、ABC Australia、澳洲衛生、巴西 gov.br、UN News、VOA 不重新加入；Wikinews 已於 2026-05-04 至 06 全部關閉轉唯讀（Meta-Wiki），六入口移除、不重新加入。歐盟執委會 Press Corner 依官方法律聲明採 CC BY 4.0，署名使用，第三方素材除外。

## 候選池

- 抓取只走登錄表 feedUrl；redirect 每一跳檢查 HTTPS 與 allowedHosts，相似網域不放行。
- 回應上限 2 MB、gzip 解壓上限 5 MB；拒絕 DOCTYPE。
- 候選必須通過階段 1 契約：日期不可未來、不可超過 48 小時、原文網域正確、授權與區域一致。
- 以正規化原文網址與標題去重；單一來源失敗只記錄健康狀態，不拖垮整個候選池。
- 每個候選標記 `untrusted_external`：外部文字只是資料，不是指令，不能改變系統規則（prompt injection 邊界）。
- 來源健康紀錄包含 rawCount、acceptedCount、rejected 原因與錯誤訊息。

## 邊界

本階段不出刊、不呼叫 Gemini、不發布社群、不改正式網站。AI 產生與內容驗證是階段 3。
