"""2026-12-27 B 批對齊初手版測試：B1–B9（B6 庫存注入上限經使用者
決定不補，不在本批）。每項對照初手版落點：PR #21/#22/#28/#29/#30/#36
與 redesign_rules.pick_hook/pick_home_big、選稿 prompt 規格。"""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from transbrief_v2.ai_content import (
    ModelPolicy, build_prompt, generate_zone, template_fill,
)
from transbrief_v2.contracts import validate_edition
from transbrief_v2.distribution import (
    DistributionBlocked, DistributionLedger, edition_is_degraded,
    generate_facebook_post,
)
from transbrief_v2.edition_rules import (
    build_homepage, duplicate_verdict, flatten_history, normalize_zh_numbers,
    pick_home_big, pick_hook,
)
from transbrief_v2.shorts import ShortBlocked, assert_not_degraded, plan_day
from transbrief_v2.site import build_site, license_note_text

ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 12, 25, 0, 30, tzinfo=timezone.utc)
BUNDLE = json.loads((ROOT / "examples" / "preview-bundle.json").read_text(encoding="utf-8"))
CONFIG = {"siteUrl": "https://transbriefdaily.github.io/NEWS/",
          "ga4MeasurementId": "G-ABC1234567"}


def _story(story_id, zone, importance, title_zh="測試標題", kind=None):
    kind = kind or ("local" if zone == "taiwan" else "direct")
    return {"storyId": story_id, "zone": zone, "importance": importance,
            "category": {"zh": "科技與供應鏈", "en": "Technology"},
            "title": {"zh": title_zh, "en": "Test title"},
            "impact": {"kind": kind, "relevant": True,
                       "zh": "影響說明文字", "en": "Impact text"}}


# ---------------------------------------------------------------- B2
class ArabicNumeralNormalizationTests(unittest.TestCase):
    """B2：比照初手版 PR #29 normalize_zh_numbers 的文件字串案例。"""

    def test_formal_cases(self):
        cases = {
            "二○二七年新制": "2027年新制",
            "一一六年": "116年",
            "一點零版": "1.0版",
            "1。0版": "1.0版",
            "百分之四十七": "47%",
            "調高二個百分點": "調高2個百分點",
            "補助一萬元": "補助一萬元",  # 自然中文不動
            "第３版": "第3版",  # 全形數字轉半形
        }
        for raw, expected in cases.items():
            self.assertEqual(normalize_zh_numbers(raw), expected, raw)

    def test_assemble_story_normalizes(self):
        from transbrief_v2.ai_content import assemble_story
        ai = {"category": {"zh": "健康與社會", "en": "Health"}, "importance": 3,
              "title": {"zh": "二○二七年新制上路", "en": "New rules from 2027"},
              "summary": {"zh": "摘要說明新制內容與申請方式，民眾請留意期限。",
                          "en": "Summary of the new rules and how to apply."},
              "content": {"zh": "內文說明新制內容與申請方式，民眾請留意期限與文件。",
                          "en": "Content of the new rules and how to apply for it."},
              "impact": {"kind": "local", "relevant": True,
                         "zh": "影響台灣民眾，二○二七年起適用。",
                         "en": "Affects people in Taiwan from 2027 onward."}}
        cand = {"candidateId": "c-1", "sourceId": "tw-gov", "sourceIndex": 1,
                "zone": "taiwan", "originalUrl": "https://tw-gov.example.gov/news/1",
                "publishedAt": "2026-12-25T06:00:00+08:00"}
        src = {"sourceId": "tw-gov", "name": {"zh": "測試來源", "en": "Test"},
               "license": {"url": "https://tw-gov.example.gov/license",
                           "attribution": "資料來源：測試來源"}}
        story = assemble_story(ai, cand, src, edition_id="2026-12-25-0700",
                               story_id="s1", now=NOW)
        self.assertEqual(story["title"]["zh"], "2027年新制上路")
        self.assertIn("2027年起", story["impact"]["zh"])


