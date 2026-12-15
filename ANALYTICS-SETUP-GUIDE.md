# TransBrief GA4 訪客統計完整設定指南

這份指南說明如何啟用 TransBrief 的 Google Analytics 4（GA4）訪客統計，以及如何查看「停留超過 5 秒」的使用者人數。

本次專案已加入兩項功能：

1. `build_site.py` 可以產生 GA4 追蹤程式碼。
2. `app.js` 會在使用者保持頁面可見至少 5 秒後，送出 `stay_5_seconds` 事件。

專案內目前使用的是安全佔位符：

```python
GA_MEASUREMENT_ID = "G-XXXXXXXXXX"
```

在你換成自己的 Measurement ID 以前，GA4 不會送出追蹤資料。這樣可以避免錯誤 ID 被部署到網站。

---

## 1. 先了解目前的統計狀態

這個網站原本是 GitHub Pages 靜態網站，沒有登入帳號功能，也沒有訪客統計工具。

因此：

- 「登入人數」目前不是網站提供的統計項目。
- 如果你說的「登錄」是指造訪網站，則可以用 GA4 統計。
- GA4 安裝前的歷史訪客資料無法補回。
- GA4 安裝完成並部署後，才會開始收集新的造訪資料。

本次新增的 `stay_5_seconds` 事件表示：

> 使用者開啟頁面後，頁面保持在前景且可見至少 5 秒。

它不是帳號登入事件，也不會收集姓名、電話或電子郵件。

---

## 2. 建立 Google Analytics 4

### 2.1 開啟 Google Analytics

開啟：

```text
https://analytics.google.com/
```

使用你的 Google 帳號登入。

### 2.2 建立 Analytics 帳戶

如果畫面要求建立帳戶：

1. 輸入帳戶名稱。
2. 可以輸入：

```text
TransBrief Analytics
```

3. 依畫面提示完成設定。

### 2.3 建立 GA4 資源

資源名稱可以輸入：

```text
TransBrief News Website
```

報表時區請選擇：

```text
台灣
```

貨幣可以保留預設值，因為目前主要統計網站訪客，不是電子商務收入。

### 2.4 建立 Web 資料串流

平台請選擇：

```text
Web
```

網站網址輸入：

```text
https://transbriefdaily.github.io/NEWS/
```

串流名稱輸入：

```text
TransBrief Website
```

完成後，Google Analytics 會顯示一組 Measurement ID。

格式通常是：

```text
G-XXXXXXXXXX
```

請記下這組 ID。你只需要提供或使用 Measurement ID，不需要提供 Google 密碼，也不要把 Gemini API Key 放進這裡。

---

## 3. 把 Measurement ID 寫入專案

在解壓縮後的專案資料夾中，打開：

```text
build_site.py
```

搜尋：

```python
GA_MEASUREMENT_ID = "G-XXXXXXXXXX"
```

把 `G-XXXXXXXXXX` 替換成你自己的 ID。

例如你的 ID 是：

```text
G-ABC1234567
```

就改成：

```python
GA_MEASUREMENT_ID = "G-ABC1234567"
```

請注意：

- 保留兩側的雙引號。
- `G-` 必須保留。
- 不要在 ID 前後加入空格。
- 不要把 Google 帳號密碼放進程式。
- 不要把 `GEMINI_API_KEY` 放進 `build_site.py`。

Measurement ID 本身是網站追蹤識別碼，不等同於密碼。它會出現在公開網頁的 HTML 中，這是 GA4 的正常使用方式。

---

## 4. 這次修改加入了哪些功能

### 4.1 `build_site.py`

`build_site.py` 會在產生首頁時判斷 `GA_MEASUREMENT_ID`。

如果仍然是：

```python
G-XXXXXXXXXX
```

首頁只會產生註解，不會載入 Google Analytics。

如果已經替換成有效的 Measurement ID，首頁會產生 GA4 程式碼，包括：

```html
https://www.googletagmanager.com/gtag/js
```

以及 `gtag('config', '你的Measurement ID')`。

### 4.2 `app.js`

`app.js` 會：

1. 設定 5 秒計時器。
2. 檢查頁面是否仍然可見。
3. 如果使用者切換到其他分頁，會暫停判斷。
4. 回到頁面後繼續計時。
5. 滿 5 秒且 GA4 程式已載入時，送出一次：

