"""擴池第一批（2026-12-26 站主批准）：交通部、內政部、金管會、
中央銀行、疾管署、日本防衛省收錄測試。
擴池第二批（2026-12-26 站主批准「8 個全收」）：財政部收錄測試。
目錄對齊批（2026-12-27 站主確認）：移除 Wikinews 6 個 id、
收錄 EU 執委會 Press Corner，初手版目錄與驗證版一致（22 個）。
氣象署批（2026-12-27 站主交辦）：cwa 先行收錄於初手版（23 個、
台灣 14），細部 API 測試見 tests/test_cwa_api.py。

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

    # 2026-12-28 擴池第三批：外交部領事事務局（台灣區）＋日本氣象廳
    # （國際區），查證報告 2026-12-28-國際來源擴充查證-外交部領事局
    # 與日本氣象廳.md，兩者皆綠燈。
    def test_boca_taiwan_ids_synced(self):
        self.assertIn("boca", un.TAIWAN_SOURCE_IDS)
        self.assertIn("boca", RR_TAIWAN_IDS)
        self.assertIn("boca", un.SOURCE_FALLBACK_GROUPS["taiwan"])
        src = _source("boca")
        self.assertEqual(src["url"], "https://www.boca.gov.tw/rss-56-1.xml")
        self.assertEqual(src["region"], "TW")

    def test_boca_hosts_whitelisted(self):
        self.assertIn("www.boca.gov.tw", un.ALLOWED_SOURCE_HOSTS)
        self.assertIn("boca.gov.tw", un.ALLOWED_SOURCE_HOSTS)
        self.assertTrue(
            un.source_host_matches("boca", "https://www.boca.gov.tw/cp-56-1.html"))

    def test_jma_is_international(self):
        self.assertNotIn("jma", un.TAIWAN_SOURCE_IDS)
        self.assertNotIn("jma", RR_TAIWAN_IDS)
        self.assertIn("jma", un.SOURCE_FALLBACK_GROUPS["asia"])
        src = _source("jma")
        self.assertEqual(src["fetch"], "jma_feed")
        self.assertEqual(src["region"], "JP")
        meta = un.license_metadata("jma")
        self.assertEqual(meta["tier"], "green")
        self.assertEqual(meta["action"], "publish")
        self.assertIn("Public Data License", meta["license_name"])

    def test_jma_hosts_whitelisted(self):
        self.assertIn("www.data.jma.go.jp", un.ALLOWED_SOURCE_HOSTS)
        self.assertIn("data.jma.go.jp", un.ALLOWED_SOURCE_HOSTS)
        self.assertTrue(un.source_host_matches(
            "jma", "https://www.data.jma.go.jp/developer/xml/data/x.xml"))
        self.assertFalse(un.source_host_matches(
            "jma", "https://example.com/developer/xml/data/x.xml"))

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


WIKINEWS_IDS = {"wikinews_zh", "wikinews_en", "wikinews_oceania",
                "wikinews_europe", "wikinews_africa",
                "wikinews_south_america"}
EU_LICENSE_URL = ("https://commission.europa.eu/resources/europa-web-guide/"
                  "design-content-and-development/privacy-security-and-"
                  "legal-notices/legal-notice-and-copyright_en")


class AlignCatalog20261227Test(unittest.TestCase):
    """目錄對齊批：移除 Wikinews、收錄 EU 執委會（對齊驗證版 22 個）。"""

    def test_catalog_total_and_zones_match_v2(self):
        # 2026-12-27 遷移：氣象署（cwa）先行收錄於初手版（驗證版同步
        # 不在該批），總數 22 -> 23、台灣 13 -> 14、國際維持 9。
        # 2026-12-28 擴池第三批：boca＋jma 先行收錄於新手版（驗證版
        # 同步不在該批，比照 cwa 先例），總數 23 -> 25、台灣 14 -> 15、
        # 國際 9 -> 10。
        # 同日第二批・批次 A：國際 +7 先行收錄於新手版（驗證版同步
        # 另案），總數 25 -> 32、國際 10 -> 17、台灣維持 15。
        # 同日第二批・批次 B（重打包版）：國際 +3 先行收錄於新手版，
        # 總數 32 -> 35、國際 17 -> 20、台灣維持 15。
        # 同日第二批・批次 C（重打包版）：國際 +7 先行收錄於新手版，
        # 總數 35 -> 42、國際 20 -> 27、台灣維持 15。
        ids = [s["id"] for s in un.SOURCE_CATALOG]
        self.assertEqual(len(ids), 42)
        taiwan = [i for i in ids if i in un.TAIWAN_SOURCE_IDS]
        self.assertEqual(len(taiwan), 15)
        self.assertEqual(len(ids) - len(taiwan), 27)
        self.assertIn("cwa", ids)
        self.assertIn("boca", ids)
        self.assertIn("jma", ids)

    def test_wikinews_fully_removed(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertTrue(ids.isdisjoint(WIKINEWS_IDS))
        self.assertNotIn("en.wikinews.org", un.ALLOWED_SOURCE_HOSTS)
        self.assertNotIn("zh.wikinews.org", un.ALLOWED_SOURCE_HOSTS)
        for host in ("en.wikinews.org", "zh.wikinews.org"):
            self.assertFalse(
                any(host == h or host.endswith("." + h)
                    for h in APPROVED_SOURCE_HOSTS), host)
        for sid in WIKINEWS_IDS:
            self.assertNotIn(sid, un.SOURCE_EN_NAMES)
            self.assertNotIn(sid, un.SOURCE_ZH_NAMES)
            self.assertNotIn(sid, un.SOURCE_LICENSE_METADATA)
            self.assertNotIn(sid, un.SOURCE_ARTICLE_HOSTS)
            for group in un.SOURCE_FALLBACK_GROUPS.values():
                self.assertNotIn(sid, group)

    def test_eu_present_and_green(self):
        src = _source("eu_commission")
        self.assertEqual(src["url"],
                         "https://ec.europa.eu/commission/presscorner/api/rss?language=en")
        self.assertEqual(src["region"], "EU")
        meta = un.license_metadata("eu_commission")
        self.assertEqual(meta["tier"], "green")
        self.assertEqual(meta["action"], "publish")
        self.assertIn("CC BY 4.0", meta["license_name"])
        self.assertEqual(meta["license_url"], EU_LICENSE_URL)

    def test_eu_is_international(self):
        self.assertNotIn("eu_commission", un.TAIWAN_SOURCE_IDS)
        self.assertNotIn("eu_commission", RR_TAIWAN_IDS)
        self.assertIn("eu_commission", un.SOURCE_FALLBACK_GROUPS["europe"])
        self.assertEqual(un.zone_of_story(
            {"sourceId": "eu_commission", "region": "EU"}), "international")

    def test_eu_hosts_whitelisted(self):
        self.assertIn("ec.europa.eu", un.ALLOWED_SOURCE_HOSTS)
        self.assertIn("commission.europa.eu", un.ALLOWED_SOURCE_HOSTS)
        for host in ("ec.europa.eu", "commission.europa.eu"):
            self.assertTrue(
                any(host == h or host.endswith("." + h)
                    for h in APPROVED_SOURCE_HOSTS), host)
        self.assertTrue(un.source_host_matches(
            "eu_commission",
            "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_1"))
        self.assertFalse(un.source_host_matches(
            "eu_commission", "https://example.com/x"))


class CdataUrlTest(unittest.TestCase):
    def test_cdata_ampersand_unescaped(self):
        url = un._normalize_article_url(
            "https://www.motc.gov.tw/ch/app/news_list/view?module=news&amp;id=14&amp;serno=abc-def")
        self.assertIn("?module=news&id=14&serno=abc-def", url)
        self.assertNotIn("&amp;", url)


if __name__ == "__main__":
    unittest.main()