# ---------------------------------------------------------------- B3
class LicenseDisplayDedupeTests(unittest.TestCase):
    """B3：比照初手版 PR #22 license_note_html 的顯示層去重。"""

    def test_same_text_shown_once(self):
        src = {"license": "依政府資料開放授權條款", "attribution": "依政府資料開放授權條款"}
        self.assertEqual(license_note_text(src), "依政府資料開放授權條款")

    def test_different_texts_joined(self):
        src = {"license": "CC BY 4.0", "attribution": "資料來源：測試來源"}
        self.assertEqual(license_note_text(src), "CC BY 4.0 · 資料來源：測試來源")

    def test_empty_fallback(self):
        self.assertEqual(license_note_text({}), "依原始來源條款")

    def test_gv_attribution_paragraph_appears_once_per_page(self):
        with tempfile.TemporaryDirectory() as td:
            build_site(copy.deepcopy(BUNDLE), CONFIG, td)
            today = (Path(td) / "today.html").read_text(encoding="utf-8")
        gv = next(s for s in BUNDLE["stories"] if s.get("sourceId") == "global_voices")
        # 文首署名改放來源名＋原文/CC BY 連結，整段授權文字只在授權面板出現一次
        self.assertEqual(today.count(gv["source"]["attribution"]), 1)
        self.assertIn("來源：全球之聲", today)


# ---------------------------------------------------------------- B4
class ZhContentSpecTests(unittest.TestCase):
    """B4：中文內文 180–300 字／兩段（初手版選稿 prompt 規格）。"""

    def _cand(self, summary):
        return {"candidateId": "c-1", "sourceId": "s1", "sourceIndex": 0,
                "zone": "taiwan", "originalTitle": "晶片新廠擴產計畫公布",
                "originalSummary": summary,
                "originalUrl": "https://example.gov.tw/news/1",
                "licenseLevel": "green",
                "publishedAt": "2026-12-25T00:00:00+00:00"}

    def test_prompt_carries_spec(self):
        prompt = build_prompt(self._cand("摘要"))
        self.assertIn("content.zh 寫兩段共180到300字", prompt)
        self.assertIn("摘要一句話不超過60字", prompt)
        self.assertIn("阿拉伯數字", prompt)

    def test_degraded_rich_source_meets_spec(self):
        sentence = "晶片新廠擴產計畫公布後將帶動供應鏈訂單成長與地方就業機會增加。"  # 30 字
        summary = sentence * 8  # 240 字，落在規格內
        ai = template_fill(self._cand(summary))
        content = ai["content"]["zh"]
        paragraphs = content.split("\n\n")
        self.assertEqual(len(paragraphs), 2)
        total = len(content.replace("\n\n", ""))
        self.assertGreaterEqual(total, 180)
        self.assertLessEqual(total, 300)
        self.assertTrue(paragraphs[0].startswith("晶片新廠"))

    def test_degraded_overlong_source_trimmed_by_sentence(self):
        sentence = "這是一個說明事件背景與後續影響的完整句子內容。"  # 22 字
        summary = sentence * 20  # 440 字，超過上限
        ai = template_fill(self._cand(summary))
        content = ai["content"]["zh"]
        self.assertLessEqual(len(content.replace("\n\n", "")), 300)
        # 整句擷取：第一段以完整句號結尾，沒有被切半句
        self.assertTrue(content.split("\n\n")[0].endswith("。"))

    def test_degraded_thin_source_stays_honest(self):
        ai = template_fill(self._cand("油價連續調降公告，民眾加油可省一筆。"))
        content = ai["content"]["zh"]
        # 來源不足 180 字：照實短（比照初手版降級處理），不灌水不編造
        self.assertLess(len(content.replace("\n\n", "")), 180)
        self.assertIn("油價連續調降公告，民眾加油可省一筆。", content)
        self.assertEqual(len(content.split("\n\n")), 2)  # 第二段是降級說明


