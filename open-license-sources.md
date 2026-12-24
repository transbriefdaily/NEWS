# TransBrief 開放授權來源核對紀錄

核對日期：2026-12-18（台灣時間）

## 英文來源（優先至少 4 則）

- 英文 Wikinews Atom：`https://en.wikinews.org/w/index.php?title=Special:RecentChanges&feed=atom&days=30&namespace=0`
  - 授權說明：`https://en.wikinews.org/wiki/Wikinews:Copyright`
  - 依文章頁面標示使用 CC BY 4.0 或其他明確自由授權；逐篇保留署名與授權連結。
- NASA RSS：`https://www.nasa.gov/rss/dyn/breaking_news.rss`
  - 來源說明：`https://www.nasa.gov/nasa-brand-center/images-and-media/`
  - NASA 內容通常可作事實性編輯使用；排除第三方版權、NASA 標誌、徽章、員工肖像與另有版權標示的內容。本流程不抓圖片。
- NOAA RSS：`https://www.noaa.gov/rss.xml`
  - 來源說明：`https://www.noaa.gov/rss-feeds`
  - 只使用 NOAA 官方文字新聞；逐項排除第三方內容、照片、商標及另有版權標示項目。
- 美國國務院 Press Releases RSS：`https://www.state.gov/rss-feed/press-releases/feed/`
  - 來源說明：`https://www.state.gov/rss-feeds`
  - 著作權說明：`https://www.state.gov/copyright-information`
  - 未標示版權的國務院網站資訊屬 Public Domain；須標明 U.S. Department of State。排除標示版權的照片、圖像、徽章、外部連結與第三方素材。
- 美國勞工部 News Releases RSS：`https://www.dol.gov/rss/releases.xml`
  - 來源說明：`https://www.dol.gov/rss`
  - 著作權說明：`https://www.dol.gov/general/aboutdol/copyright`
  - 聯邦政府製作且未標示其他版權的材料通常屬 Public Domain；須標明 U.S. Department of Labor。排除第三方文字、照片、商標、徽章與另有版權標示的內容。

## 中文來源（英文不足時補足）

- 中文維基新聞 Atom：`https://zh.wikinews.org/w/index.php?title=Special:RecentChanges&feed=atom&days=30&namespace=0`
  - 授權說明：`https://zh.wikinews.org/zh-tw/Template:%E7%B6%AD%E5%9F%BA%E6%96%B0%E8%81%9E%E7%89%88%E6%AC%8A%E7%B0%A1%E6%98%8E%E6%8C%87%E5%8D%97`
  - 除非文章另有明確標示，文字依 CC BY 4.0 提供；逐篇檢查文章授權，不使用 CC BY-ND、CC BY-NC 或未標示授權的文章。
- 行政院 RSS：`https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3`
  - 來源說明：`https://www.ey.gov.tw/Page/5AC44DE3213868A9`
  - 授權依據：台灣政府資料開放授權條款 `https://data.gov.tw/license`；保留機關出處與授權聲明，排除第三方權利內容。
- 經濟部 RSS：`https://www.moea.gov.tw/Mns/populace/news/NewsRSSdetail.aspx?Kind=1`
  - 授權依據：台灣政府資料開放授權條款 `https://data.gov.tw/license`。
- 國家科學及技術委員會 RSS：`https://www.nstc.gov.tw/nstc/rss/news`
  - 來源說明：`https://www.nstc.gov.tw/folksonomy/rss`
  - 官方頁面說明個人／非營利、非商業用途免費使用並須保留出處；若網站轉為營利，應先取得書面確認。
- 農業部 RSS：`https://www.moa.gov.tw/open_data.php?format=rss&func=news_agri`
  - 來源說明：`https://www.moa.gov.tw/ws.php?id=9817`
  - RSS 資訊可在非商業用途內免費使用，須標明每則出處，不得任意更改 XML 連結模式。

## 抓取選稿規則