```text
stay_5_seconds
```

6. 同一個頁面載入只送出一次，不會在同一頁面持續重複送出。

事件只會傳送：

- 事件名稱。
- 頁面路徑。
- 頁面標題。

不會傳送姓名、電話、電子郵件或其他個人資料。

---

## 5. 本機重新產生首頁

在終端機或命令提示字元中，先切換到專案資料夾。

### Windows 範例

```bash
cd 你的專案資料夾路徑
```

### macOS 或 Linux 範例

```bash
cd /你的專案資料夾路徑
```

執行以下指令：

```bash
python3 -m py_compile update_news.py validate_news.py build_site.py
python3 validate_news.py news.json
python3 build_site.py
```

如果成功，應該看到：

```text
PASS: news.json 已通過新聞資料驗證（5 則）
PASS: generated index.html
```

### 確認首頁已加入 GA4

如果你還沒有替換 Measurement ID，執行：

```bash
grep -n "GA4\|googletagmanager\|stay_5_seconds" index.html app.js build_site.py
```

如果你已經替換成有效 ID，`index.html` 應該會看到：

```text
googletagmanager.com/gtag/js
```

如果仍然是佔位符，`index.html` 不會載入 GA4 追蹤碼，這是預期結果。

---

## 6. 上傳到 GitHub

請不要直接修改網站上的單一 `index.html`。因為 `index.html` 是由 `build_site.py` 產生的。

應該一起上傳：

```text
build_site.py
app.js
index.html
ANALYTICS-SETUP-GUIDE.md
```

如果這是第一次上傳新版專案，建議完整上傳解壓縮後的專案檔案。

### 6.1 建立備份分支

進入：

```text
https://github.com/transbriefdaily/NEWS
```

1. 確認 Repository 是 `transbriefdaily / NEWS`。
2. 從 `main` 建立備份分支：

```text
backup-before-analytics-update
```

### 6.2 建立上傳分支

再從 `main` 建立：

```text
upload-ga4-analytics
```

確認目前位於：

```text
upload-ga4-analytics
```

### 6.3 上傳檔案

點擊：

```text
Add file → Upload files
```

把解壓縮後的檔案上傳到 Repository 根目錄。

確認不是：

```text
NEWS/NEWS-final-recheck/build_site.py
```

正確路徑應該是：

```text
NEWS/build_site.py
NEWS/app.js
NEWS/index.html
```

### 6.4 提交檔案

Commit message 可以輸入：

```text
feat: add GA4 visitor tracking and five-second engagement event
```

選擇提交到：

```text
upload-ga4-analytics
```

### 6.5 建立 Pull Request

Pull Request 設定：

```text
base: main
compare: upload-ga4-analytics
```

建立後，點擊 `Files changed`，確認 `build_site.py` 和 `app.js` 的內容正確，再合併到 `main`。

---

## 7. 不要忘記 GitHub Actions 權限

GA4 不需要 `GEMINI_API_KEY`，但新聞自動更新仍然需要原本的 Gemini Secret。

確認：

```text
Settings → Secrets and variables → Actions
```

存在：

```text
GEMINI_API_KEY
```

另外確認：

```text
Settings → Actions → General → Workflow permissions
```

選擇：

```text
Read and write permissions
```

這是讓新聞 Workflow 把驗證後資料推回 `main` 的權限，和 GA4 Measurement ID 是兩件不同的事情。

---

## 8. 確認 GitHub Pages 已部署

在 GitHub Repository 中確認：

```text
Settings → Pages
```

設定為：

```text
Source: Deploy from a branch
Branch: main
Folder: / (root)
```

網站網址：

```text
https://transbriefdaily.github.io/NEWS/
```

合併後等待 GitHub Pages 部署完成。

---

## 9. 第一次測試 GA4 即時資料

1. 開啟網站：

```text
https://transbriefdaily.github.io/NEWS/
```

2. 保持頁面開啟並停留超過 5 秒。
3. 開啟 Google Analytics：

```text
https://analytics.google.com/
```

4. 選擇 TransBrief 資源。
5. 進入：

```text
報表 → 即時
```

6. 查看目前活躍使用者。
7. 查看事件列表。
8. 確認出現：

```text
stay_5_seconds
```

Google Analytics 的即時報表會顯示最近一段時間收到的使用者和事件資料。