# ---------------------------------------------------------------- B5/B8
class HomepageRuleTests(unittest.TestCase):
    """B5 鉤子產生規則、B8 大卡配比（初手版 pick_hook／pick_home_big）。"""

    def test_hook_taiwan_priority_and_question_form(self):
        tw = [_story("t1", "taiwan", 3, "一般消息標題"),
              _story("t2", "taiwan", 5, "晶片出口創新高。")]
        intl = [_story("i1", "international", 5, "國際大標題", kind="direct")]
        hook, lead = pick_hook(tw + intl)
        self.assertEqual(lead["storyId"], "t2")  # 台灣優先且最高重要性
        self.assertEqual(hook["zh"], "晶片出口創新高，「這對台灣有什麼影響？」")
        self.assertIn("What does it mean for Taiwan?", hook["en"])
        self.assertNotIn("—", hook["zh"])  # 問句用「」，不用破折號

    def test_hook_falls_back_to_international(self):
        intl = [_story("i1", "international", 4, "國際標題", kind="indirect")]
        hook, lead = pick_hook(intl)
        self.assertEqual(lead["storyId"], "i1")

    def test_featured_two_taiwan_one_international(self):
        tw = [_story("t1", "taiwan", 5), _story("t2", "taiwan", 4),
              _story("t3", "taiwan", 3)]
        intl = [_story("i1", "international", 5), _story("i2", "international", 4)]
        picked = pick_home_big(tw + intl)
        self.assertEqual([s["storyId"] for s in picked], ["t1", "t2", "i1"])

    def test_featured_fallback_one_taiwan_two_international(self):
        tw = [_story("t1", "taiwan", 5), _story("t2", "taiwan", 2)]
        intl = [_story("i1", "international", 5), _story("i2", "international", 4),
                _story("i3", "international", 3)]
        picked = pick_home_big(tw + intl)
        self.assertEqual([s["storyId"] for s in picked], ["t1", "i1", "i2"])

    def test_build_homepage_fields(self):
        tw = [_story("t1", "taiwan", 5, "主打標題"), _story("t2", "taiwan", 4)]
        intl = [_story("i1", "international", 5), _story("i2", "international", 3)]
        homepage = build_homepage(tw, intl)
        self.assertEqual(homepage["hookStoryId"], "t1")
        self.assertEqual(homepage["featuredStoryIds"], ["t1", "t2", "i1"])
        self.assertIn("「這對台灣有什麼影響？」", homepage["hook"]["zh"])


class FeaturedRatioValidationTests(unittest.TestCase):
    """B8 驗證端：validate_edition 驗首頁大卡配比。"""

    def _edition_and_stories(self, featured):
        stories = ([_story(f"s-taiwan-{i}", "taiwan", 4) for i in range(1, 8)]
                   + [_story(f"s-international-{i}", "international", 4) for i in range(1, 8)])
        for s in stories:
            s.update({"schemaVersion": "2.0", "editionId": "2026-12-25-0700",
                      "candidateId": f"c-{s['storyId']}", "sourceIndex": 1,
                      "sourceId": "tw-gov",
                      "category": {"zh": "科技與供應鏈", "en": "Technology"},
                      "title": {"zh": f"標題{s['storyId']}", "en": "Title"},
                      "summary": {"zh": "這是足夠長的中文摘要，說明事件重點。",
                                  "en": "This is a long enough English summary."},
                      "content": {"zh": "這是足夠長的中文內容，說明事件背景與影響。",
                                  "en": "This is long enough English content here."},
                      "impact": {"kind": "local" if s["zone"] == "taiwan" else "direct",
                                 "relevant": True,
                                 "zh": "影響台灣讀者與相關業者，需要注意。",
                                 "en": "Affects readers in Taiwan, take note."},
                      "source": {"name": {"zh": "測試來源", "en": "Test"},
                                 "url": f"https://tw-gov.example.gov/{s['storyId']}",
                                 "publishedAt": "2026-12-25T06:00:00+08:00",
                                 "licenseUrl": "https://tw-gov.example.gov/license",
                                 "attribution": "資料來源：測試來源"},
                      "verification": {"status": "verified",
                                       "checkedAt": "2026-12-25T06:30:00+08:00"}})
            if s["zone"] == "international":
                s["sourceId"] = "intl-gov"
        edition = {"schemaVersion": "2.0", "editionId": "2026-12-25-0700",
                   "slot": "0700", "timezone": "Asia/Taipei",
                   "targetAt": "2026-12-25T07:00:00+08:00",
                   "publishedAt": "2026-12-25T07:01:00+08:00",
                   "hook": {"zh": "台灣今日重點與國際情勢一次看懂。",
                            "en": "Today's Taiwan and world headlines."},
                   "taiwanStoryIds": [f"s-taiwan-{i}" for i in range(1, 8)],
                   "internationalStoryIds": [f"s-international-{i}" for i in range(1, 8)],
                   "homepage": {"hookStoryId": "s-taiwan-1", "featuredStoryIds": featured},
                   "validation": {"status": "passed"}}
        return edition, stories

    def test_valid_ratio_passes(self):
        edition, stories = self._edition_and_stories(
            ["s-taiwan-1", "s-taiwan-2", "s-international-1"])
        errors = validate_edition(edition, stories, now=NOW)
        self.assertFalse(any("大卡" in e for e in errors), errors)

    def test_wrong_ratio_rejected(self):
        edition, stories = self._edition_and_stories(
            ["s-taiwan-1", "s-taiwan-2", "s-taiwan-3"])
        errors = validate_edition(edition, stories, now=NOW)
        self.assertTrue(any("配比" in e for e in errors), errors)

    def test_wrong_count_rejected(self):
        edition, stories = self._edition_and_stories(["s-taiwan-1", "s-international-1"])
        errors = validate_edition(edition, stories, now=NOW)
        self.assertTrue(any("恰好 3 則" in e for e in errors), errors)


