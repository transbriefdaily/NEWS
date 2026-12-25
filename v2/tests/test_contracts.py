import copy
import unittest
from datetime import datetime, timezone

from transbrief_v2.contracts import (
    validate_candidate, validate_edition, validate_publication_record,
    validate_source, validate_story,
)

NOW = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)  # 09:00 Taipei
EDITION_ID = "2026-12-25-0700"


def source(source_id="tw-gov", zone="taiwan", level="green"):
    usage = {"green": "summary", "yellow": "facts_only"}.get(level, "forbidden")
    return {
        "schemaVersion": "2.0", "sourceId": source_id,
        "name": {"zh": "測試來源", "en": "Test Source"}, "zone": zone,
        "feedUrl": f"https://{source_id}.example.gov/feed",
        "allowedHosts": [f"{source_id}.example.gov"],
        "license": {"level": level, "usage": usage,
                    "url": f"https://{source_id}.example.gov/license",
                    "attribution": "資料來源：測試來源",
                    "verifiedAt": "2026-12-01T00:00:00+08:00", "expiresAt": None},
        "enabled": level in {"green", "yellow"},
    }


SOURCES = {
    "tw-gov": source("tw-gov", "taiwan", "green"),
    "intl-gov": source("intl-gov", "international", "green"),
    "tw-yellow": source("tw-yellow", "taiwan", "yellow"),
}


def candidate(index, zone):
    source_id = "tw-gov" if zone == "taiwan" else "intl-gov"
    return {
        "schemaVersion": "2.0", "candidateId": f"c-{zone}-{index}",
        "sourceId": source_id, "sourceIndex": index, "zone": zone,
        "originalTitle": f"Original {zone} {index}",
        "originalUrl": f"https://{source_id}.example.gov/news/{index}",
        "publishedAt": "2026-12-25T06:00:00+08:00",
        "fetchedAt": "2026-12-25T06:15:00+08:00",
        "licenseLevel": "green", "dedupeKey": f"{zone}-{index}",
        "originalSummary": "Original summary",
    }


def story(index, zone):
    c = candidate(index, zone)
    impact = ({"kind": "local", "relevant": True,
               "zh": "影響台灣讀者與相關業者，今天起需要注意新的辦理方式。",
               "en": "Affects readers and businesses in Taiwan, who should note the new process today."}
              if zone == "taiwan" else
              {"kind": "direct", "relevant": True,
               "zh": "透過供應鏈與價格傳導，直接影響台灣進口成本與相關產業。",
               "en": "Directly affects Taiwan import costs and related industries through supply chains and prices."})
    return {
        "schemaVersion": "2.0", "storyId": f"s-{zone}-{index}",
        "editionId": EDITION_ID, "candidateId": c["candidateId"],
        "sourceIndex": index, "sourceId": c["sourceId"], "zone": zone,
        "category": {"zh": "科技與供應鏈", "en": "Technology & supply chains"},
        "importance": 4,
        "title": {"zh": f"{'台灣' if zone == 'taiwan' else '國際'}測試新聞第{index}則",
                  "en": f"Test {zone} story {index}"},
        "summary": {"zh": "這是足夠長的中文摘要，說明事件重點與後續發展。",
                    "en": "This is a sufficiently long English summary of the event and its development."},
        "content": {"zh": "這是足夠長的中文內容，完整說明事件背景、關鍵數字與後續影響。",
                    "en": "This is sufficiently long English content explaining the background, key figures, and impact."},
        "impact": impact,
        "source": {"name": {"zh": "測試來源", "en": "Test Source"}, "url": c["originalUrl"],
                   "publishedAt": c["publishedAt"],
                   "licenseUrl": f"https://{c['sourceId']}.example.gov/license",
                   "attribution": "資料來源：測試來源"},
        "verification": {"status": "verified", "checkedAt": "2026-12-25T06:30:00+08:00",
                         "checks": ["source", "license", "impact"]},
    }


def bundle():
    stories = [story(i, "taiwan") for i in range(1, 8)] + [story(i, "international") for i in range(1, 8)]
    candidates = {c["candidateId"]: c for c in
                  [candidate(i, "taiwan") for i in range(1, 8)] +
                  [candidate(i, "international") for i in range(1, 8)]}
    edition = {
        "schemaVersion": "2.0", "editionId": EDITION_ID, "slot": "0700",
        "timezone": "Asia/Taipei", "targetAt": "2026-12-25T07:00:00+08:00",
        "publishedAt": "2026-12-25T07:01:00+08:00",
        "hook": {"zh": "台灣今日重點與國際情勢一次看懂。", "en": "Today's Taiwan and world headlines at a glance."},
        "taiwanStoryIds": [f"s-taiwan-{i}" for i in range(1, 8)],
        "internationalStoryIds": [f"s-international-{i}" for i in range(1, 8)],
        "homepage": {"hookStoryId": "s-taiwan-1",
                     "featuredStoryIds": ["s-taiwan-1", "s-taiwan-2", "s-international-1"]},
        "validation": {"status": "passed", "checkedAt": "2026-12-25T06:45:00+08:00", "errors": []},
        "deployment": {"version": "test-sha", "deployedAt": "2026-12-25T07:01:00+08:00"},
    }
    return edition, stories, candidates


