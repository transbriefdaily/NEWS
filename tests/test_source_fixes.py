"""Offline tests for the 2026-12-25 source-level fixes (no network)."""
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_site  # noqa: E402
import redesign_rules as rr  # noqa: E402
import update_news as un  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FakeResponse:
    def __init__(self, url, body=b"<html>article</html>"):
        self._url, self._body = url, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body[:n] if n and n > 0 else self._body


class LinkLivenessTests(unittest.TestCase):
    def setUp(self):
        un._LINK_LIVE_CACHE.clear()
        os.environ.pop('TRANSBRIEF_SKIP_LINK_CHECK', None)

    def test_404_and_soft_404_are_dead(self):
        url = "https://www.state.gov/releases/2026/12/gone/"
        err = urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        with mock.patch.object(un.urllib.request, "urlopen", side_effect=err):
            self.assertFalse(un.article_url_is_live(url))
        dol = "https://www.dol.gov/newsroom/releases/osec/osec20261223"
        with mock.patch.object(
            un.urllib.request, "urlopen",
            return_value=FakeResponse(dol, b"No News Releases found."),
        ):
            self.assertFalse(un.article_url_is_live(dol))

    def test_live_and_inconclusive_kept(self):
        url = "https://www.gov.uk/government/news/real"
        with mock.patch.object(
            un.urllib.request, "urlopen", return_value=FakeResponse(url)
        ):
            self.assertTrue(un.article_url_is_live(url))
        blocked = "https://www.state.gov/releases/2026/12/blocked/"
        err = urllib.error.HTTPError(blocked, 403, "Forbidden", {}, None)
        with mock.patch.object(un.urllib.request, "urlopen", side_effect=err):
            self.assertTrue(un.article_url_is_live(blocked))  # bot wall != dead

    def test_double_slash_normalized(self):
        self.assertEqual(
            un._normalize_article_url(
                "https://www.ey.gov.tw/Page/9277F759E41CCD91//a725de59"),
            "https://www.ey.gov.tw/Page/9277F759E41CCD91/a725de59",
        )


class LicenseDedupeTests(unittest.TestCase):
    def test_display_shows_paragraph_once(self):
        text = "資料來源：行政院（2026）〈標題〉，依政府資料開放授權條款－第1版利用；本頁為 TransBrief 摘要改寫"
        html = build_site.license_note_html({
            "id": "tw_ey", "license": text, "attribution": text,
            "licenseUrl": "https://data.gov.tw/license",
            "url": "https://www.ey.gov.tw/Page/x/y", "name": "行政院",
        })
        self.assertEqual(html.count("資料來源：行政院"), 1)
        self.assertNotIn("授權：資料來源", html)
        self.assertIn("授權條款</a>", html)

    def test_generated_attribution_not_empty(self):
        # Regression (run #59, 2026-12-25): generated stories set
        # attribution="" and validate_news rejected the edition under
        # REQUIRE_OPEN_LICENSE=1, blocking publication.
        src = (ROOT / "update_news.py").read_text(encoding="utf-8")
        self.assertNotIn('"attribution": ""', src)
        self.assertIn('"attribution": license_text', src)


class HookAndBrandTests(unittest.TestCase):
    def _data(self):
        stories = []
        for i in range(14):
            stories.append({
                "title": {"zh": f"入選標題{i}", "en": f"Title {i}"},
                "importance": 5 if i == 3 else 3,
                "sourceId": "tw_ey" if i < 7 else "state_dept",
                "region": "TW" if i < 7 else "US",
            })
        return {"newsList": stories, "hook": "經濟部公布工業生產統計展現強勁動能"}

    def test_hook_built_from_selected_stories_only(self):
        html = build_site.hook_html(self._data())
        self.assertIn("入選標題3", html)
        self.assertNotIn("工業生產", html)

    def test_brand_not_repeated_in_body_or_header_small(self):
        self.assertEqual(build_site.brand_block(), "")
        src = (ROOT / "build_site.py").read_text(encoding="utf-8")
        self.assertNotIn("譯界簡報 TRANSBRIEF · GLOBAL", src)
        self.assertIn("GLOBAL NEWS IN CHINESE", src)


class CategoryTests(unittest.TestCase):
    def slot(self, title, category="culture"):
        return un._story_slot(
            {"title": title, "description": "", "category": category},
            {"title": title, "summary": "", "enTitle": "", "enSummary": "",
             "category": category},
        )

    def test_reported_misclassifications_fixed(self):
        self.assertEqual(self.slot("聯合國糧農組織提名植物保護公約秘書"), "health")
        self.assertEqual(self.slot("美國加強與瓜地馬拉合作打擊毒品走私", "finance"), "security")
        self.assertEqual(self.slot("勞動部提供就業獎勵鼓勵求職者投入缺工產業", "finance"), "health")
        self.assertEqual(self.slot("明年起全面禁止廚餘養豬加強防疫", "climate"), "health")


class ImpactPathTests(unittest.TestCase):
    def test_template_impact_rejected_and_hidden(self):
        vague = {"kind": "indirect", "relevant": True,
                 "zh": "將影響全球糧食供應鏈政策與台灣參與空間。",
                 "en": "May affect global food policy."}
        self.assertFalse(un._impact_is_valid(vague, "international"))
        story = {"sourceId": "state_dept", "region": "US", "impact": vague}
        self.assertFalse(rr.impact_visible(story))

    def test_concrete_path_kept(self):
        good = {"kind": "indirect", "relevant": True,
                "zh": "透過飼料進口價格傳導到台灣畜牧成本。",
                "en": "Transmitted to Taiwan livestock costs via feed import prices."}
        self.assertTrue(un._impact_is_valid(good, "international"))
        story = {"sourceId": "state_dept", "region": "US", "impact": good}
        self.assertTrue(rr.impact_visible(story))

    def test_editorial_analysis_labelled(self):
        html = build_site.speech_paragraphs("新聞事實第一段。\n\n對於台灣而言，這可能影響供應鏈。")
        self.assertIn("編輯分析", html)
        self.assertIn("editorial-analysis", html)


class PlayerAndGaTests(unittest.TestCase):
    def test_progress_real_and_ga_pause_not_counted(self):
        js = (ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("spokenChars", js)
        self.assertIn("progressEl?.addEventListener('input'", js)
        self.assertIn("splitChunks", js)
        # audio_play only from playQueue/resume/seek, not the click handler
        self.assertNotIn("closest('[data-play-all]", js)
        self.assertIn("substack.com') ? 'substack'", js)
        self.assertIn("portaly.cc') ? 'portaly'", js)
        self.assertEqual(js, (ROOT / "app.min.js").read_text(encoding="utf-8"))

    def test_card_play_single_story(self):
        src = (ROOT / "build_site.py").read_text(encoding="utf-8")
        self.assertIn('data-play-track="{idx-1}" data-play-end="{idx}" data-play-lang="zh"', src)


class NewsletterTests(unittest.TestCase):
    def test_privacy_unsubscribe_note(self):
        src = (ROOT / "build_site.py").read_text(encoding="utf-8")
        self.assertIn("newsletter-privacy", src)
        self.assertIn("退訂連結", src)
        self.assertIn("確認信", src)


if __name__ == "__main__":
    unittest.main()
