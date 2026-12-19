# TransBrief 完整修正版

請用本資料夾內同名檔案覆蓋 GitHub：build_site.py、update_news.py、validate_news.py、generate_audio.py、app.js、app.min.js、sitemap.xml，以及 .github/workflows/transbrief-scheduled-news-update.yml。

這版已加入：動態 10 網址 sitemap、新聞內容同步的台灣影響英文、保守來源條款標示、台灣／中國／七洲／大洋洲硬性檢查、單一來源與類別上限、中文異常字元檢查、Edge TTS 14 個 MP3 產生步驟。

提交後，到 Actions 手動執行 TransBrief scheduled news update。

本機測試：

```bash
python3 -m pip install edge-tts
python3 -m py_compile build_site.py update_news.py validate_news.py generate_audio.py
REQUIRE_OPEN_LICENSE=1 python3 validate_news.py news.json
npm test
npm run build
python3 -m json.tool manus-routes.json >/dev/null
```

音訊產生測試（需要網路）：

```bash
python3 generate_audio.py
```

部署後確認：

```text
https://transbriefdaily.github.io/NEWS/news-6.html
https://transbriefdaily.github.io/NEWS/news-7.html
https://transbriefdaily.github.io/NEWS/assets/audio/news-1-zh.mp3
https://transbriefdaily.github.io/NEWS/assets/audio/news-7-en.mp3
https://transbriefdaily.github.io/NEWS/sitemap.xml
```
