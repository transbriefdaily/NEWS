"""單一來源／單一分類不得占滿一區（2026-12-26 站主規則，v2 同步）。

每區每來源 ≤2、每區每分類 ≤2。v2 的 passed 判定（real_trial.run_gemini
與 parallel_trial.simulate_one_edition）都必須把超標判為不通過；
zone_cap_errors 是共用判定函式，與正式系統同一條規則。
"""
import unittest
from datetime import datetime, timezone

from transbrief_v2.ai_content import (
    AIError, ModelPolicy, generate_zone, zone_cap_errors,
)
from transbrief_v2.parallel_trial import simulate_one_edition

CATS = ["安全與外交", "能源與物價", "金融與貿易", "科技與供應鏈",
        "氣候與災害", "健康與社會", "文化與生活"]


def story(sid, cat, zone="taiwan"):
    return {"sourceId": sid, "category": {"zh": cat, "en": "Category"},
            "zone": zone}


class ZoneCapErrorsTests(unittest.TestCase):
    def test_three_same_source_blocked(self):
        stories = [story("nasa", CATS[i]) for i in range(3)]
        errors = zone_cap_errors(stories)
        self.assertTrue(any("來源" in e and "nasa" in e for e in errors), errors)

    def test_three_same_category_blocked(self):
        stories = [story(f"s{i}", CATS[0]) for i in range(3)]
        errors = zone_cap_errors(stories)
        self.assertTrue(any("分類" in e for e in errors), errors)

    def test_2221_distribution_passes(self):
        spec = [("a", CATS[0]), ("a", CATS[0]), ("b", CATS[1]), ("b", CATS[1]),
                ("c", CATS[2]), ("c", CATS[2]), ("d", CATS[3])]
        self.assertEqual(zone_cap_errors([story(s, c) for s, c in spec]), [])

    def test_focused_four_with_two_same_source_passes(self):
        spec = [("a", CATS[0]), ("a", CATS[0]), ("b", CATS[1]), ("c", CATS[2])]
        self.assertEqual(zone_cap_errors([story(s, c) for s, c in spec]), [])


class DeadProvider:
    def generate(self, *, model, prompt, timeout):
        raise AIError("503", status=503)


def cand(i, zone):
    # 遷移註記（2026-12-26 降級選稿分散修復）：標題改為逐則不同，
    # 避免標題去重先把候選擋下，讓本檔測試專注驗來源／分類上限本身。
    return {"candidateId": f"c{i}", "sourceId": "s1", "sourceIndex": i,
            "zone": zone,
            "originalTitle": f"行政院公布新措施（{i + 1}）" if zone == "taiwan" else f"UK announces new plan {i + 1}",
            "originalSummary": "行政院公布新措施，民眾可查詢原文了解細節與時程。" if zone == "taiwan" else "The government announced a new plan with details in the report.",
            "originalUrl": f"https://example.gov.tw/news/{i}",
            "licenseLevel": "green",
            "publishedAt": "2026-12-25T00:00:00+00:00"}


SRC = {"s1": {"schemaVersion": "2.0", "zone": "taiwan", "enabled": True,
              "feedUrl": "https://example.gov.tw/rss", "sourceId": "s1",
              "name": {"zh": "測試來源", "en": "Test Source"},
              "license": {"level": "green", "usage": "summary",
                          "verifiedAt": "2026-12-25T00:00:00+08:00",
                          "expiresAt": None,
                          "url": "https://example.gov.tw/license",
                          "attribution": "測試來源"},
              "allowedHosts": ["example.gov.tw"]}}


class GenerateZoneCapJudgmentTests(unittest.TestCase):
    def test_single_source_pool_no_longer_fills_zone(self):
        # 遷移註記（2026-12-26 降級選稿分散修復）：原測試預期產生端先把
        # 單一來源塞滿 7 則、再靠 zone_cap_errors 在 passed 判定擋下。
        # 分散修復後產生端選稿時即遵守每區單一來源 ≤2：單一來源候選池
        # 只能組出 2 則、不足最低則數判不可出刊，且產出本身合規。
        # 判定層對「已組好的超標版次」之擋下行為，仍由 ZoneCapErrorsTests
        # 與 SimulateOneEditionCapTests 覆蓋，強度不變。
        now = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)
        pol = ModelPolicy(models=["m1"], max_attempts_per_story=1,
                          backoff_seconds=(0,), sleep=lambda s: None)
        r = generate_zone([cand(i, "taiwan") for i in range(7)], SRC,
                          DeadProvider(), pol,
                          edition_id="2026-12-25-0700", zone="taiwan", now=now)
        self.assertEqual(len(r.stories), 2)
        self.assertFalse(r.publishable)
        self.assertEqual(zone_cap_errors(r.stories), [])


def bundle_story(sid, cat, zone, i):
    return {"sourceId": sid, "category": {"zh": cat, "en": "Category"},
            "zone": zone,
            "source": {"url": f"https://example.gov.tw/news/{zone}-{i}",
                       "licenseUrl": "https://example.gov.tw/license"}}


class SimulateOneEditionCapTests(unittest.TestCase):
    def _bundle(self, tw_spec, intl_spec):
        stories = ([bundle_story(s, c, "taiwan", i)
                    for i, (s, c) in enumerate(tw_spec)]
                   + [bundle_story(s, c, "international", i)
                      for i, (s, c) in enumerate(intl_spec)])
        return {"edition": {"editionId": "2026-12-26-0700"}, "stories": stories}

    def test_compliant_bundle_passes(self):
        tw = [("a", CATS[0]), ("a", CATS[0]), ("b", CATS[1]), ("b", CATS[1]),
              ("c", CATS[2]), ("c", CATS[2]), ("d", CATS[3])]
        intl = [("e", CATS[4]), ("e", CATS[4]), ("f", CATS[5]), ("f", CATS[5]),
                ("g", CATS[6]), ("g", CATS[6]), ("h", CATS[0])]
        result = simulate_one_edition(self._bundle(tw, intl))
        self.assertTrue(result["passed"], result)

    def test_three_same_source_fails_trial_check(self):
        tw = [("a", CATS[0]), ("b", CATS[1]), ("c", CATS[2]), ("d", CATS[3])]
        intl = [("govuk", CATS[0]), ("govuk", CATS[1]), ("govuk", CATS[2]),
                ("nasa", CATS[3]), ("noaa", CATS[4]), ("dol", CATS[5]),
                ("beehive", CATS[6])]
        result = simulate_one_edition(self._bundle(tw, intl))
        self.assertFalse(result["checks"]["international7"])
        self.assertFalse(result["passed"])

    def test_three_same_category_fails_trial_check(self):
        tw = [("a", CATS[0]), ("b", CATS[1]), ("c", CATS[2]), ("d", CATS[3])]
        intl = [("govuk", CATS[0]), ("nasa", CATS[0]), ("noaa", CATS[0]),
                ("dol", CATS[1]), ("beehive", CATS[2]),
                ("state", CATS[3]), ("gv", CATS[4])]
        result = simulate_one_edition(self._bundle(tw, intl))
        self.assertFalse(result["checks"]["international7"])
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
