"""彈性門檻（2026-12-26 站主批准）：試跑 passed 判定同步彈性化。

每區達到完整版 7 則或重點版 4 則、且品質檢查過關，passed 才算通過；
低於 4 則或品質不過仍算未通過。檢查鍵名沿用 taiwan7/international7。
"""
import json
import unittest
from datetime import date, datetime, timezone

from transbrief_v2.ai_content import ModelPolicy, generate_zone
from transbrief_v2.parallel_trial import TrialRecorder, simulate_one_edition

NOW = datetime(2026, 12, 26, 0, 30, tzinfo=timezone.utc)


def source(zone="taiwan"):
    return {
        "schemaVersion": "2.0", "sourceId": "tw-gov",
        "name": {"zh": "測試來源", "en": "Test Source"}, "zone": zone,
        "feedUrl": "https://tw-gov.example.gov/feed",
        "allowedHosts": ["tw-gov.example.gov"],
        "license": {"level": "green", "usage": "summary",
                    "url": "https://tw-gov.example.gov/license",
                    "attribution": "資料來源：測試來源",
                    "verifiedAt": "2026-12-01T00:00:00+08:00", "expiresAt": None},
        "enabled": True,
    }


def candidate(i, zone="taiwan"):
    return {
        "schemaVersion": "2.0", "candidateId": f"c-{i}", "sourceId": "tw-gov",
        "sourceIndex": i, "zone": zone,
        "originalTitle": "政府宣布 2027 年新制，補助 100 元",
        "originalUrl": f"https://tw-gov.example.gov/news/{i}",
        "publishedAt": "2026-12-26T06:00:00+08:00",
        "fetchedAt": "2026-12-26T06:15:00+08:00",
        "licenseLevel": "green", "dedupeKey": f"k{i}",
        "originalSummary": "政府宣布 2027 年起補助 100 元，影響民眾。",
        "trust": "untrusted_external",
    }


def good_ai():
    return {
        "category": {"zh": "健康與社會", "en": "Health and Society"}, "importance": 4,
        "title": {"zh": "政府宣布 2027 年新制補助 100 元",
                  "en": "Government announces 100 subsidy from 2027"},
        "summary": {"zh": "政府宣布 2027 年起提供補助 100 元，民眾可依規定申請並留意期限。",
                    "en": "The government will provide a subsidy of 100 from 2027; people may apply."},
        "content": {"zh": "政府宣布 2027 年起實施新制，每人補助 100 元，相關單位將公布申請方式與期限，民眾應備妥文件。",
                    "en": "The government will start the scheme in 2027 with a subsidy of 100 per person and publish how to apply."},
        "impact": {"kind": "local", "relevant": True,
                   "zh": "影響台灣民眾，2027 年起可領補助 100 元，應留意申請時間。",
                   "en": "Affects people in Taiwan, who can receive 100 from 2027 and should note the timing."},
    }


class MockProvider:
    def generate(self, *, model, prompt, timeout):
        return json.dumps(good_ai(), ensure_ascii=False)


def zone_result(n):
    cands = [candidate(i) for i in range(n)]
    return generate_zone(cands, {"tw-gov": source()}, MockProvider(),
                         ModelPolicy(models=["m"], sleep=lambda s: None),
                         edition_id="2026-12-26-0700", zone="taiwan", now=NOW)


class GenerateZoneFlexibleTests(unittest.TestCase):
    def test_full_seven_publishable(self):
        r = zone_result(7)
        self.assertEqual(len(r.stories), 7)
        self.assertTrue(r.publishable)

    def test_focused_five_and_four_publishable(self):
        for n in (5, 4):
            r = zone_result(n)
            self.assertEqual(len(r.stories), n)
            self.assertTrue(r.publishable, f"{n} 則應可出刊（重點版）")

    def test_below_min_not_publishable(self):
        r = zone_result(3)
        self.assertEqual(len(r.stories), 3)
        self.assertFalse(r.publishable)


def bundle(tw, intl):
    stories = []
    for i in range(tw):
        stories.append({"zone": "taiwan",
                        "source": {"url": f"https://tw.example.gov/{i}",
                                   "licenseUrl": "https://tw.example.gov/license"}})
    for i in range(intl):
        stories.append({"zone": "international",
                        "source": {"url": f"https://uk.example.gov/{i}",
                                   "licenseUrl": "https://uk.example.gov/license"}})
    return {"edition": {"editionId": "2026-12-26-0700"}, "stories": stories}


class SimulateFlexibleTests(unittest.TestCase):
    def test_focused_edition_passes(self):
        result = simulate_one_edition(bundle(5, 6))
        self.assertTrue(result["checks"]["taiwan7"])
        self.assertTrue(result["checks"]["international7"])
        self.assertTrue(result["passed"])

    def test_full_edition_passes(self):
        self.assertTrue(simulate_one_edition(bundle(7, 7))["passed"])

    def test_below_min_fails(self):
        result = simulate_one_edition(bundle(3, 7))
        self.assertFalse(result["checks"]["taiwan7"])
        self.assertFalse(result["passed"])

    def test_recorder_counts_focused_edition_as_passed(self):
        recorder = TrialRecorder(date(2026, 12, 26))
        checks = simulate_one_edition(bundle(4, 4))["checks"]
        entry = recorder.record("2026-12-26", "0700", checks)
        self.assertTrue(entry["passed"])
        self.assertEqual(recorder.summary()["passedEditions"], 1)


if __name__ == "__main__":
    unittest.main()
