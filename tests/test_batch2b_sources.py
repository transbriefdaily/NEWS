"""第二批・批次 B 財經三源（2026-12-28）：美國財政部（列表頁）、
日本財務省（英文 RSS）、歐洲央行 ECB（RSS，黃燈 facts_only）。

查證報告所列財政部 RSS 已於實作時驗證為 404，改用官方新聞稿列表
頁（結構實測：<time datetime=...> 後接 sb 編號文章連結，屬性常無
引號）；法國政府 info.gouv.fr 對直接抓取回 403，未在本批實作。
"""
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


TREASURY_LIST_HTML = """
<div><span class=date-format><time datetime=2026-12-23T18:30:00Z class=datetime>December 23, 2026</time> </span>
<h3 class=featured-stories__headline><a href=/news/press-releases/sb0721/ hreflang=en>Treasury Issues GENIUS Act Final Rule</a></h3></div>
<div><span class=date-format><time datetime="2026-12-22T15:00:00Z" class="datetime">December 22, 2026</time> </span>
<h3 class="featured-stories__headline"><a href="/news/press-releases/sb0720/" hreflang="en">Treasury Announces Sanctions</a></h3></div>
<div><span class=date-format><time datetime=2026-12-23T18:30:00Z class=datetime>December 23, 2026</time> </span>
<h3 class=featured-stories__headline><a href=/news/press-releases/sb0721/ hreflang=en>Treasury Issues GENIUS Act Final Rule</a></h3></div>
"""

MOF_JP_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>MOF:News Release</title>
<item><title>Announcement of 30-year JGBs auction</title>
<link>https://www.mof.go.jp/english/policy/jgbs/auction/calendar/20261225e.htm</link>
<description>Auction announcement</description>
<dc:date>2026-12-25T09:00:00+09:00</dc:date></item>
</channel></rss>
"""

ECB_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>ECB</title>
<item><title>Monetary policy decisions</title>
<link>https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261218~example.en.html</link>
<description>ECB press release</description>
<pubDate>Thu, 18 Dec 2026 14:45:00 +0100</pubDate></item>
</channel></rss>
"""


class Batch2BCatalogTests(unittest.TestCase):
    def test_registered_and_tiers(self):
        self.assertEqual(un.license_tier("treasury"), "green")
        self.assertEqual(un.license_tier("mof_jp"), "green")
        self.assertEqual(un.license_tier("ecb"), "yellow")
        ecb_meta = un.SOURCE_LICENSE_METADATA["ecb"]
        self.assertEqual(ecb_meta["action"], "facts_only")
        self.assertEqual(_source("treasury").get("list_style"), "treasury")
        # 日本財務省不得與台灣財政部 mof 撞 id
        self.assertNotEqual(_source("mof_jp")["id"], _source("mof")["id"])


class Batch2BFetchTests(unittest.TestCase):
    def test_treasury_list_parses_and_dedupes(self):
        items = un.parse_html_list_articles(_source("treasury"), TREASURY_LIST_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-23")
        self.assertIn("home.treasury.gov", items[0]["url"])

    def test_mof_jp_feed_parses(self):
        with mock.patch.object(
            un.urllib.request, "urlopen",
            side_effect=lambda req, timeout=10: _FakeResponse(MOF_JP_RSS.encode("utf-8")),
        ):
            items = un.fetch_feed_articles(_source("mof_jp"))
        self.assertEqual(len(items), 1)
        self.assertIn("mof.go.jp", items[0]["url"])

    def test_ecb_feed_parses(self):
        with mock.patch.object(
            un.urllib.request, "urlopen",
            side_effect=lambda req, timeout=10: _FakeResponse(ECB_RSS.encode("utf-8")),
        ):
            items = un.fetch_feed_articles(_source("ecb"))
        self.assertEqual(len(items), 1)
        self.assertIn("ecb.europa.eu", items[0]["url"])


if __name__ == "__main__":
    unittest.main()