class ContractTests(unittest.TestCase):
    def assertRejected(self, errors, text):
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid_source_candidate_story_and_edition(self):
        self.assertEqual(validate_source(SOURCES["tw-gov"], now=NOW), [])
        self.assertEqual(validate_candidate(candidate(1, "taiwan"), SOURCES, now=NOW), [])
        edition, stories, candidates = bundle()
        self.assertEqual(validate_story(stories[0], candidate=candidates[stories[0]["candidateId"]], sources=SOURCES, now=NOW), [])
        self.assertEqual(validate_edition(edition, stories, candidates=candidates, sources=SOURCES, now=NOW), [])

    def test_8_plus_6_rejected(self):
        edition, stories, candidates = bundle()
        extra = story(8, "taiwan"); stories[13] = extra
        candidates[extra["candidateId"]] = candidate(8, "taiwan")
        edition["taiwanStoryIds"].append(extra["storyId"])
        edition["internationalStoryIds"].pop()
        self.assertRejected(validate_edition(edition, stories, candidates=candidates, sources=SOURCES, now=NOW), "恰好 7")

    def test_missing_impact_rejected(self):
        s = story(1, "taiwan"); del s["impact"]
        self.assertRejected(validate_story(s, sources=SOURCES, now=NOW), "impact 不可缺失")

    def test_forged_source_id_rejected(self):
        s = story(1, "taiwan"); s["sourceId"] = "intl-gov"
        self.assertRejected(validate_story(s, candidate=candidate(1, "taiwan"), sources=SOURCES, now=NOW), "偽造")

    def test_red_and_unknown_sources_cannot_enable(self):
        for level in ("red", "unknown"):
            bad = source("bad", "taiwan", level); bad["enabled"] = True
            self.assertRejected(validate_source(bad, now=NOW), "只有綠燈或黃燈")

    def test_future_candidate_rejected(self):
        c = candidate(1, "taiwan"); c["publishedAt"] = "2026-12-26T06:00:00+08:00"
        self.assertRejected(validate_candidate(c, SOURCES, now=NOW), "不可晚於")

    def test_old_candidate_rejected(self):
        c = candidate(1, "taiwan"); c["publishedAt"] = "2026-12-20T06:00:00+08:00"
        self.assertRejected(validate_candidate(c, SOURCES, now=NOW), "超過 48 小時")

    def test_duplicate_story_rejected(self):
        edition, stories, candidates = bundle()
        stories[1]["source"]["url"] = stories[0]["source"]["url"]
        self.assertRejected(validate_edition(edition, stories, candidates=candidates, sources=SOURCES, now=NOW), "重複")

    def test_zone_mismatch_rejected(self):
        s = story(1, "taiwan"); s["zone"] = "international"
        self.assertRejected(validate_story(s, candidate=candidate(1, "taiwan"), sources=SOURCES, now=NOW), "不一致")

    def test_missing_original_url_rejected(self):
        s = story(1, "taiwan"); s["source"]["url"] = ""
        self.assertRejected(validate_story(s, sources=SOURCES, now=NOW), "原文連結")

    def test_impact_kind_relevant_mismatch_rejected(self):
        s = story(1, "international"); s["impact"].update(kind="none", relevant=True)
        self.assertRejected(validate_story(s, sources=SOURCES, now=NOW), "relevant=false")
        s["impact"].update(kind="direct", relevant=False)
        self.assertRejected(validate_story(s, sources=SOURCES, now=NOW), "relevant=true")

    def test_lookalike_host_rejected(self):
        c = candidate(1, "taiwan"); c["originalUrl"] = "https://tw-gov.example.gov.evil.test/news/1"
        self.assertRejected(validate_candidate(c, SOURCES, now=NOW), "allowedHosts")

    def test_publication_record_rules(self):
        record = {"schemaVersion": "2.0", "actionId": "a1", "idempotencyKey": f"{EDITION_ID}-facebook",
                  "editionId": EDITION_ID, "channel": "facebook", "status": "succeeded", "attempt": 1,
                  "startedAt": "2026-12-25T07:20:00+08:00", "completedAt": "2026-12-25T07:21:00+08:00",
                  "externalUrl": None, "error": None}
        self.assertRejected(validate_publication_record(record), "externalUrl")
        record["externalUrl"] = "https://www.facebook.com/example"
        self.assertEqual(validate_publication_record(record), [])


if __name__ == "__main__":
    unittest.main()