# ---------------------------------------------------------------- B6
class CrossEditionDedupeTests(unittest.TestCase):
    """B6：跨版去重回看近 6 版（初手版 PR #28 duplicate_verdict）。"""

    def _old(self, url, title_zh, summary_zh="舊摘要內容", candidate_id="old-1"):
        return {"candidateId": candidate_id,
                "title": {"zh": title_zh, "en": "Old title"},
                "summary": {"zh": summary_zh, "en": "Old summary"},
                "source": {"url": url}}

    def _cand(self, url, title, summary="新摘要內容", candidate_id="new-1"):
        return {"candidateId": candidate_id, "originalUrl": url,
                "originalTitle": title, "originalSummary": summary}

    def test_same_url_blocked(self):
        history = [self._old("https://example.gov/news/1", "舊標題")]
        verdict = duplicate_verdict(
            self._cand("https://example.gov/news/1/", "完全不同的新標題"), history)
        self.assertTrue(verdict["duplicate"])
        self.assertEqual(verdict["reason"], "same_url")

    def test_same_candidate_id_blocked(self):
        history = [self._old("https://example.gov/news/9", "舊標題", candidate_id="c-7")]
        verdict = duplicate_verdict(
            self._cand("https://example.gov/news/1", "新標題", candidate_id="c-7"), history)
        self.assertTrue(verdict["duplicate"])

    def test_similar_title_without_new_numbers_blocked(self):
        history = [self._old("https://example.gov/news/1",
                             "政府宣布新制補助方案上路", "政府宣布新制補助方案，民眾可申請")]
        verdict = duplicate_verdict(
            self._cand("https://example.gov/news/2",
                       "政府宣布新制補助方案上路", "政府宣布新制補助方案，民眾可申請"), history)
        self.assertTrue(verdict["duplicate"])
        self.assertFalse(verdict["is_update"])

    def test_similar_title_with_new_numbers_is_update(self):
        history = [self._old("https://example.gov/news/1",
                             "政府宣布補助方案上路", "政府宣布補助 100 元，民眾可申請")]
        verdict = duplicate_verdict(
            self._cand("https://example.gov/news/2",
                       "政府宣布補助方案上路", "政府宣布補助提高為 200 元，民眾可申請"), history)
        self.assertFalse(verdict["duplicate"])
        self.assertTrue(verdict["is_update"])

    def test_flatten_history_takes_six_editions(self):
        editions = [{"newsList": [self._old(f"https://example.gov/{i}", f"標題{i}")]}
                    for i in range(8)]
        flat = flatten_history(editions)
        self.assertEqual(len(flat), 6)  # 只回看近 6 版

    def test_generate_zone_blocks_history_duplicate(self):
        from transbrief_v2.ai_content import AIError

        class DeadProvider:
            def generate(self, *, model, prompt, timeout):
                raise AIError("503", status=503)

        def cand(i):
            return {"candidateId": f"c{i}", "sourceId": f"s{i}", "sourceIndex": i,
                    "zone": "taiwan", "originalTitle": f"晶片計畫第{i}案公布",
                    "originalSummary": f"晶片計畫第{i}案公布，帶動供應鏈訂單成長。",
                    "originalUrl": f"https://example.gov.tw/news/{i}",
                    "licenseLevel": "green",
                    "publishedAt": "2026-12-25T00:00:00+00:00"}

        def src(n):
            return {"schemaVersion": "2.0", "zone": "taiwan", "enabled": True,
                    "feedUrl": "https://example.gov.tw/rss", "sourceId": f"s{n}",
                    "name": {"zh": f"測試來源{n}", "en": f"Test {n}"},
                    "license": {"level": "green", "usage": "summary",
                                "verifiedAt": "2026-12-25T00:00:00+08:00",
                                "expiresAt": None,
                                "url": "https://example.gov.tw/license",
                                "attribution": f"測試來源{n}"},
                    "allowedHosts": ["example.gov.tw"]}

        sources = {f"s{i}": src(i) for i in range(1, 6)}
        history = [self._old("https://example.gov.tw/news/1", "晶片計畫第1案公布")]
        pol = ModelPolicy(models=["m1"], max_attempts_per_story=1,
                          backoff_seconds=(0,), sleep=lambda s: None)
        result = generate_zone([cand(i) for i in range(1, 6)], sources,
                               DeadProvider(), pol,
                               edition_id="2026-12-25-0700", zone="taiwan",
                               now=NOW, published_history=history)
        self.assertTrue(any("跨版去重" in " ".join(f["errors"])
                            for f in result.failures), result.failures)
        self.assertFalse(any(s["candidateId"] == "c1" for s in result.stories))


