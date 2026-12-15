# TransBrief 新手執行與 GitHub 上傳指南

這一份專案是從你上傳的 `transbrief-news-rebuild-latest.zip` 修改而來，現在包含：

- 台灣時間每日 07:00、12:00、18:00 執行。
- 只接受台灣當日發布的新聞。
- 排除以前已發布過的新聞。
- 排除同一批 RSS 內重複的新聞。
- Gemini 重複選到同一篇新聞時停止發布。
- 當日新新聞不足五則時，使用昨日尚未播報的新聞補足。
- 只允許使用今天與昨天的新聞，不會往更早日期抓取。
- 驗證成功後才建置首頁並推送 GitHub。

## 一、解壓縮檔案

1. 下載這個 ZIP。
2. 在電腦的下載資料夾找到 ZIP。
3. Windows：按右鍵，選「全部解壓縮」。
4. macOS：雙擊 ZIP。
5. 解壓縮後，進入最內層的專案資料夾。

你應該直接看到：

```text
.github/
index.html
styles.css
app.js
news.json
script.txt
update_news.py
validate_news.py
build_site.py
news_archive.json
robots.txt
sitemap.xml
404.html
```

不要讓檔案路徑變成：

```text
NEWS/NEWS/update_news.py
```

## 二、第一次上傳到 GitHub

1. 開啟：

   ```text
   https://github.com/transbriefdaily/NEWS
   ```

2. 登入 GitHub。
3. 確認 Repository 是 `transbriefdaily / NEWS`。
4. 點擊分支選單，建立備份分支：

   ```text
   backup-before-three-daily-update
   ```

5. 再從 `main` 建立上傳分支：

   ```text
   upload-three-daily-news
   ```

6. 確認目前在 `upload-three-daily-news` 分支。
7. 點擊：

   ```text
   Add file → Upload files
   ```

8. 選取解壓縮後專案資料夾內的所有檔案與 `.github` 資料夾。
9. 確認檔案位於 Repository 根目錄。
10. Commit message 輸入：

   ```text
   feat: add three daily same-day news updates and deduplication
   ```

11. 選擇直接提交到 `upload-three-daily-news` 分支。
12. 點擊 `Commit changes`。

## 三、確認必須上傳的檔案

特別確認以下檔案都已上傳：

```text
.github/workflows/update-news.yml
.github/workflows/deploy-pages.yml
update_news.py
validate_news.py
build_site.py
news.json
news_archive.json
index.html
```

最容易漏掉的是：

```text
news_archive.json
```

這個檔案負責記錄已經發布過的新聞來源網址。如果漏掉，去重功能會失去歷史記錄。

## 四、建立 Pull Request 並合併

1. 上傳完成後，點擊 `Compare & pull request`。
2. 如果沒有看到提示，進入：

   ```text
   Pull requests → New pull request
   ```

3. 設定：

   ```text
   base: main
   compare: upload-three-daily-news
   ```

4. 點擊 `Create pull request`。
5. 確認檔案變更正確。
6. 點擊 `Merge pull request`。
7. 點擊 `Confirm merge`。
8. 合併完成後切回 `main`。

## 五、確認 GEMINI_API_KEY

1. 進入：

   ```text
   Settings → Secrets and variables → Actions
   ```

2. 確認已存在：

   ```text
   GEMINI_API_KEY
   ```

3. 只確認名稱，不要把金鑰內容貼到公開檔案或 Commit 訊息。

## 六、手動執行一次測試

1. 點擊 Repository 上方的 `Actions`。
2. 點擊左側的 `TransBrief scheduled news update`。
3. 點擊右上方 `Run workflow`。
4. 分支選擇 `main`。
5. 再點擊 `Run workflow`。
6. 點擊最新產生的執行紀錄。

應該依序看到這些步驟：

```text
Checkout repository
Set up Python
Generate source-linked editorial data
Validate data and build static homepage
Commit and push only validated artifacts
```

全部顯示綠色勾勾，才表示這次執行成功。

## 七、每日時間換算

GitHub Actions 使用 UTC，台灣是 UTC+8，所以設定如下：

```yaml
- cron: '0 23 * * *' # 台灣 07:00，UTC 前一天 23:00
- cron: '0 4 * * *'  # 台灣 12:00
- cron: '0 10 * * *' # 台灣 18:00
```

GitHub Actions 的排程偶爾可能延遲幾分鐘，這是正常現象。

## 八、新聞篩選規則

程式會先讀取 RSS 每則新聞的發布時間，轉換成台灣時間，再判斷日期是否等於今天。

程式會先抓台灣今天的新聞。如果今天不足五則，才會從台灣昨天且尚未播報的新聞補足；不會使用更早的新聞。

只有符合以下條件的新聞會繼續處理：

```text
發布日期 = 台灣今天，或在今天不足五則時為台灣昨天
來源 URL 是 HTTPS
來源網域在允許清單中
沒有出現在 news_archive.json
不是 RSS 中的重複項目
```

如果今天與昨天的可用新新聞合計仍少於五則，流程會停止，不會拿更早新聞補足。

## 九、如何看錯誤

### `GEMINI_API_KEY 未設定`

到：

```text
Settings → Secrets and variables → Actions
```

確認 Secret 名稱完全是：

```text
GEMINI_API_KEY
```

### `台灣今日去除已發布新聞後只剩 ... 則`

