import json
import re
import unittest

import build_site
from check_build import REQUIRED_FILES


def load_fixture():
    with open("tests/fixtures/news14.json", encoding="utf-8") as f:
        return json.load(f)


def ld_blocks(html):
    return [json.loads(x) for x in re.findall(r'application/ld\+json">(.*?)</script>', html, re.S)]


class EvergreenGuides(unittest.TestCase):
    def setUp(self):
        self.data = load_fixture()
        build_site.set_playlist(self.data)
        self.list_html = build_site.render_guides(self.data)
        build_site.set_guide_playlist()
        self.article_html = build_site.render_guide_article(self.data)
        build_site.set_playlist(self.data)

    def test_nav_has_guides_after_today(self):
        # 站主 2026-12-27 指示：民生指南放在今日新聞的右手邊
        html = build_site.render_support(self.data)
        self.assertIn('href="guides.html">民生指南<', html)
        self.assertLess(html.index('href="today.html">今日新聞<'),
                        html.index('href="guides.html">民生指南<'))
        self.assertLess(html.index('href="guides.html">民生指南<'),
                        html.index('href="yesterday.html">昨日短片<'))
        self.assertNotIn('href="support.html">支持<', html)

    def test_support_page_paused_sponsorship(self):
        # 站主 2027-01-01 核准：支持頁本身寫上「暫停接受贊助」，拿掉不能用的 Portaly 按鈕
        html = build_site.render_support(self.data)
        self.assertIn("暫停接受贊助", html)
        self.assertNotIn("portaly.cc/transbriefdaily/support", html)

    def test_list_page_final_layout(self):
        html = self.list_html
        self.assertIn("民生指南 · ", html)
        self.assertIn("EVERYDAY GUIDES", html)
        # 定案 A 版介紹文，英文段不放
        self.assertIn("民生問題一次講清楚，附上官方來源，有新消息就更新。第一篇：普發一萬元懶人包。", html)
        # 列表卡：閱讀全文獨占一列、連到單篇頁
        self.assertIn('class="eg-read" href="guide-1.html"', html)
        self.assertIn('<span class="eg-read-text">閱讀全文</span>', html)
        # 列表卡授權：正式站 PR #21 元件，點開有完整出處內容
        self.assertIn('class="license-wrap"', html)
        self.assertIn("政府資料開放授權條款", html)
        self.assertIn("財政部、行政院、刑事警察局等政府機關", html)
        self.assertIn('property="og:type" content="website"', html)
        self.assertNotIn("常青專題", html)
        self.assertNotIn("專題頁預覽", html)

    def test_article_page_seo(self):
        html = self.article_html
        self.assertIn('property="og:type" content="article"', html)
        blocks = ld_blocks(html)
        article = [b for b in blocks if b.get("@type") == "NewsArticle"]
        self.assertEqual(len(article), 1)
        a = article[0]
        self.assertEqual(a["headline"], build_site.GUIDE_TITLE)
        self.assertEqual(a["image"], ["https://transbriefdaily.github.io/NEWS/assets/images/share-1200x630.jpg"])
        self.assertEqual(a["author"]["name"], "譯界簡報 TransBrief")
        self.assertEqual(
            a["publisher"]["logo"]["url"],
            "https://transbriefdaily.github.io/NEWS/assets/images/icon-128.webp",
        )
        self.assertEqual(a["mainEntityOfPage"], "https://transbriefdaily.github.io/NEWS/guide-1.html")

    def test_article_page_layout_rules(self):
        html = self.article_html
        # 分類標籤＋發布／最後更新（正式站統一格式）
        self.assertIn('<span class="region-tag">民生指南</span>', html)
        self.assertIn("發布：2026/12/26 21:30（台灣時間）", html)
        # 只有中文語音鈕、英文 Summary 不恢復
        self.assertIn('data-play-lang="zh"', html)
        self.assertNotIn('data-play-lang="en"', html)
        self.assertNotIn("English Summary", html)
        # 輔助區塊預設收合、手風琴腳本在頁內
        self.assertIn('id="eg-sources-body" hidden', html)
        self.assertIn('id="eg-pending-body" hidden', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn("egScrollToFold", html)
        # 授權標示在查證區內、官方來源連結清單上方
        self.assertLess(html.index("eg-sources-body"), html.index('class="license-wrap"'))
        self.assertLess(html.index("官方來源連結"), html.index('class="license-wrap"'))
        self.assertLess(html.index('class="license-wrap"'), html.index("mof.gov.tw/singlehtml"))
        # 分享鈕（頁首＋單篇頁比照單篇新聞頁）
        self.assertIn("分享這一頁", html)
        self.assertIn("分享這則", html)
        self.assertNotIn("常青專題", html)

    def test_guide_playlist_is_chinese_article_only(self):
        build_site.set_guide_playlist()
        try:
            self.assertEqual(len(build_site.PLAYLIST), 1)
            track = build_site.PLAYLIST[0]
            self.assertEqual(track["region"], "民生指南")
            self.assertTrue(track["zhText"].startswith(build_site.GUIDE_TITLE))
            self.assertIn("先講結論", track["zhText"])
            self.assertNotIn("查證註記", track["zhText"])
            self.assertEqual(track["href"], "guide-1.html")
        finally:
            build_site.set_playlist(self.data)

    def test_sitemap_and_checklist_and_package(self):
        sitemap = build_site.render_sitemap(self.data)
        self.assertIn("https://transbriefdaily.github.io/NEWS/guides.html", sitemap)
        self.assertIn("https://transbriefdaily.github.io/NEWS/guide-1.html", sitemap)
        self.assertIn("https://transbriefdaily.github.io/NEWS/guide-2.html", sitemap)
        self.assertIn("guides.html", REQUIRED_FILES)
        self.assertIn("guide-1.html", REQUIRED_FILES)
        self.assertIn("guide-2.html", REQUIRED_FILES)
        build = json.loads(open("package.json", encoding="utf-8").read())["scripts"]["build"]
        self.assertIn("guides.html", build)
        self.assertIn("guide-1.html", build)
        self.assertIn("guide-2.html", build)


class EvergreenGuide2(unittest.TestCase):
    def setUp(self):
        self.data = load_fixture()
        build_site.set_playlist(self.data)
        self.list_html = build_site.render_guides(self.data)
        build_site.set_guide2_playlist()
        self.article_html = build_site.render_guide2_article(self.data)
        build_site.set_playlist(self.data)

    def test_list_has_second_card_newest_first(self):
        html = self.list_html
        self.assertIn('class="eg-read" href="guide-2.html"', html)
        self.assertIn(build_site.GUIDE2_TITLE, html)
        self.assertIn(build_site.GUIDE2_DATE_LABEL, html)
        # 新篇在前、第一篇在後，兩張卡都在
        self.assertLess(html.index('href="guide-2.html"'), html.index('href="guide-1.html"'))
        self.assertIn("勞動部、財政部、衛福部、內政部、交通部、行政院等政府機關", html)

    def test_article_page_seo(self):
        html = self.article_html
        self.assertIn('property="og:type" content="article"', html)
        blocks = ld_blocks(html)
        article = [b for b in blocks if b.get("@type") == "NewsArticle"]
        self.assertEqual(len(article), 1)
        a = article[0]
        self.assertEqual(a["headline"], build_site.GUIDE2_TITLE)
        self.assertEqual(a["mainEntityOfPage"], "https://transbriefdaily.github.io/NEWS/guide-2.html")
        self.assertEqual(a["datePublished"], build_site.GUIDE2_PUBLISHED_ISO)

    def test_article_page_layout_rules(self):
        html = self.article_html
        self.assertIn('<span class="region-tag">民生指南</span>', html)
        self.assertIn(f"發布：{build_site.GUIDE2_DATE_LABEL}", html)
        # 只有中文語音鈕、英文 Summary 不恢復
        self.assertIn('data-play-lang="zh"', html)
        self.assertNotIn('data-play-lang="en"', html)
        self.assertNotIn("English Summary", html)
        # 輔助區塊預設收合、手風琴腳本在頁內
        self.assertIn('id="eg-sources-body" hidden', html)
        self.assertIn('id="eg-pending-body" hidden', html)
        self.assertIn("egScrollToFold", html)
        # 授權標示在查證區內、資料來源清單上方（本文區也有同網址，故只在收合區內比順序）
        self.assertLess(html.index("eg-sources-body"), html.index('class="license-wrap"'))
        self.assertLess(html.index("資料來源"), html.index('class="license-wrap"'))
        fold = html[html.index("eg-sources-body"):]
        self.assertLess(fold.index('class="license-wrap"'), fold.index("mol.gov.tw/1607/1632/1633/102791"))
        self.assertIn("分享這一頁", html)
        self.assertIn("分享這則", html)
        self.assertNotIn("常青專題", html)

    def test_article_content_order_and_key_items(self):
        html = self.article_html
        # 站主定案排序：減稅區在發錢區之前
        self.assertLess(html.index("二、政府少收：減稅"), html.index("三、政府直接發錢"))
        # 第 6、7 項是減稅項目
        self.assertIn("6. 綜合所得稅免稅額與扣除額調高", html)
        self.assertIn("7. 基本生活費調高到 22 萬元", html)
        # 遺產稅警示在
        self.assertIn("看日期是看「死亡日」與「贈與日」，不是申報日", html)
        self.assertIn("1,492 萬元", html)
        # 20 項齊全
        for n in range(1, 21):
            self.assertIn(f"<h3>{n}. ", html)

    def test_guide2_playlist_is_chinese_article_only(self):
        build_site.set_guide2_playlist()
        try:
            self.assertEqual(len(build_site.PLAYLIST), 1)
            track = build_site.PLAYLIST[0]
            self.assertEqual(track["region"], "民生指南")
            self.assertTrue(track["zhText"].startswith(build_site.GUIDE2_TITLE))
            self.assertIn("先講最有感的幾件事", track["zhText"])
            self.assertNotIn("查證註記", track["zhText"])
            self.assertEqual(track["href"], "guide-2.html")
        finally:
            build_site.set_playlist(self.data)


if __name__ == "__main__":
    unittest.main()