如果剛部署後沒有立刻看到資料，請等待幾分鐘，再重新整理報表。

---

## 10. 查看總訪客人數

進入：

```text
報表 → 生命週期 → 獲取 → 使用者獲取
```

可查看：

- 使用者總數。
- 新使用者。
- 回訪使用者。
- 工作階段。
- 造訪來源。

選擇日期範圍：

```text
今天
昨天
過去 7 天
過去 28 天
自訂日期
```

### 指標差異

| 指標 | 意義 |
|---|---|
| 使用者 | 不重複使用者的估算人數 |
| 工作階段 | 一次造訪活動 |
| 瀏覽次數 | 頁面被開啟的總次數 |
| 新使用者 | 第一次造訪的使用者 |
| 回訪者 | 之前曾造訪，後來再次造訪的使用者 |

同一個人重新整理頁面，可能增加瀏覽次數，但不一定增加使用者數。

---

## 11. 查看平均參與時間

進入：

```text
報表 → 生命週期 → 互動 → 參與總覽
```

可以查看：

- 平均參與時間。
- 每位活躍使用者的互動工作階段。
- 過去 30 分鐘的活躍使用者。
- 瀏覽次數。
- 事件計數。

平均參與時間與「停留超過 5 秒」不是同一個數字。

平均參與時間是 GA4 的一般參與指標。`stay_5_seconds` 是本專案特別設定的自訂事件。

---

## 12. 查看停留超過 5 秒的人數

完成部署並收到事件後：

1. 開啟 GA4。
2. 選擇 TransBrief 資源。
3. 進入：

```text
報表 → 生命週期 → 互動 → 事件
```

4. 找到：

```text
stay_5_seconds
```

5. 點擊這個事件。
6. 查看「使用者」數量。

你應該優先看：

```text
使用者
```

不要只看：

```text
事件計數
```

因為同一個人可能在不同工作階段觸發多次事件。事件計數是總觸發次數，不一定是不重複人數。

如果預設事件報表沒有顯示自訂事件，可以使用 GA4 的「探索」功能，建立以事件名稱為條件的報表。

---

## 13. 測試事件是否只發送一次

每次頁面載入，`app.js` 只會發送一次 `stay_5_seconds`。

測試方式：

1. 開啟網站。
2. 停留 5 秒以上。
3. 不要重新整理。
4. 回到 GA4 即時報表。
5. 確認這次頁面載入只有一個 `stay_5_seconds` 事件。

如果重新整理頁面，會產生新的頁面載入。重新停留 5 秒後，可能再產生一次事件，這是正常的。

---

## 14. 測試切換分頁的情況

本專案會檢查頁面是否可見。

測試方式：

1. 開啟網站。
2. 立即切換到另一個分頁。
3. 等待 5 秒。
4. 切回 TransBrief。
5. 保持頁面可見直到累計達到 5 秒。
6. 查看 GA4 是否收到事件。

切換分頁的時間不會被當成有效閱讀時間。

---

## 15. 瀏覽器檢查方式

在電腦 Chrome 中：

1. 開啟網站。
2. 按右鍵。
3. 選擇 `檢查` 或 `Inspect`。
4. 點擊 `Network`。
5. 重新整理網站。
6. 搜尋：

```text
collect
```

或：

```text
analytics
```

如果 Measurement ID 已替換且 GA4 正常載入，通常可以看到 Google Analytics 相關請求。

要查看 `stay_5_seconds`：

1. 保持網站可見超過 5 秒。
2. 在 Network 搜尋 `collect`。
3. 點擊相關請求查看內容。
4. 確認請求中包含事件名稱。

不同瀏覽器和阻擋擴充功能可能使請求不顯示。最終仍以 GA4 即時報表為準。

---

## 16. 常見問題

### 問題一：GA4 完全沒有資料

依序檢查：

1. `build_site.py` 是否已把 `G-XXXXXXXXXX` 換成你的 ID。
2. 是否重新執行 `python3 build_site.py`。
3. 是否把新的 `index.html` 上傳到 GitHub。
4. GitHub Pages 是否已完成部署。
5. 網址是否是最新版本。
6. 瀏覽器是否阻擋分析工具。
7. Measurement ID 是否輸入正確。

### 問題二：首頁仍然沒有 GA4 程式碼

如果 `build_site.py` 仍然是：

```python
GA_MEASUREMENT_ID = "G-XXXXXXXXXX"
```