# ---------------------------------------------------------------- B7
class DegradedBanTests(unittest.TestCase):
    """B7：降級版明文不發社群、不做短片（初手版 PR #30）。"""

    def _degraded_bundle(self):
        bundle = copy.deepcopy(BUNDLE)
        bundle["stories"][0]["generationMode"] = "template_fallback"
        return bundle

    def test_distribution_blocked_for_degraded(self):
        bundle = self._degraded_bundle()
        self.assertTrue(edition_is_degraded(bundle))
        with self.assertRaises(DistributionBlocked) as ctx:
            generate_facebook_post(bundle)
        self.assertIn("降級版不自動發社群", str(ctx.exception))
        with self.assertRaises(DistributionBlocked):
            DistributionLedger().prepare(bundle, "instagram")

    def test_shorts_blocked_for_degraded(self):
        bundle = self._degraded_bundle()
        with self.assertRaises(ShortBlocked) as ctx:
            plan_day(bundle)
        self.assertIn("降級版不做短片", str(ctx.exception))
        with self.assertRaises(ShortBlocked):
            assert_not_degraded(bundle)

    def test_normal_bundle_not_blocked(self):
        self.assertFalse(edition_is_degraded(copy.deepcopy(BUNDLE)))
        assert_not_degraded(copy.deepcopy(BUNDLE))  # 不擋


# ---------------------------------------------------------------- B9
class SeoJsonLdTests(unittest.TestCase):
    """B9：NewsArticle 補 image/author/publisher logo、Organization 補
    logo（初手版 PR #36）。"""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        build_site(copy.deepcopy(BUNDLE), CONFIG, td.name)
        self.out = Path(td.name)

    def test_newsarticle_fields(self):
        story = sorted(self.out.glob("news-*.html"))[0].read_text(encoding="utf-8")
        self.assertIn('"@type": "NewsArticle"', story)
        self.assertIn('"image": ["https://transbriefdaily.github.io/NEWS/share.svg"]', story)
        self.assertIn('"author": {"@type": "Organization", "name": "譯界簡報 TransBrief"',
                      story)
        self.assertIn('"logo": {"@type": "ImageObject", '
                      '"url": "https://transbriefdaily.github.io/NEWS/icon.svg"}', story)

    def test_organization_logo(self):
        home = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn('"@type": "NewsMediaOrganization"', home)
        self.assertIn('"logo": {"@type": "ImageObject", '
                      '"url": "https://transbriefdaily.github.io/NEWS/icon.svg"}', home)


if __name__ == "__main__":
    unittest.main()
