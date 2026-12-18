# TransBrief GitHub Pages 與授權來源自動更新手冊

這是明天上傳 GitHub Pages 的完整操作說明。專案包含兩個 GitHub Actions：

- `.github/workflows/update-news.yml`：每天台灣時間 07:00、12:00、18:00 抓取授權白名單來源，選出五則未發布內容，產生雙語原創摘要，通過驗證後提交。
- `.github/workflows/deploy-pages.yml`：一般 `main` 提交會發布；每日更新 workflow 完成後則用 `workflow_run` 重新建置並發布。這避免 GitHub 官方所述的 `GITHUB_TOKEN` 推送不會再次觸發一般 `push` workflow 問題。

正式網址：

`https://transbriefdaily.github.io/NEWS/`

首頁定位網址：

`https://transbriefdaily.github.io/NEWS/#news`

`#news` 只是頁面定位，不會放入 canonical 或 sitemap。

## 先看這個重要提醒

來源包中的 `news.json` 與七個 HTML 頁面已經是目前通過開放授權驗證的展示快照。新的 `update_news.py` 只會抓取下方白名單來源。明天上傳後，仍請先手動執行一次 `TransBrief scheduled news update`，確認 GitHub Actions 能用你的 Secret 產生並提交新版。

如果你要求網站從第一分鐘起就完全不含舊版來源，請先不要發布現有 `dist/`，而是完成第一次成功的自動更新後，再讓 `Deploy TransBrief to GitHub Pages` 發布。

本版本的 `deploy-pages.yml` 已經內建 `REQUIRE_OPEN_LICENSE=1` 閘門；如果第一次 push 時看到 Pages workflow 失敗，且訊息指出既有資料不是開放授權白名單，這是預期的安全阻擋。先手動執行新聞更新，更新成功提交後，Pages workflow 才會通過。

## 一、這次程式使用哪些來源

`update_news.py` 已移除 BBC RSS，現在只接受程式內明確列出的白名單：

1. **台灣來源**：國家科學及技術委員會、行政院、經濟部與農業部 RSS。政府資料依台灣政府資料開放授權條款使用；NSTC 與農業部 RSS 另有非商業、署名或不得任意改變連結模式等限制，程式會保留來源與授權資訊。
2. **全球來源**：Wikinews、NASA 與 NOAA。Wikinews 2024-12-16 以後發布的內容依官方說明使用 CC BY 4.0；NASA／NOAA 官方文字通常為 Public Domain，但程式逐項排除第三方權利，不使用圖片，也不使用另有版權標示的素材。

官方授權參考：台灣政府資料開放授權條款（https://data.gov.tw/license）、農業部 RSS 說明（https://www.moa.gov.tw/ws.php?id=9817）、Wikinews Copyright（https://en.wikinews.org/wiki/Wikinews:Copyright）、NASA RSS（https://www.nasa.gov/rss-feeds/）與 NOAA RSS（https://www.noaa.gov/rss-feeds）。

程式會檢查：

- feed 必須是 HTTPS。
- 文章網址的網域必須符合來源白名單。
- 來源必須包含授權名稱、授權頁與署名文字。
- 已發布 URL 會由 `news_archive.json` 去重。
- 候選不足五則時整次更新停止，不會清空上一版。
- AI 必須回傳五則，且要使用自己的中英文標題、摘要與內文；不得直接使用 RSS description 作為英文摘要。

這是降低風險的技術設計，不是百分之百法律免責。政府資料仍可能包含第三方內容、照片、商標或個人資料；本流程不抓圖片，若來源頁明確標示第三方權利，應停用該項目。

## 二、確認 GitHub repository

請登入 GitHub，確認 repository 是：

`https://github.com/transbriefdaily/NEWS`

名稱必須完全是 `NEWS`。若尚未建立，請建立 Public repository，因為 GitHub Free 的 GitHub Pages 需要公開 repository。

## 三、上傳所有檔案

最穩定的做法是先解壓縮完整來源包，再在 `transbrief` 資料夾執行：

```bash
git init
git branch -M main
git remote add origin https://github.com/transbriefdaily/NEWS.git
git add .
git commit -m "Initial TransBrief open-license news site"
git push -u origin main
```

如果 repository 已有檔案，請先備份，不要直接覆蓋其他重要內容。以下隱藏資料夾一定要上傳：

```text
.github/workflows/
```

裡面必須有：

```text
update-news.yml
deploy-pages.yml
```

## 四、啟用 GitHub Actions 寫入權限

在 repository：

```text
Settings
→ Actions
→ General
→ Workflow permissions
→ Read and write permissions
→ Save
```

更新流程需要將 `news.json`、`news-1.html` 至 `news-5.html`、`impact.html` 與 `news_archive.json` 提交回 `main`。

