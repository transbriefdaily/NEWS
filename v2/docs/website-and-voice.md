# 階段5：網站前端與語音

沿用已確認版面方向，程式全部重寫。產生器只讀已驗證的台灣7＋國際7版次資料；缺原文連結、缺授權連結、GA4 ID 格式錯誤時直接失敗。

頁面：首頁、台灣區、國際區、今日新聞、昨日短片、支持、字體、14 個新聞頁、404、RSS、sitemap、分享圖。

語音使用瀏覽器內建 TTS，單一播放狀態機：首頁只念標題＋摘要，其他頁念標題、摘要、內容與 impact；可暫停／繼續／停止；切換新播放會先取消舊播放，避免跨區重疊；英文速度為選定速度的 0.85 倍。

GA4 Measurement ID 由設定注入，不寫死在程式；未設定時只記錄 dataLayer 事件，不載入 GA。事件包含 scroll_50、scroll_bottom、audio_play、social_click。

安全：所有新聞文字 HTML 跳脫，JSON-LD 跳脫 `<`、`>`、`&`，避免 `</script>` 注入。

## 正式站比對後補齊（2026-12-25）

- 訂閱 YouTube 每頁只留一個，放在英文播放鍵右手邊（昨日短片／支持頁放主要動作區）；頁首無訂閱鈕。FB／IG 只放頁尾 34px 小圖示，電子報與支持／捐贈為文字連結。
- Portaly 支持連結經正式站支持頁與 repo 查證：https://portaly.cc/transbriefdaily/support
- 頁尾電子報訂閱表單、跳至主要內容、品牌印章與浮水印文字；無「分享這一頁」，「分享這則」縮小放該則右下方。
- 來源名稱直接連到原文，與分享同放該則右下方並縮小；授權文靠右對齊；無「新聞頁」按鈕。
- 播放鈕靠左並縮小，文字「中文／English」；播放全部「中文七則／English (7)」，今日新聞「中文十四則／English (14)」。
- 台灣區／國際區／今日新聞前 3 則大卡、其餘折疊展開；英文折疊；新聞頁上一則／下一則。
- 播放器改 compact fixed-height 52px 底部 bar，預設隱藏，含播放／暫停、跳則、上一則、下一則、速度、語言、停止與進度；手機一列不換行，不隨字體放大。
- 預覽資料改用正式版真實來源名稱、原文 URL、授權與署名，不再顯示「測試來源」。
- SEO 補 canonical、keywords、robots、Open Graph、Twitter card、NewsMediaOrganization／NewsArticle JSON-LD、robots.txt、icon.svg；GA 事件補 stay_5_seconds、story_open、share_click。