表示今天的新新聞不足五則。這是安全停止，不是程式故障。下一次排程會再嘗試抓當日新聞。

### `newsList 必須剛好包含 5 則新聞`

表示 Gemini 回傳的新聞不是五則，流程會停止，不會發布不完整版本。

### `sourceIndex 重複`

表示 Gemini 選到同一篇新聞兩次，程式會停止，避免重複發布。

### `Permission denied`

到：

```text
Settings → Actions → General
```

找到 `Workflow permissions`，選擇：

```text
Read and write permissions
```

儲存後重新執行 Actions。

## 十、確認網站

GitHub Pages 設定應該是：

```text
Settings → Pages
Branch: main
Folder: / (root)
```

網站網址：

```text
https://transbriefdaily.github.io/NEWS/
```

也可以檢查：

```text
https://transbriefdaily.github.io/NEWS/news.json
https://transbriefdaily.github.io/NEWS/script.txt
https://transbriefdaily.github.io/NEWS/robots.txt
https://transbriefdaily.github.io/NEWS/sitemap.xml
```

## 十一、本機只做安全測試

如果你有安裝 Python，可以在專案資料夾內執行：

```bash
python3 -m py_compile update_news.py validate_news.py build_site.py
python3 validate_news.py news.json
python3 build_site.py
```

看到以下結果代表成功：

```text
PASS: news.json 已通過新聞資料驗證
PASS: generated index.html
```

不建議新手在本機直接執行：

```bash
python3 update_news.py
```

因為它需要 `GEMINI_API_KEY`，而且會抓取當日 RSS 並修改 `news.json`。正式更新請讓 GitHub Actions 執行。

## 十二、完成檢查表

```text
[ ] ZIP 已解壓縮
[ ] 沒有產生 NEWS/NEWS/ 錯誤路徑
[ ] 已建立備份分支
[ ] 已建立上傳分支
[ ] daily.yml 已上傳
[ ] update_news.py 已上傳
[ ] validate_news.py 已上傳
[ ] build_site.py 已上傳
[ ] news_archive.json 已上傳
[ ] 已建立 Pull Request
[ ] 已合併到 main
[ ] GEMINI_API_KEY 存在
[ ] Actions 手動執行成功
[ ] GitHub Pages 可以開啟
```


## 十三、申請與使用免費 GA4

本次版本已加入 GA4 設定位置與 `stay_5_seconds` 停留超過五秒事件。完整的新手步驟、申請免費 GA4、替換 Measurement ID、上傳 GitHub、測試與查看每日報表方式，請閱讀：

```text
ANALYTICS-SETUP-GUIDE.md
```

`build_site.py` 目前使用安全佔位符：

```python
GA_MEASUREMENT_ID = "G-XXXXXXXXXX"
```

取得自己的 GA4 Measurement ID 後，請先替換這個佔位符，再執行：

```bash
python3 build_site.py
```

未替換佔位符以前，首頁不會載入 GA4，也不會送出訪客資料。


## 十四、每天凌晨自動寄送GA4瀏覽報表

本版本新增：

```text
.github/workflows/ga4-report.yml
send_ga4_report.py
```

它會在每天台灣時間 00:00 左右執行，將昨日的以下資料寄到你的信箱：

- 使用者人數
- 工作階段
- 瀏覽量
- 停留超過 5 秒的使用者人數
- `stay_5_seconds` 事件次數

GitHub Actions 的排程可能延遲幾分鐘，這是正常現象。

### 必須先建立四個GitHub Secrets

進入：

```text
Repository → Settings → Secrets and variables → Actions
```

建立以下四個必要 Secrets：

```text
GA4_PROPERTY_ID
GA4_SERVICE_ACCOUNT_JSON
SMTP_USERNAME
SMTP_APP_PASSWORD
```

用途如下：

| Secret 名稱 | 要填入的內容 |
|---|---|
| `GA4_PROPERTY_ID` | GA4 資源的純數字 Property ID，不是 `G-` 開頭的 Measurement ID |
| `GA4_SERVICE_ACCOUNT_JSON` | Google Cloud 服務帳號下載的完整 JSON 內容 |
| `SMTP_USERNAME` | 用來寄信的 Gmail 地址 |
| `SMTP_APP_PASSWORD` | Gmail 應用程式密碼，不是 Gmail 登入密碼 |
| 收件人 | 已預設為 `transbriefdaily@gmail.com`；如要改信箱，可另外建立 `REPORT_EMAIL_TO` Secret |

Google Cloud 服務帳號、GA4 Viewer 權限、Gmail 應用程式密碼的完整圖文式步驟，請閱讀：

```text
ANALYTICS-SETUP-GUIDE.md
```

### 手動測試寄信

1. 點擊 GitHub Repository 上方的 `Actions`。
2. 左側選擇 `Daily GA4 Visitor Report`。
3. 點擊 `Run workflow`。
4. 分支選擇 `main`。
5. 點擊綠色的 `Run workflow`。
6. 等待工作流程完成。
7. 到 `REPORT_EMAIL_TO` 設定的信箱查看郵件。

成功時最後一個步驟應該顯示：

```text
PASS: 已寄出昨日的GA4報表
```

如果沒有收到信，先查看 GitHub Actions 的錯誤訊息，再檢查垃圾郵件資料夾。不要把任何 Secret 內容貼到公開地方。
