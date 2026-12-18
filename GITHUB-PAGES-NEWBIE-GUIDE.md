# TransBrief 上傳 GitHub Pages 新手手冊

本手冊的目標是把目前的 TransBrief 靜態網站放到：

`https://transbriefdaily.github.io/NEWS/`

網站會使用 GitHub Pages 發布，並由 GitHub Actions 在台灣時間每天 07:00、12:00、18:00 更新新聞。GitHub Pages 與目前的 Manus 網站是兩個不同的發布位置；這份手冊只處理 `transbriefdaily/NEWS`。

## 先知道目前版本做了什麼

目前專案已經準備好以下檔案：

- `index.html`
- `news-1.html` 到 `news-5.html`
- `impact.html`
- `support.html`
- `styles.css`、`styles.min.css`
- `app.js`、`app.min.js`
- `assets/images/`
- `update_news.py`
- `validate_news.py`
- `build_site.py`
- `.github/workflows/update-news.yml`
- `.github/workflows/deploy-pages.yml`

`build_site.py` 已將 canonical、Open Graph 與 sitemap 設定為 GitHub Pages 網址。專案網站的正確網址是：

`https://transbriefdaily.github.io/NEWS/`

首頁若要跳到指定區塊，可以使用 `#news`，但 `#news` 不會寫入 canonical 或 sitemap。

## 第 1 步：確認 GitHub repository

用瀏覽器開啟：

