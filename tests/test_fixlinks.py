"""Offline tests: fake-link source fixes 2026-12-25 (no network)."""
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import update_news as un  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FakeResponse:
    def __init__(self, url, body):
        self._url, self._body = url, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body[:n] if n and n > 0 else self._body


class FakeLinkTests(unittest.TestCase):
    def setUp(self):
        un._LINK_LIVE_CACHE.clear()
        os.environ.pop("TRANSBRIEF_SKIP_LINK_CHECK", None)

    def test_placeholder_ids_rejected(self):
        for url in (
            "https://www.moea.gov.tw/MNS/populace/news/News.aspx?news_id=123456",
            "https://www.mol.gov.tw/1607/98765/",
            "https://www.edu.tw/News_Content.aspx?s=1234567",
            "https://www.edu.tw/News_Content.aspx?s=ABC123DEF4567890",
        ):
            self.assertEqual(un._normalize_article_url(url), "", url)
        self.assertTrue(un._normalize_article_url(
            "https://www.moea.gov.tw/MNS/populace/news/News.aspx?news_id=124957"))

    def test_source_host_mismatch_rejected(self):
        self.assertFalse(un.source_host_matches(
            "tw_ey", "https://www.moa.gov.tw/theme_data.php?id=1"))
        self.assertTrue(un.source_host_matches(
            "moe", "https://www.edu.tw/News_Content.aspx?s=D14EBB5584924E25"))
        self.assertTrue(un.source_host_matches(
            "tw_ey", "https://www.ey.gov.tw/Page/x/y"))

    def test_chinese_soft_404_and_500_dead(self):
        url = "https://www.moea.gov.tw/x"
        body = "<html>您所輸入的網址並不存在！</html>".encode()
        with mock.patch.object(un.urllib.request, "urlopen",
                               return_value=FakeResponse(url, body)):
            self.assertFalse(un.article_url_is_live(url))
        err = urllib.error.HTTPError(url, 500, "ISE", {}, None)
        with mock.patch.object(un.urllib.request, "urlopen", side_effect=err):
            self.assertFalse(un.article_url_is_live(url))

    def test_title_mismatch_dead_match_live(self):
        url = "https://www.moa.gov.tw/x"
        wrong = "<html><title>楊柳颱風農業災害救助</title></html>".encode()
        with mock.patch.object(un.urllib.request, "urlopen",
                               return_value=FakeResponse(url, wrong)):
            self.assertFalse(un.article_url_is_live(
                url, expected_title="明年起全面禁止廚餘養豬"))
        un._LINK_LIVE_CACHE.clear()
        right = "<html><title>明年起全面禁止廚餘養豬 行政院</title></html>".encode()
        with mock.patch.object(un.urllib.request, "urlopen",
                               return_value=FakeResponse(url, right)):
            self.assertTrue(un.article_url_is_live(
                url, expected_title="明年起全面禁止廚餘養豬"))

    def test_brazil_author_corrected(self):
        url = ("https://globalvoices.org/2026/12/23/brazil-bids-farewell-to-"
               "the-leader-who-showed-indigenous-peoples-struggle-to-the-world/")
        self.assertEqual(un.corrected_author(url, "Liam Anderson"),
                         "Ana Magalhães")

    def test_no_raw_url_fallback(self):
        src = (ROOT / "update_news.py").read_text(encoding="utf-8")
        self.assertNotIn("_normalize_article_url(raw_url) or raw_url", src)


class ImpactAndPlayerTests(unittest.TestCase):
    def _stories(self, none_n):
        stories = []
        for i in range(14):
            tw = i < 7
            kind = "local" if tw else ("none" if i - 7 < none_n else "indirect")
            stories.append({
                "sourceId": "tw_ey" if tw else "govuk",
                "region": "TW" if tw else "GB", "zone": "taiwan" if tw else "international",
                "url": "https://www.ey.gov.tw/Page/x/y" if tw else "https://www.gov.uk/government/news/x",
                "category": {"zh": f"類{i % 6}"}, "continent": "Asia" if tw else "Europe",
                "country": "", "title": {"zh": "t", "en": "t"},
                "summary": {"zh": "s"}, "content": {"zh": "c"},
                "impact": {"kind": kind, "relevant": kind != "none",
                           "zh": "透過進口價格傳導到台灣成本，影響誰何時做什麼。",
                           "en": "Transmitted to Taiwan via import prices."},
            })
        return stories

    def test_intl_none_over_three_rejected(self):
        with self.assertRaises(RuntimeError):
            un.validate_editorial_set(self._stories(4))

    def test_player_count_and_jump_aligned(self):
        js = (ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("queueOffset+pos+1", js)
        self.assertIn("jumpSel.dataset.queueKey", js)
        self.assertEqual(js, (ROOT / "app.min.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
