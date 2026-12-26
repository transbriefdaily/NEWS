"""擴池第一批（2026-12-26 站主批准）：交通部、內政部、金管會、
中央銀行、疾管署、日本防衛省收錄測試。
擴池第二批（2026-12-26 站主批准「8 個全收」）：財政部收錄測試。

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

    def test_mof(self):
        page = ('<table class="table-list"><tbody>'
                '<tr><td data-title="序號："><span>1</span></td>'
                '<td data-title="標題："><span> '
                '<a href="/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=d90b70ca45f04c59a8b55d2603fe51dd"'
                "   title='核釋未辦所有權第一次登記之房屋契稅申報簡政便民規定'>"
                '核釋未辦所有權第一次登記之房屋契稅申報簡政便民規定</a></span></td>'
                '<td data-title="發布日期："><span>2026-12-24</span></td></tr>'
                '<tr><td data-title="序號："><span>2</span></td>'
                '<td data-title="標題："><span> '
                '<a href="/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=bc4ececf69cb4bb39121a43d32cc828c"'
                "   title='國家金融安定基金澄清早期執行任務並無虧損'>"
                '國家金融安定基金澄清早期執行任務並無虧損</a></span></td>'
                '<td data-title="發布日期："><span>2026-12-23</span></td></tr>'
                '</tbody></table>')
        items = un.parse_html_list_articles(_source("mof"), page, max_items=5)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"],
                         "核釋未辦所有權第一次登記之房屋契稅申報簡政便民規定")
        self.assertEqual(items[0]["url"],
                         "https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974"
                         "?cntId=d90b70ca45f04c59a8b55d2603fe51dd")
        self.assertTrue(items[0]["publishedAt"].startswith("2026-12-24"))
        self.assertTrue(items[1]["publishedAt"].startswith("2026-12-23"))

    def test_unmatched_page_yields_nothing(self):
        for sid in ("cbc", "cdc", "japan_mod", "mof"):
            self.assertEqual(
                un.parse_html_list_articles(_source(sid), "<html>Just a moment...</html>"),
                [])


class Batch2CatalogTest(unittest.TestCase):
    """擴池第二批：財政部（mof）。"""

    def test_mof_present_and_green(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertIn("mof", ids)
        meta = un.license_metadata("mof")
        self.assertEqual(meta["tier"], "green")
        self.assertEqual(meta["action"], "publish")
        self.assertTrue(meta["license_url"].startswith("https://"))

    def test_mof_taiwan_ids_synced(self):
        self.assertIn("mof", un.TAIWAN_SOURCE_IDS)
        self.assertIn("mof", RR_TAIWAN_IDS)
        self.assertIn("mof", un.SOURCE_FALLBACK_GROUPS["taiwan"])

    def test_mof_hosts_whitelisted(self):
        self.assertIn("www.mof.gov.tw", un.ALLOWED_SOURCE_HOSTS)
        self.assertIn("mof.gov.tw", un.ALLOWED_SOURCE_HOSTS)
        self.assertTrue(
            any("mof.gov.tw" == h or "mof.gov.tw".endswith("." + h)
                for h in APPROVED_SOURCE_HOSTS))
        self.assertTrue(un.source_host_matches(
            "mof", "https://www.mof.gov.tw/singlehtml/x?cntId=abc"))

    def test_mof_foreign_host_rejected(self):
        self.assertFalse(un.source_host_matches("mof", "https://www.ey.gov.tw/x"))
        self.assertFalse(un.source_host_matches("mof", "https://service.mof.gov.tw/x"))


class CdataUrlTest(unittest.TestCase):
    def test_cdata_ampersand_unescaped(self):
        url = un._normalize_article_url(
            "https://www.motc.gov.tw/ch/app/news_list/view?module=news&amp;id=14&amp;serno=abc-def")
        self.assertIn("?module=news&id=14&serno=abc-def", url)
        self.assertNotIn("&amp;", url)


if __name__ == "__main__":
    unittest.main()
