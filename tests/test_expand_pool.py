"""擴池第一批（2026-12-26 站主批准）：交通部、內政部、金管會、
中央銀行、疾管署、日本防衛省收錄測試。

只驗證目錄/授權/白名單一致性與 HTML 列表解析器（fixture），
不連網、不呼叫 Gemini。
"""
import unittest

import update_news as un
from redesign_rules import TAIWAN_SOURCE_IDS as RR_TAIWAN_IDS
from validate_news import APPROVED_SOURCE_HOSTS

NEW_TAIWAN = {"motc", "moi", "fsc", "cbc", "cdc"}
NEW_ALL = NEW_TAIWAN | {"japan_mod"}


def _source(sid):
    return next(s for s in un.SOURCE_CATALOG if s["id"] == sid)


class CatalogTest(unittest.TestCase):
    def test_new_sources_present(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertTrue(NEW_ALL <= ids)

    def test_new_sources_all_green(self):
        for sid in NEW_ALL:
            meta = un.license_metadata(sid)
            self.assertEqual(meta["tier"], "green", sid)
            self.assertEqual(meta["action"], "publish", sid)
            self.assertTrue(meta["license_url"].startswith("https://"), sid)

    def test_taiwan_ids_synced(self):
        for sid in NEW_TAIWAN:
            self.assertIn(sid, un.TAIWAN_SOURCE_IDS)
            self.assertIn(sid, RR_TAIWAN_IDS)
            self.assertIn(sid, un.SOURCE_FALLBACK_GROUPS["taiwan"])
        self.assertNotIn("japan_mod", un.TAIWAN_SOURCE_IDS)
        self.assertIn("japan_mod", un.SOURCE_FALLBACK_GROUPS["asia"])

    def test_hosts_whitelisted(self):
        for sid, host in (("motc", "www.motc.gov.tw"), ("moi", "www.moi.gov.tw"),
                          ("fsc", "www.fsc.gov.tw"), ("cbc", "www.cbc.gov.tw"),
                          ("cdc", "www.cdc.gov.tw"), ("japan_mod", "www.mod.go.jp")):
            self.assertIn(host, un.ALLOWED_SOURCE_HOSTS, sid)
            bare = host.replace("www.", "", 1)
            self.assertTrue(
                any(bare == h or bare.endswith("." + h) for h in APPROVED_SOURCE_HOSTS),
                (sid, bare))
            self.assertTrue(un.source_host_matches(sid, f"https://{host}/x"), sid)

    def test_foreign_host_rejected_for_new_sources(self):
        self.assertFalse(un.source_host_matches("cbc", "https://www.moi.gov.tw/x"))
        self.assertFalse(un.source_host_matches("japan_mod", "https://example.com/x"))


class HtmlListParseTest(unittest.TestCase):
    def test_cbc(self):
        page = ('<li><span class="num">1</span><time>2026-12-24</time>'
                '<a href="/tw/cp-302-197419-ca895-1.html" title="中央銀行重要人事異動">'
                '中央銀行重要人事異動</a></li>')
        items = un.parse_html_list_articles(_source("cbc"), page, max_items=5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "中央銀行重要人事異動")
        self.assertEqual(items[0]["url"],
                         "https://www.cbc.gov.tw/tw/cp-302-197419-ca895-1.html")
        self.assertTrue(items[0]["publishedAt"].startswith("2026-12-24"))

    def test_cdc(self):
        page = ('<a href="/Bulletin/Detail/V91FvFq6UmyouzsO84WDWg?typeid=9" title="&#x75BE;&#x7BA1;&#x7F72;&#x65B0;&#x805E;" >'
                '<p class="icon-year">2026 - 12</p>'
                '<p class="icon-date">24</p></a>')
        items = un.parse_html_list_articles(_source("cdc"), page, max_items=5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "疾管署新聞")
        self.assertEqual(items[0]["url"],
                         "https://www.cdc.gov.tw/Bulletin/Detail/V91FvFq6UmyouzsO84WDWg?typeid=9")
        self.assertTrue(items[0]["publishedAt"].startswith("2026-12-24"))

    def test_japan_mod(self):
        page = ('<li><span>Dec 25</span> '
                '<a href="/js/pdf/2026/p20261225_01e.pdf">'
                'Press Release Chinese aircraft activity around Japan(Y-9)</a></li>')
        items = un.parse_html_list_articles(_source("japan_mod"), page, max_items=5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"],
                         "Chinese aircraft activity around Japan(Y-9)")
        self.assertEqual(items[0]["url"],
                         "https://www.mod.go.jp/js/pdf/2026/p20261225_01e.pdf")
        self.assertTrue(items[0]["publishedAt"].startswith("2026-12-25"))

    def test_unmatched_page_yields_nothing(self):
        for sid in ("cbc", "cdc", "japan_mod"):
            self.assertEqual(
                un.parse_html_list_articles(_source(sid), "<html>Just a moment...</html>"),
                [])


class CdataUrlTest(unittest.TestCase):
    def test_cdata_ampersand_unescaped(self):
        url = un._normalize_article_url(
            "https://www.motc.gov.tw/ch/app/news_list/view?module=news&amp;id=14&amp;serno=abc-def")
        self.assertIn("?module=news&id=14&serno=abc-def", url)
        self.assertNotIn("&amp;", url)


if __name__ == "__main__":
    unittest.main()