## 五、啟用 GitHub Pages

在 repository：

```text
Settings
→ Pages
→ Build and deployment
→ Source
→ GitHub Actions
```

請選 `GitHub Actions`，不要選 `Deploy from a branch`。第一次發布可能需要幾分鐘。

## 六、設定 Gemini Free Tier API key

本流程使用 Gemini 產生雙語原創摘要，但只會把授權白名單來源的候選內容送入模型。API key 只放在 GitHub Secret：

1. 取得你自己的 Gemini API key。
2. 到 `Settings`。
3. 點 `Secrets and variables` → `Actions`。
4. 點 `New repository secret`。
5. Name 填：`GEMINI_API_KEY`
6. Secret 貼上 API key。
7. 點 `Add secret`。

不要把 API key 寫入 `update_news.py`、`news.json`、README 或公開 repository。為避免意外收費，不要連結 Google Cloud billing 或啟用自動加值；Free Tier 的配額與模型規則可能變動。

## 七、第一次手動測試

先不要等待排程，請手動執行：

1. 點 `Actions`。
2. 左側選 `TransBrief scheduled news update`。
3. 點右側 `Run workflow`。
4. Branch 選 `main`。
5. 點綠色 `Run workflow`。

成功時會依序完成：

1. 抓取台灣與全球白名單來源，包括行政院、經濟部、NSTC、農業部、Wikinews、NASA 與 NOAA；暫時無法使用的來源會依程式安全規則處理，候選不足五則時整次停止。
2. 排除 `news_archive.json` 內的來源。
3. 產生五則中英文原創摘要。
4. 驗證授權欄位、來源 HTTPS 與新聞 schema。
5. 執行 `npm run build`。
6. 通過後才提交更新。

接著確認 `Deploy TransBrief to GitHub Pages` 顯示綠色，再開啟：

`https://transbriefdaily.github.io/NEWS/`

如果第一次沒有顯示新內容，請等待 GitHub Pages 建置與快取完成，再用無痕視窗開啟。

## 八、每日排程時間

GitHub Actions cron 使用 UTC；台灣全年為 UTC+8：

| 台灣時間 | GitHub Actions cron |
|---|---:|
| 07:00 | `0 23 * * *`，UTC 前一天 23:00 |
| 12:00 | `0 4 * * *`，UTC 當日 04:00 |
| 18:00 | `0 10 * * *`，UTC 當日 10:00 |

GitHub 排程在高峰時可能延遲幾分鐘，手動執行仍可立即測試。

`deploy-pages.yml` 使用 `workflow_run` 接在新聞更新完成後。新聞更新失敗時不會發布半成品；更新成功後，部署 workflow 會重新 checkout `main` 的最新提交再發布。

## 九、什麼情況會停止更新

以下任一情況發生，Action 會失敗並保留上一版：

- Gemini Secret 沒有設定或 API 失效。
- 白名單來源無法連線或 XML 格式錯誤。
- 來源網址不是 HTTPS，或網域不在白名單。
- 候選新聞不足五則。
- AI 回傳不是五則，或 sourceIndex/sourceId 不一致。
- AI 內容疑似直接複製來源標題。
- 授權名稱、授權頁或署名欄位缺失。
- `validate_news.py`、`npm test` 或 `npm run build` 失敗。

失敗不會清空網站，也不會提交半成品。到 `Actions` 點開紅色執行紀錄，查看最後一個紅色步驟。

## 十、明天上傳前檢查清單

- [ ] repository 是 `transbriefdaily/NEWS`。
- [ ] `.github/workflows/update-news.yml` 已上傳。
- [ ] `.github/workflows/deploy-pages.yml` 已上傳。
- [ ] Actions 權限是 `Read and write permissions`。
- [ ] Pages Source 是 `GitHub Actions`。
- [ ] 已新增 `GEMINI_API_KEY` Secret。
- [ ] 沒有把 API key 寫入檔案。
- [ ] 第一次已手動執行更新 workflow。
- [ ] 更新與發布兩個 workflow 都是綠色。
- [ ] 網址是 `https://transbriefdaily.github.io/NEWS/`。

## 官方授權參考

- [Wikinews Copyright](https://en.wikinews.org/wiki/Wikinews:Copyright)
- [Creative Commons BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- [NSTC RSS 服務](https://www.nstc.gov.tw/folksonomy/rss)
- [NASA RSS Feeds](https://www.nasa.gov/rss-feeds/)
- [NASA Images and Media Guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- [台灣政府資料開放授權條款](https://data.gov.tw/license)
- [GitHub Actions billing](https://docs.github.com/billing/managing-billing-for-github-actions/about-billing-for-github-actions)
- [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)
- [Gemini API billing](https://ai.google.dev/gemini-api/docs/billing)