程式會故意停用 GA4。

請換成你的實際 ID，再重新建置：

```bash
python3 build_site.py
```

### 問題三：有瀏覽人數，但沒有 `stay_5_seconds`

檢查：

1. `app.js` 是否是本次修改後版本。
2. 使用者是否在頁面可見狀態停留至少 5 秒。
3. 瀏覽器是否阻擋 GA4。
4. GA4 即時報表是否剛好尚未更新。
5. 網站是否仍使用舊的 GitHub Pages 快取。

### 問題四：事件計數比使用者數多

這通常是正常的。事件計數是觸發總次數，使用者數是不重複使用者估算值。

### 問題五：想統計真正的帳號登入人數

目前網站沒有登入頁、會員資料庫或帳號系統。`stay_5_seconds` 只代表停留事件，不是登入事件。

如果未來要加入會員登入，需要另外設計：

- 登入頁面。
- 帳號資料庫。
- 密碼或第三方登入。
- 權限管理。
- 隱私權與個人資料處理。

這和 GA4 訪客統計是不同功能。

---

## 17. 隱私注意事項

GA4 會收集網站造訪和互動資料。請不要把以下資料送入事件參數：

- 姓名。
- 電子郵件。
- 電話號碼。
- 身分證字號。
- 地址。
- 密碼。
- Gemini API Key。

本專案的 `stay_5_seconds` 只傳送頁面路徑和頁面標題。

正式公開網站也應在頁尾或隱私權頁面說明網站使用 Google Analytics。

使用者可能因為以下原因沒有被完整統計：

- 瀏覽器封鎖追蹤器。
- 使用者拒絕分析 Cookie。
- 使用者使用隱私模式。
- JavaScript 載入失敗。
- 使用者在 5 秒前離開頁面。
- 網路連線中斷。

因此 GA4 顯示的是可被分析工具辨識的統計人數，不是所有真實訪客的絕對人數。

---

## 18. 完成檢查表

```text
[ ] 已建立 GA4 資源
[ ] 已建立 Web 資料串流
[ ] 已取得 G-XXXXXXXXXX 格式的 Measurement ID
[ ] 已修改 build_site.py 的 GA_MEASUREMENT_ID
[ ] 已保留雙引號
[ ] 已執行 python3 -m py_compile
[ ] 已執行 python3 validate_news.py news.json
[ ] 已執行 python3 build_site.py
[ ] index.html 已重新產生
[ ] app.js 已是本次修改版本
[ ] 已上傳 build_site.py
[ ] 已上傳 app.js
[ ] 已上傳 index.html
[ ] 已建立 Pull Request
[ ] Pull Request 已合併到 main
[ ] GitHub Pages 已完成部署
[ ] GA4 即時報表看到網站造訪
[ ] GA4 即時報表看到 stay_5_seconds
[ ] 事件報表可以查看 stay_5_seconds 使用者數
[ ] 已確認沒有把私人資料放進事件
[ ] 已保留備份分支
```

---

## 19. Google 官方參考

