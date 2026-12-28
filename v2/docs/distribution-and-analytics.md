# 階段6：社群、電子報與數據

只產生草稿與紀錄，**不正式接手發布**；首次正式接手前需使用者批准。

## 硬規則

- 網站成功出刊（紀錄頻道 website、狀態 succeeded、版次一致、驗證 passed、
  台灣7＋國際7完整）才分發；失敗或舊版一律阻擋，不重貼舊版。
- 同一版次同一頻道冪等查重，重跑回傳既有紀錄（duplicate=true）。
- Facebook：本版重點三則（台灣優先）＋網站連結放內文＋留言問題＋#TransBrief。
- Instagram：鉤子句先行、重點三則、連結在簡介（內文不放裸連結）、中英各一行。
- Substack：每日 19:30，台灣7＋國際7，含在地影響／台灣影響與來源連結。
- 每版社群貼文時間 07:20／12:20／18:20（出刊後 20 分鐘），接手發布另行批准。
- GA4：Property 571155574，只在 transbriefdaily@gmail.com 讀得到；
  日報 08:00、週六週報（GA4＋YouTube／FB／IG，不含抖音）。
  本模組只做格式與失敗通知介面，不寄信、不讀真實數據；
  讀取失敗先確認帳戶、重試一兩次再通知。

## 模組

`transbrief_v2/distribution.py`：generate_facebook_post /
generate_instagram_post / generate_substack_post / DistributionLedger /
check_links / format_ga4_daily_report / format_ga4_weekly_report /
build_report_or_notify。

## 2027-01-02 測試週報告指標（2026-12-25 批准加入）

回訪率、外部→站內導流 CTR、短片前3秒留存與完播、單版成功率、
人工介入次數、單位工時產出。詳見 `external-evaluation-five-items.md`。
