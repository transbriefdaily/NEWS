# TransBrief 台灣/國際分頁 Demo（開發分支，未發布）

2026-12-24 與使用者討論後的第一步 demo。**不要合併、不要部署正式站**，等使用者與 ChatGPT 審查。

## 六頁
首頁 / 今日重點 / 台灣 / 國際 / 昨日短片 / 支持。
原「台灣影響」獨立頁取消，改為每則新聞下方「台灣影響：」區塊。

## 抓取設計（fetch_plan.py）
- 台灣 7 則 + 國際 7 則，錯開抓取：公布前 50 分鐘抓台灣、25 分鐘抓國際，07:00/12:00/18:00 一起公布。
- 模型 Flash-Lite 優先、Flash 備援。免費層瓶頸是每日請求數（Lite 約 500/天、Flash 約 20/天，依帳號而異，太平洋午夜重置）。
- 估計：3 版 × 2 批 × 每批 2 請求 ×（1+1 重試）= 24 次/天，Lite 額度內；Flash 主力會超。
- 錯開只降同時請求的 503/限流風險，不降總用量；總量約為現行 7 則的 2 倍。

## 檔案
- `index/today/taiwan/international/yesterday/support.html`：demo 頁（示意資料，非真新聞）
- `fetch_plan.py`：錯開排程 + 模型優先 + 預算估計（不呼叫 Gemini）
- `test_demo.py`：離線測試

## 下一步（等審查後才做）
接上真實抓取（改 update_news/build_site）、workflow 錯開排程（workflow 檔需使用者手動提交）、品質抽測 Lite 寫稿。
