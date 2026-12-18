# TransBrief 免費與內容授權核對結果

核對日期：2026-12-15（台灣時間）

## 目前結論

TransBrief 的自動更新程式已移除 BBC RSS，改成只抓取程式內明確列出的台灣與全球政府／開放授權白名單來源。台灣來源包括國家科學及技術委員會、行政院、經濟部與農業部 RSS；全球來源包括 Wikinews、NASA 與 NOAA。Wikinews 2024-12-16 以後發布的內容依官方頁面使用 CC BY 4.0；NASA／NOAA 官方文字通常為 Public Domain；台灣政府資料依台灣政府資料開放授權條款使用。所有來源都逐項排除第三方權利內容，本網站不抓取圖片。

這個設計比原本 BBC RSS＋Gemini 的方案更符合「只使用政府開放或 Creative Commons 資料源」的要求，但仍不是法律上的百分之百免責。程式只能執行網域、HTTPS、授權欄位與來源白名單檢查，無法自動判斷每張圖片、商標、第三方引文或個人資料的完整權利狀態。

## 程式採取的保護措施

1. `SOURCE_CATALOG` 是唯一來源白名單，未知來源不會被抓取。
2. 每個來源都記錄 `license`、`licenseUrl`、`attribution` 與 `sourcePage`。
3. 每則自動新聞會在來源欄顯示原文連結與授權／署名資訊。
4. 來源網址必須是 HTTPS，且主機必須符合該來源白名單。
5. `news_archive.json` 會避免重複發布同一個來源 URL。
6. 候選少於五則、XML 錯誤、AI 回傳格式錯誤或來源欄位缺失時，整次更新停止。
7. AI 被要求使用自己的雙語文字，不直接把來源 description 當成英文摘要；程式也會拒絕疑似直接複製來源標題的結果。
8. 不下載第三方新聞圖片、不使用 BBC logo、不使用 NASA 或政府機關徽章作為新聞圖片。

## 使用限制

- NSTC RSS 的官方說明是個人／非營利、非商業用途免費使用；若網站未來放廣告、營利或為公司服務，應先取得書面確認。
- 農業部 RSS 的官方說明是非商業用途免費使用，須標明每則出處，且不得任意更改 XML 內容連結模式；若用途改變，應先取得確認。
- NASA 內容可能包含第三方素材；看到個別頁面有明確版權、攝影者或外部機構標示時，不應使用該項目。
- NOAA 僅使用官方文字 feed；若個別頁面含第三方內容、照片、商標或另有版權標示，不應使用該項目。
- Wikinews 文章應依 CC BY 4.0 要求保留適當署名、授權連結與修改說明；如果日後加入較早日期的內容，需依該篇文章適用的舊授權判斷。
- 政府開放資料通常仍不授與商標、專利或第三人權利，也可能涉及個人資料保護。
- GitHub Pages 的免費與 Actions 的免費，與新聞內容的授權是兩個不同問題。

## 官方參考

- [Wikinews Copyright](https://en.wikinews.org/wiki/Wikinews:Copyright)
- [Creative Commons BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- [NSTC RSS 服務](https://www.nstc.gov.tw/folksonomy/rss)
- [NASA RSS Feeds](https://www.nasa.gov/rss-feeds/)
- [NASA Images and Media Guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- [NOAA RSS Feeds](https://www.noaa.gov/rss-feeds)
- [農業部 RSS 說明](https://www.moa.gov.tw/ws.php?id=9817)
- [台灣政府資料開放授權條款](https://data.gov.tw/license)
- [GitHub Actions billing](https://docs.github.com/billing/managing-billing-for-github-actions/about-billing-for-github-actions)
- [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)
- [Gemini API billing](https://ai.google.dev/gemini-api/docs/billing)

這不是法律意見。若網站要營利、放廣告、服務公司、處理個人資料，或在台灣以外地區營運，仍應向當地智慧財產權律師或資料來源方確認。
