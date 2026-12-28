# 階段 4：出刊管線與雙排程（設計，未接正式排程）

## 原則

- 同一版觸發兩次只出刊一次：冪等鍵固定為「版次編號:website:publish」。
- 先部署暫存版本並檢查通過，才原子切換現行版指標；檢查或部署失敗保留舊版。
- 部署綁定 BASE_SHA：產生期間遠端已前進就停止，不覆寫新版。
- 失敗通知去重：同一版同一錯誤只通知一次。
- 回退只能回到已發布過的快照；目標不存在就拒絕，不清空現行版。

## 雙排程

1. GitHub Actions 排程（主）：抓取提前 45 分鐘，範本在 `v2/templates/github-actions-publish.yml`。
2. Cloudflare Cron（備援敲門）：只準時觸發 GitHub，不跑重工作，範本在 `v2/templates/cloudflare-cron-worker.js`。
   簽名用 HMAC-SHA256，secret 只放平台 Secret，不進 repo。免費額度只用 1 個 Cron Trigger，
   超額降級只靠 GitHub 排程，不自動升級付費、不綁卡。

## 接正式排程前待使用者批准

- 註冊 Cloudflare 免費帳號並設定 Cron 與 Secret。
- 把 workflow 範本經 GitHub 網頁放入 `.github/workflows/`（GitHub App 無 Workflows 權限）。
- 平行試跑三天三版通過後，才切換正式出刊。

本階段未註冊 Cloudflare、未改 `.github/workflows/*`、未接正式排程、未呼叫真實 Gemini。
