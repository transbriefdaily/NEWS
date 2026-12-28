"""第二批・批次 C 七源（2026-12-28）：EEA／DfE／DCMS（體育關鍵字
過濾）／NSF／日本體育廳（令和日期）／日本文化廳／德國聯邦政府
BPA（黃燈）。MEXT（列表無逐筆日期＋會議噪音）與 ILO（JS 渲染、
無 feed/API）延後，不在本批。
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


NSF_HTML = """
<div class="featured-news-teaser">
<div class="field field-body-summary">Summary text here.</div>
<div class="featured-news-teaser__date"> December 11, 2026 </div>
<a href="/news/nsf-doe-mark-inauguration-vera-c-rubin-observatory-chile">
          NSF and DOE mark inauguration of Vera C. Rubin Observatory in Chile</a>
</div>
<div class="featured-news-teaser">
<div class="featured-news-teaser__date"> December 10, 2026 </div>
<a href="/news/podcast-some-episode">Podcast: Some episode title here</a>
</div>
"""

SPORTS_HTML = """
<div class="dateList icon">
<dl> <dt>令和8年12月17日</dt> <dd><a href="/sports/b_menu/houdou/jsa_00252.html">河合スポーツ庁長官が静岡県を訪問します</a></dd> </dl>
<dl> <dt>令和8年12月15日</dt> <dd><a href="/sports/b_menu/houdou/jsa_00251.html">スポーツ審議会の開催について</a></dd> </dl>
</div>
"""

BUNKA_HTML = """
<ul class="news_list_tag mb40">
<li> <p class="news_list_date">2026年12月28日</p> <p class="news_list_ttl"><a href="/koho_hodo_oshirase/hodohappyo/94479801.html">第3期文化施設部会を開催いたします</a></p> </li>
<li> <p class="news_list_date">2026年12月25日</p> <p class="news_list_ttl"><a href="/koho_hodo_oshirase/hodohappyo/94484601.html">日本遺産オフィシャルパートナーについて</a></p> </li>
</ul>
"""

DCMS_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>New funding for museums announced</title>
<link href="https://www.gov.uk/government/news/museums-funding"/>
<summary>Culture funding package.</summary><updated>2026-12-20T09:00:00Z</updated></entry>
<entry><title>England football stadium safety guidance updated</title>
<link href="https://www.gov.uk/government/news/stadium-safety"/>
<summary>Updated guidance for football stadiums.</summary><updated>2026-12-21T09:00:00Z</updated></entry>
<entry><title>Olympic legacy programme expands</title>
<link href="https://www.gov.uk/government/news/olympic-legacy"/>
<summary>Olympic and Paralympic legacy.</summary><updated>2026-12-19T09:00:00Z</updated></entry>
</feed>
"""

EEA_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>EEA press releases</title>
<item><title>Air quality in Europe 2026</title>
<link>https://www.eea.europa.eu/en/newsroom/air-quality-2026</link>
<description>Report</description>
<pubDate>Mon, 22 Dec 2026 09:00:00 +0100</pubDate></item>
</channel></rss>
"""

BPA_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Pressemitteilungen</title>
<item><title>Kabinett beschließt Haushalt</title>
<link>https://www.bundesregierung.de/breg-de/aktuelles/pressemitteilungen/kabinett-beschluss-2456789</link>
<description>Berlin</description>
<pubDate>Mon, 22 Dec 2026 10:00:00 +0100</pubDate></item>
</channel></rss>
"""


class Batch2CCatalogTests(unittest.TestCase):
    def test_tiers(self):
        for sid in ("eea", "dfe", "dcms", "nsf", "jp_sports", "bunka"):
            self.assertEqual(un.license_tier(sid), "green", sid)
        self.assertEqual(un.license_tier("bpa"), "yellow")
        self.assertEqual(un.SOURCE_LICENSE_METADATA["bpa"]["action"], "facts_only")
        self.assertTrue(_source("dcms").get("title_keywords"))


class Batch2CFetchTests(unittest.TestCase):
    def _feed(self, source_id, payload):
        with mock.patch.object(
            un.urllib.request, "urlopen",
            side_effect=lambda req, timeout=10: _FakeResponse(payload.encode("utf-8")),
        ):
            return un.fetch_feed_articles(_source(source_id))

    def test_dcms_keyword_filter(self):
        items = self._feed("dcms", DCMS_ATOM)
        titles = [i["title"] for i in items]
        self.assertEqual(len(items), 2)
        self.assertTrue(any("football" in t for t in titles))
        self.assertFalse(any("museums" in t for t in titles))

    def test_eea_feed_parses(self):
        items = self._feed("eea", EEA_RSS)
        self.assertEqual(len(items), 1)
        self.assertIn("eea.europa.eu", items[0]["url"])

    def test_bpa_feed_parses(self):
        items = self._feed("bpa", BPA_RSS)
        self.assertEqual(len(items), 1)
        self.assertIn("bundesregierung.de", items[0]["url"])

    def test_nsf_list_parses_and_skips_podcast(self):
        items = un.parse_html_list_articles(_source("nsf"), NSF_HTML)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-11")

    def test_jp_sports_reiwa_dates(self):
        items = un.parse_html_list_articles(_source("jp_sports"), SPORTS_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-17")

    def test_bunka_list_parses(self):
        items = un.parse_html_list_articles(_source("bunka"), BUNKA_HTML)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["publishedAt"][:10], "2026-12-28")


if __name__ == "__main__":
    unittest.main()