[https://github.com/transbriefdaily/NEWS](https://github.com/transbriefdaily/NEWS)

確認網址中的帳號是 `transbriefdaily`，repository 名稱是 `NEWS`，分支名稱是 `main`。

GitHub 官方說明指出，GitHub Free 可以在公開 repository 使用 GitHub Pages。Project site 的預設網址格式是：

`https://帳號.github.io/Repository名稱/`

因此本專案會是：

`https://transbriefdaily.github.io/NEWS/`

參考：[GitHub Pages 官方說明](https://docs.github.com/en/pages/getting-started-with-github-pages/about-github-pages)

## 第 2 步：先備份 repository

在 GitHub repository 頁面點選 **Code**，再點 **Download ZIP**，把目前版本下載到手機或電腦保存。

不要直接刪除現有內容。若 repository 已有重要檔案，請先保留備份，再把本專案檔案放入 repository。

## 第 3 步：把本專案檔案上傳到 repository

### 方法 A：用 GitHub 網頁上傳

這個方法適合不熟悉終端機的新手。

1. 開啟 `transbriefdaily/NEWS` repository。
2. 切換到 `main` 分支。
3. 點選 **Add file**。
4. 選擇 **Upload files**。
5. 把 TransBrief 專案根目錄內的檔案全部拖曳進去。
6. 確認下列隱藏資料夾也有上傳：

   ```text
   .github/workflows/update-news.yml
   .github/workflows/deploy-pages.yml
   ```

7. 確認根目錄可以看到 `index.html`、`news.json`、`build_site.py` 與 `package.json`。
8. 在頁面下方的 commit 欄位輸入：

   ```text
   Prepare TransBrief for GitHub Pages
   ```

9. 選擇提交到 `main`。
10. 點 **Commit changes**。

若網頁上傳畫面沒有顯示 `.github`，請先在 repository 中使用 **Add file → Create new file**，檔名輸入：

```text
.github/workflows/update-news.yml
```

再把檔案內容貼上。接著用同樣方式建立：

```text
.github/workflows/deploy-pages.yml
```

### 方法 B：用電腦終端機

如果你使用 Windows，建議安裝 GitHub Desktop；如果你使用 macOS 或 Linux，可以使用 Terminal。

```bash
git clone https://github.com/transbriefdaily/NEWS.git
cd NEWS
```

把本專案所有檔案複製到 `NEWS` 資料夾。確認 `.github/workflows/` 也被複製進去，然後執行：

```bash
git add .
git commit -m "Prepare TransBrief for GitHub Pages"
git branch -M main
git push origin main
```

如果 `git push` 要求登入，請依 GitHub 顯示的登入流程完成，不要把 Personal Access Token 寫進檔案或訊息。

## 第 4 步：設定 Actions 寫入權限

新聞更新成功後，需要把新的 `news.json`、`news_archive.json`、HTML 與旁白稿提交回 `main`。因此請設定寫入權限：

1. 開啟 repository。
2. 點上方 **Settings**。
3. 左側選 **Actions**。
4. 選 **General**。
5. 找到 **Workflow permissions**。
6. 選擇 **Read and write permissions**。
7. 點 **Save**。

Workflow 本身也已經寫入：

```yaml
permissions:
  contents: write
```

這兩個設定都要存在。若 repository 的設定仍是唯讀，新聞更新會成功抓取，但最後的 commit 或 push 會失敗。

## 第 5 步：設定 GitHub Pages

1. 開啟 repository。
2. 點 **Settings**。
3. 左側選 **Pages**。
4. 在 **Build and deployment** 的 **Source** 選：

   ```text
   GitHub Actions
   ```

5. 不要選 **Deploy from a branch**。
6. 儲存設定。

本專案的 `deploy-pages.yml` 使用 GitHub 官方建議的 `configure-pages`、`upload-pages-artifact` 與 `deploy-pages` 流程。

參考：[設定 GitHub Pages 發布來源](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

## 第 6 步：建立 Gemini API Secret

新聞更新程式需要模型產生雙語原創摘要。API key 只能放在 GitHub Secret，不能放在 Python、JSON、Markdown 或公開網站。

1. 開啟 repository 的 **Settings**。
2. 左側選 **Secrets and variables**。
3. 點 **Actions**。
4. 點 **New repository secret**。
5. Name 輸入：

   ```text
   GEMINI_API_KEY
   ```

6. Secret 貼上你自己的 Gemini API key。
7. 點 **Add secret**。

不要把 API key 放在：

- `update_news.py`
- `news.json`
- `README.md`
- GitHub issue
- 網站 HTML
- ZIP 檔
- 螢幕截圖

Gemini 免費額度、模型可用性與配額可能變動。請在 Google AI Studio 或你的 Google 帳戶頁面確認目前方案。不要為了這個網站自行開啟不必要的計費或自動加值。

參考：[GitHub Actions Secrets 官方說明](https://docs.github.com/actions/security-guides/using-secrets-in-github-actions)

## 第 7 步：先手動測試新聞更新

不要先等排程。先手動執行一次，確認 Secret、來源與權限都正常。

1. 開啟 repository。
2. 點上方 **Actions**。
3. 左側選 **TransBrief scheduled news update**。
4. 點右側 **Run workflow**。
5. Branch 選 `main`。
6. 點綠色的 **Run workflow**。
7. 點進最新的一次執行紀錄。
8. 等待所有步驟完成。

成功的流程會完成：

1. 下載 `main` 分支。
2. 抓取台灣與全球白名單來源。
3. 排除 `news_archive.json` 已經發布過的網址。
4. 產生五則中英文標題、摘要與內文。
5. 檢查來源 HTTPS、網域、授權名稱、授權頁與署名。
6. 執行 Python 語法檢查與網站建置。
7. 提交新的 `news.json` 與 HTML。
8. 觸發 Pages 部署流程。

## 第 8 步：確認 GitHub Pages 部署

新聞更新成功後，開啟 **Actions**，找到：

```text
Deploy TransBrief to GitHub Pages
```

確認最新執行顯示綠色勾勾。接著開啟：

[https://transbriefdaily.github.io/NEWS/](https://transbriefdaily.github.io/NEWS/)

逐一測試：

- 首頁
- 第一則到第五則新聞
- 台灣影響頁
- 支援頁
- 中文與英文旁白按鈕
- 原始來源按鈕
- Portaly 支援按鈕

第一次部署或更新後可能需要等幾分鐘。若手機仍顯示舊畫面，請用無痕視窗重新開啟，或清除瀏覽器快取。

## 第 9 步：確認每日三個排程

目前排程使用 GitHub Actions 的 UTC 時間：

| 台灣時間 | GitHub Actions UTC cron |
|---|---|
| 07:00 | `0 23 * * *`，前一天 23:00 UTC |
| 12:00 | `0 4 * * *` |
| 18:00 | `0 10 * * *` |

GitHub 官方支援 `schedule` 使用 POSIX cron。排程以 default branch 最新 commit 執行，尖峰時段可能延遲。

參考：[GitHub Actions workflow syntax](https://docs.github.com/actions/using-workflows/workflow-syntax-for-github-actions)

## 為什麼現在有兩個 workflow

`update-news.yml` 負責抓取、產生、驗證與提交新聞。

`deploy-pages.yml` 負責建置與發布 Pages。

目前部署 workflow 同時支援：

- 使用者直接 push 到 `main` 時發布。
- `TransBrief scheduled news update` 成功完成後，使用 `workflow_run` 發布。
- 使用者在 Actions 頁面手動發布。

這個 `workflow_run` 設計是必要的。GitHub 官方說明指出，使用 `GITHUB_TOKEN` 推送的 commit 不會再次觸發一般 `push` workflow。若只依賴 `push`，每日新聞可能已提交但沒有發布到 Pages。

參考：[GitHub Actions 事件觸發規則](https://docs.github.com/actions/using-workflows/events-that-trigger-workflows)

## 常見錯誤與處理方法

### `GEMINI_API_KEY 未設定`

回到 **Settings → Secrets and variables → Actions**，確認 Secret 名稱完全是 `GEMINI_API_KEY`。大小寫、底線都不能錯。

### `Permission denied` 或 `failed to push`

回到 **Settings → Actions → General → Workflow permissions**，選 **Read and write permissions** 後儲存，再重新執行 workflow。

### `授權白名單來源不足五則`

這是安全停止。程式不會拿未授權網站補足，也不會清空目前版本。等待下一個時段，或到 Actions 手動重跑。

### Pages workflow 沒有啟動

先確認：

1. Pages Source 是 `GitHub Actions`。
2. `deploy-pages.yml` 位於 `.github/workflows/`。
3. `TransBrief scheduled news update` 是綠色成功。
4. 目前分支是 `main`。
5. workflow 檔案已經提交到 default branch。

### 網站出現 404

確認網址有包含 repository 子路徑：

```text
https://transbriefdaily.github.io/NEWS/
```

不要開啟：

```text
https://transbriefdaily.github.io/
```

除非你另外建立名為 `transbriefdaily.github.io` 的 user site repository。

### 網站有更新但手機看到舊內容

先等待幾分鐘，再使用無痕視窗開啟。也可以在網址後暫時加上查詢字串，例如：

```text
https://transbriefdaily.github.io/NEWS/?v=2
```

## 免費與授權限制

GitHub 官方目前說明指出，公開 repository 的標準 GitHub-hosted runner 可免費使用，GitHub Pages 也可免費使用。GitHub Free 公開 repository 的 Pages 可用性不代表新聞來源自動取得授權；新聞內容仍必須遵守來源條款。

本專案只使用程式白名單中的政府開放資料、Creative Commons 或逐項判斷為 Public Domain 的官方文字內容。每則新聞保留來源、授權與署名。NASA 與 NOAA 內容仍須排除第三方照片、商標、外部引用及另有版權標示的內容。NSTC 與農業部 RSS 有非商業與署名等限制；若網站未來營利，應先向來源方確認。

參考：[GitHub Actions billing](https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions)

## 明天照著做的最短清單

- [ ] 備份目前 `transbriefdaily/NEWS`。
- [ ] 上傳專案所有檔案。
- [ ] 確認 `.github/workflows/` 沒有被漏掉。
- [ ] Pages Source 設為 `GitHub Actions`。
- [ ] Actions Workflow permissions 設為 `Read and write permissions`。
- [ ] 建立 `GEMINI_API_KEY` repository secret。
- [ ] 手動執行 `TransBrief scheduled news update`。
- [ ] 確認新聞更新 workflow 綠色。
- [ ] 確認 Pages workflow 綠色。
- [ ] 開啟 `https://transbriefdaily.github.io/NEWS/`。
- [ ] 用手機測試八個頁面與旁白按鈕。