- [GA4 使用者指標](https://support.google.com/analytics/answer/12253918?hl=zh-Hant)
- [GA4 事件簡介](https://support.google.com/analytics/answer/9322688?hl=zh-Hant)
- [GA4 參與總覽報表](https://support.google.com/analytics/answer/13391283?hl=zh-Hant)

完成部署後，最常用的查看位置是：

```text
Google Analytics → 報表 → 即時
Google Analytics → 報表 → 生命週期 → 獲取 → 使用者獲取
Google Analytics → 報表 → 生命週期 → 互動 → 事件 → stay_5_seconds
```


---

## 20. 每天台灣時間凌晨 00:00 自動寄送瀏覽報表

本次版本另外加入：

```text
.github/workflows/ga4-report.yml
send_ga4_report.py
```

GitHub Actions 會在每天台灣時間 00:00 左右執行，讀取前一天（台灣時間 00:00 至 23:59）的 GA4 資料，並寄送一封繁體中文電子郵件。

GitHub 的排程使用 UTC，因此程式設定為：

```yaml
cron: '0 16 * * *'
```

這代表台灣時間每天 00:00。GitHub Actions 的排程偶爾可能延遲幾分鐘，並不保證每次精確到整點秒數。

郵件會包含：

- 使用者人數。
- 工作階段數。
- 瀏覽量。
- 停留超過 5 秒的使用者人數。
- `stay_5_seconds` 事件總次數。

這封報表寄送功能不會使用付費伺服器，也不需要 GA4 360 或 BigQuery。

### 20.1 先確認GA4已經收集資料

自動寄信以前，必須先完成前面的 GA4 設定，而且：

1. `build_site.py` 已將 `G-XXXXXXXXXX` 換成自己的 Measurement ID。
2. 新版 `index.html` 已經上傳到 GitHub。
3. GitHub Pages 已完成部署。
4. GA4 即時報表已看得到網站活動。
5. 至少有一筆 `stay_5_seconds` 事件。

如果還沒有資料，郵件中的數字可能是 0，這不一定代表程式錯誤。

### 20.2 找到 GA4 Property ID

GA4 的 Measurement ID 和 Property ID 是不同資料：

```text
Measurement ID：G-XXXXXXXXXX
Property ID：純數字，例如 123456789
```

取得方式：

1. 開啟 https://analytics.google.com/。
2. 選擇 TransBrief 的 GA4 資源。
3. 點擊左下角「管理」。
4. 在「資源」欄位開啟「資源詳細資料」。
5. 複製「資源 ID」或「Property ID」的純數字。
6. 不要把 `G-XXXXXXXXXX` 當成 Property ID。

### 20.3 建立Google Cloud服務帳號

GitHub Actions 需要一個只讀取 GA4 報表的服務帳號。這個服務帳號不是你的 Gmail 登入密碼，也不應該把 JSON 檔案公開。

1. 開啟 https://console.cloud.google.com/。
2. 建立或選擇一個 Google Cloud 專案。
3. 進入「API 和服務」→「程式庫」。
4. 搜尋並啟用「Google Analytics Data API」。
5. 進入「IAM 與管理」→「服務帳號」。
6. 點擊「建立服務帳號」。
7. 名稱可以輸入：

```text
transbrief-ga4-report
```

8. 完成建立後，點擊這個服務帳號。
9. 開啟「金鑰」分頁。
10. 點擊「新增金鑰」→「建立新的金鑰」→選擇「JSON」。
11. 下載 JSON 檔案並暫時保存在安全位置。
12. 不要把 JSON 上傳到 GitHub Repository。
13. 不要把 JSON 貼到公開聊天室或公開問題回報。

### 20.4 將服務帳號加入GA4資源

1. 回到 https://analytics.google.com/。
2. 選擇 TransBrief 資源。
3. 點擊左下角「管理」。
4. 在「資源」欄位點擊「資源存取權管理」。
5. 點擊右上角「＋」→「新增使用者」。
6. 輸入服務帳號 JSON 中的 `client_email`，通常長得像：

```text
transbrief-ga4-report@你的雲端專案.iam.gserviceaccount.com
```

7. 權限選擇「檢視者」或「Viewer」。
8. 不要給「編輯者」或「管理員」權限。
9. 儲存設定。

### 20.5 建立Gmail應用程式密碼

GitHub Actions 會用 Gmail SMTP 寄信。這裡使用的是 Google 的「應用程式密碼」，不是你的 Gmail 登入密碼。

1. 開啟 https://myaccount.google.com/security。
2. 確認 Gmail 帳號已開啟「兩步驟驗證」。
3. 搜尋「應用程式密碼」。
4. 建立一組新的應用程式密碼。
5. 名稱可以輸入：

```text
TransBrief GA4 GitHub Actions
```

6. Google 會顯示一組 16 位數密碼。
7. 只複製這組應用程式密碼到 GitHub Secret。
8. 不要把 Gmail 原本的登入密碼放進 GitHub。

如果你的 Gmail 帳號是公司或學校管理的 Google Workspace 帳號，管理員可能禁止應用程式密碼。遇到這種情況，請改用允許 SMTP 的帳號或管理員核准的寄信方式。

### 20.6 在GitHub建立Secrets

進入你的 Repository：

```text
Settings → Secrets and variables → Actions → New repository secret
```

逐一建立以下 Secret。收件人目前已在工作流程中預設為：

```text
transbriefdaily@gmail.com
```

如果你想保留可在 GitHub 後台修改收件人的彈性，也可以建立以下 Secret 覆蓋預設值：

#### Secret 1：GA4_PROPERTY_ID

Name：

```text
GA4_PROPERTY_ID
```

Secret：貼上 GA4 的純數字 Property ID，例如：

```text
123456789
```

#### Secret 2：GA4_SERVICE_ACCOUNT_JSON

Name：

```text
GA4_SERVICE_ACCOUNT_JSON
```

Secret：把服務帳號 JSON 檔案的完整內容貼上，必須從第一個 `{` 到最後一個 `}`。

注意：

- 不要貼檔案名稱代替內容。
- 不要加入 Markdown 三個反引號。
- 不要把 JSON 提交到 Repository。
- 如果 GitHub 顯示 Secret 已存在，使用「Update」更新，不要公開內容。

#### Secret 3：SMTP_USERNAME

Name：

```text
SMTP_USERNAME
```

Secret：用來寄信的 Gmail 地址，例如：

```text
yourname@gmail.com
```

#### Secret 4：SMTP_APP_PASSWORD

Name：

```text
SMTP_APP_PASSWORD
```

Secret：貼上 Gmail 應用程式密碼。不要貼 Gmail 登入密碼。

#### 可選 Secret：REPORT_EMAIL_TO

Name：

```text
REPORT_EMAIL_TO
```

Secret：你要收到報表的電子郵件地址。例如要改寄到其他信箱，可以填：

```text
yourname@gmail.com
```

如果要寄給多個收件人，可以用逗號分隔：

```text
first@example.com,second@example.com
```

### 20.7 手動測試每日寄信流程

不要等到隔天才第一次測試：

1. 進入 GitHub Repository 的 `Actions`。
2. 左側選擇 `Daily GA4 Visitor Report`。
3. 點擊右上角 `Run workflow`。
4. 分支選擇 `main`。
5. 點擊綠色的 `Run workflow`。
6. 開啟剛才的執行紀錄。
7. 確認以下步驟都是綠色：

```text
Checkout repository
Set up Python
Install GA4 reporting dependencies
Fetch GA4 metrics and send email
```

成功時最後會看到類似：

```text
PASS: 已寄出 2026-12-14 的GA4報表
```

接著到 `REPORT_EMAIL_TO` 指定的信箱查看郵件。如果收件匣沒有看到，請檢查垃圾郵件或促銷內容分類。

### 20.8 常見錯誤

#### `GA4_PROPERTY_ID 必須是純數字`

你填入了 `G-XXXXXXXXXX`。請改成 GA4 資源的純數字 Property ID。

#### `GA4_SERVICE_ACCOUNT_JSON 不是有效的 JSON`

通常是貼上時漏掉 `{`、`}`，或多貼了 Markdown 反引號。請重新從 JSON 檔案複製完整內容。

#### `Permission denied` 或 `User does not have sufficient permissions`

服務帳號還沒有加入 GA4 資源，請回到「資源存取權管理」，確認使用 `client_email` 加入並授予 Viewer。

#### `invalid_grant` 或服務帳號錯誤

請確認 JSON Secret 是同一個服務帳號下載的完整內容，並確認 Google Cloud 專案已啟用 Google Analytics Data API。

#### Gmail `Username and Password not accepted`

請確認：

1. `SMTP_USERNAME` 是完整 Gmail 地址。
2. `SMTP_APP_PASSWORD` 是應用程式密碼，不是 Gmail 登入密碼。
3. Gmail 已開啟兩步驟驗證。
4. 沒有多貼應用程式密碼中的空格。

#### 報表數字是 0

可能原因：

- GA4 剛安裝，尚未有資料。
- GA4 資料仍在處理中。
- 日期選擇的是昨日，而昨日沒有訪客。
- GA4 Measurement ID 尚未正確部署到 GitHub Pages。
- 服務帳號讀取了錯誤的 Property。

### 20.9 安全檢查

請確認以下資料只存在 GitHub Secrets：

```text
GA4_SERVICE_ACCOUNT_JSON
SMTP_APP_PASSWORD
```

以下資料可以作為普通設定或文件內容，但不要誤認為密碼：

```text
GA4_PROPERTY_ID
GA_MEASUREMENT_ID
```

如果曾經把服務帳號 JSON 或 Gmail 應用程式密碼提交到公開 Repository，請立即刪除並到 Google Cloud 或 Google 帳戶撤銷、重新建立金鑰。只刪除 GitHub 檔案不代表已經撤銷外洩的金鑰。
