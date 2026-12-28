"""第二批・批次 A 七源（2026-12-28）：MLIT／厚勞省／消費者廳／ECDC／
FDA／CPSC／FSA 的目錄登錄、授權 metadata 與抓取解析測試。

結構皆經 2026-12-28 實抓驗證：厚勞省 RSS 1.0（RDF）、MLIT 當月頁
（index meta-refresh 轉址）、消費者廳年頁 <time>＋entry 連結、
CPSC 召回 JSON API（帶日期窗口）、FSA 警示 JSON API（items）。
DOT／KMA 本批未實作：DOT 被 Akamai 403 擋（curl／urllib 皆然）、
KMA 列表頁純抓取只回框架頁且逐篇 KOGL 驗證路線未通，證據寫在
批次報告，不以假解析器充數。
"""
import io
import unittest
from unittest import mock

import update_news as un


def _source(source_id):
    return next(s for s in un.SOURCE_CATALOG if s["id"] == source_id)


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload
        self.headers = {}

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


MHLW_RDF = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel rdf:about="https://www.mhlw.go.jp/stf/news.rdf">
<title>厚生労働省新着情報</title>
</channel>
<item rdf:about="https://www.mhlw.go.jp/stf/houdou/0000a.html">
<title>最低賃金の引上げに関する報道発表</title>
<link>https://www.mhlw.go.jp/stf/houdou/0000a.html</link>
<description>報道発表資料の概要テキスト</description>
<dc:date>2026-12-27T10:00:00+09:00</dc:date>
</item>
<item rdf:about="https://www.mhlw.go.jp/stf/houdou/0000b.html">
<title>感染症の発生状況について</title>
<link>https://www.mhlw.go.jp/stf/houdou/0000b.html</link>
<description>発生状況の概要</description>
<dc:date>2026-12-26T15:30:00+09:00</dc:date>
</item>
</rdf:RDF>
"""

MLIT_MONTH_HTML = """
<div class="news_list">
<p>2026年12月25日 <a href="/report/press/joho02_hh_000008.html">不正アクセスによる個人情報漏えいの可能性について</a></p>
<p>2026年12月24日 <a href="/report/press/sogo03_hh_000393.html">令和６年度建設副産物実態調査結果について</a></p>
<p>2026年12月23日 <a href="https://example.com/outside.html">外部リンクは除外される</a></p>
</div>
"""

CAA_YEAR_HTML = """
<ul>
<li> <time datetime="2026-12-25">2026年12月25日</time>
<span><span class="category_safety">安全</span></span>
<p class="link_arrow01"><a href="/notice/entry/048680/" title="消費生活用製品の重大製品事故について">消費生活用製品の重大製品事故について</a></p> </li>
<li> <time datetime="2026-12-24">2026年12月24日</time>
<p class="link_arrow01"><a href="/notice/entry/048617/" title="ツインガーデン株式会社に対する課徴金納付命令について">ツインガーデン株式会社に対する課徴金納付命令について</a></p> </li>
</ul>
"""

CPSC_ROWS = [
    {
        "Title": "Example Co Recalls Widget Due to Fall Hazard",
        "URL": "https://www.cpsc.gov/Recalls/2027/Example-Co-Recalls-Widget",
        "Description": "The widget can break and fall.",
        "RecallDate": "2026-12-24T00:00:00",
        "RecallNumber": "27001",
    },
    {
        "Title": "Off-host row must be dropped",
        "URL": "https://example.com/fake-recall",
        "Description": "x",
        "RecallDate": "2026-12-25T00:00:00",
        "RecallNumber": "27002",
    },
    {
        "Title": "Older Recall Stays Second After Sort",
        "URL": "https://www.cpsc.gov/Recalls/2027/Older-Recall",
        "Description": "Older.",
        "RecallDate": "2026-12-20T00:00:00",
        "RecallNumber": "27003",
    },
]

FSA_PAYLOAD = {
    "items": [
        {
            "shortTitle": "Nestlé recalls Walnut Whip 6 Pack because of undeclared egg",
            "title": "Nestlé recalls Walnut Whip 6 Pack because of undeclared egg",
            "alertURL": "https://alerts.food.gov.uk/news-alerts/alert/fsa-aa-63-2026",
            "created": "2026-12-22",
            "problem": [{"riskStatement": "This product contains egg making it a possible health risk."}],
            "productDetails": [{"productName": "Walnut Whip"}],
        },
        {
            "shortTitle": "Off-host alert must be dropped",
            "alertURL": "https://example.com/news-alerts/alert/fsa-xx-00-2026",
            "created": "2026-12-23",
            "problem": [],
            "productDetails": [],
        },
    ]
}


class Batch2ACatalogTests(unittest.TestCase):
    IDS = ("mlit", "mhlw", "caa_jp", "ecdc", "fda", "cpsc", "fsa")

    def test_all_seven_registered_international(self):
        for source_id in self.IDS:
            source = _source(source_id)
            self.assertNotIn(source_id, un.TAIWAN_SOURCE_IDS)
            self.assertIn(source_id, un.SOURCE_LICENSE_METADATA)

    def test_all_seven_green(self):
        for source_id in self.IDS:
            meta = un.SOURCE_LICENSE_METADATA[source_id]
            self.assertEqual(meta["tier"], "green", source_id)
            self.assertTrue(meta["license_url"].startswith("https://"))

    def test_fetch_modes(self):
        self.assertEqual(_source("mlit").get("fetch"), "html_list")
        self.assertEqual(_source("mlit").get("list_style"), "mlit")
        self.assertEqual(_source("caa_jp").get("list_style"), "caa")
        self.assertEqual(_source("cpsc").get("fetch"), "cpsc_api")
        self.assertEqual(_source("fsa").get("fetch"), "fsa_api")


class Batch2AFetchTests(unittest.TestCase):
    def test_mhlw_rss1_feed_parses(self):
        source = _source("mhlw")
        with mock.patch.object(
            un.urllib.request, "urlopen",
            side_effect=lambda req, timeout=10: _FakeResponse(MHLW_RDF.encode("utf-8")),
        ):
            items = un.fetch_feed_articles(source)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "最低賃金の引上げに関する報道発表")
        self.assertTrue(items[0]["url"].startswith("https://www.mhlw.go.jp/"))
        self.assertTrue(items[0]["publishedAt"].startswith("2026-12-27"))

    def test_mlit_list_parses_and_filters_offhost(self):
        items = un.parse_html_list_articles(_source("mlit"), MLIT_MONTH_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-25")
        self.assertIn("mlit.go.jp", items[0]["url"])

    def test_caa_list_parses(self):
        items = un.parse_html_list_articles(_source("caa_jp"), CAA_YEAR_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-25")
        self.assertIn("/notice/entry/048680/", items[0]["url"])

    def test_cpsc_api_parses_sorts_and_filters(self):
        with mock.patch.object(un, "_request_json", return_value=CPSC_ROWS):
            items = un.fetch_cpsc_api_articles(_source("cpsc"))
        self.assertEqual(len(items), 2)
        self.assertTrue(items[0]["title"].startswith("Example Co Recalls"))
        self.assertTrue(items[1]["title"].startswith("Older Recall"))

    def test_fsa_api_parses_and_filters(self):
        with mock.patch.object(un, "_request_json", return_value=FSA_PAYLOAD):
            items = un.fetch_fsa_api_articles(_source("fsa"))
        self.assertEqual(len(items), 1)
        self.assertIn("Walnut Whip", items[0]["title"])
        self.assertIn("egg", items[0]["description"])
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-22")


if __name__ == "__main__":
    unittest.main()