- 每次目標為 5 則。
- 單一可選 RSS 若回應 403、404 或 429 會跳過；若剩餘合格候選不足 5 則，整次更新停止。
- 先從去除 `news_archive.json` 已發布 URL 後的英文候選中選最多 4 則，正常情況至少 4 則英文。
- 若英文候選不足 4 則，以合格中文候選補足 5 則；若合格候選總數不足 5 則，整次更新停止，不發布不完整版本。
- 每則資料保留來源 URL、來源頁、授權名稱、授權頁與署名。
- 不直接複製 RSS description；只把它當作事實輸入，產生自己的繁體中文與英文編輯摘要。
- 不抓第三方圖片、商標、徽章或未確認版權素材。
- 只抓 HTTPS 且主機必須在程式白名單內的 URL；`news_archive.json` 用 canonical URL 去重。

## 明確排除

- Mongabay 目前使用 CC BY-ND 4.0；禁止衍生改作，因此不納入需要重寫、翻譯或摘要改編的自動流程。
- BBC、Reuters 等一般版權來源不在開放授權抓取白名單內。

## 2026-12-24 授權清理（官方條款逐一查證後）

- 停用紅燈來源：RNZ、BBC、ABC Australia、澳洲政府衛生部；巴西 gov.br 因 CC BY-ND 禁止翻譯改寫一併停用。發布門檻與補位均硬擋紅燈，舊版 7 則過渡顯示除外。
- 新增替代來源：GOV.UK（Open Government Licence v3.0）、Voice of America（自製內容公有領域，AP/Reuters/AFP 第三方稿逐篇排除）、Global Voices（CC BY，標作者）、Beehive 紐西蘭政府（Crown copyright，免費重製含翻譯、註明來源；feed 為 https://www.beehive.govt.nz/rss.xml，本機抓取被 Incapsula 擋，列替補來源）。
- 澳洲統計局 ABS 無現行 RSS（僅 email 通知），未加入。
- 黃燈：勞動部（只用改寫版）；程式強制自撰摘要、不保留來源摘要原文。
- UN News（主 feed／Europe／Africa）：授權需適當標示＋通知聯合國，站主 2026-12-24 決定不寄通知，故移除來源、發布門檻硬擋 news.un.org；舊版 7 則過渡顯示除外。dry run 拿掉後國際候選 17 則（原 23），仍遠超 7。
- 標示：台灣來源顯名＋政府資料開放授權條款－第1版聲明；維基新聞 CC BY 三要素；美國來源事實標示不暗示背書。
- 程式：`OPEN_LICENSE_HOSTS` 改名 `ALLOWED_SOURCE_HOSTS`（僅連結網域白名單），每來源授權分級見 `SOURCE_LICENSE_METADATA`。

## 2026-12-25 授權商用複查後修正（站主批准全部照建議修）

- VOA 移除：官方條款（https://www.insidevoa.com/a/1686739.html）明文限個人、非商業使用，先前「自製內容公有領域」判斷錯誤並更正。來源、替補群組、白名單全移除，發布門檻與補位硬擋 voanews.com。
- 國科會、農業部由綠降黃 facts_only（網站開放宣告與 RSS 專頁非商業條款矛盾，強制自撰英文摘要，同勞動部機制）；農業部宣告未明文採政府資料開放授權，標示改「農業部網站資料開放宣告」，不再標示第1版。
- 網站標示補齊授權連結：build 顯示 licenseUrl 為可點「授權條款」連結（右下純文字風格），滿足 CC BY／OGL／政府資料開放授權顯名聲明的授權連結要件。
- Global Voices 作者署名移至卡片與文章頁頂部（作者＋原文連結＋CC BY 3.0 授權連結，經摘要改寫），符合其 attribution policy。
- 複查分級：綠＝行政院、經濟部、衛福部、教育部、English Wikinews、NOAA、美國國務院、美國勞工部、GOV.UK、Global Voices；黃＝農業部、國科會、勞動部、中文維基新聞、NASA、Beehive；紅＝VOA（已移除）。
