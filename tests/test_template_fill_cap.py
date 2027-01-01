"""Offline tests: 降級補位上限（2027-01-01 定案版設計一・第 4 步）。

情境表（施工前諮詢定案）：
- 台灣區已有 4 → 最多補 1；已有 5 → 不補；已有 7 → 不補。
- 國際區已有 4 且可行性額度 0 → 不補；已有 3 且額度 1 → 最多補 1；
  額度 2 但缺口 1 → 只補 1。
- 一區補位不影響另一區；候補不足有多少補多少；無候補不出錯；
  重複呼叫不重複補入（冪等）。
- 事故回歸（2027-01-01 早版）：候補再多也不得把國際區未證明則數
  衝破 PUBLICATION_RULES["max_no_relation"]。
全部離線，不呼叫 Gemini。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import update_news as un  # noqa: E402
from redesign_rules import PUBLICATION_RULES, count_unproven_international  # noqa: E402

TARGET = PUBLICATION_RULES["zone_story_min"] + 1  # 安全墊 = 5


def art(i, sid, region, title=None):
    return {"sourceIndex": i, "sourceId": sid, "sourceName": sid,
            "region": region,
            "title": title or (f"台灣新聞標題第{i}則說明" if region == "TW"
                               else f"World story number {i}"),
            "description": "", "url": "https://example.gov/x",
            "publishedAt": "2027-01-01T05:00:00+08:00", "author": ""}


def ai_story(idx, sid, zone, score=None):
    """已產出的模型稿（形狀比照 _normalized_model_story 正規化結果）。"""
    if zone == "taiwan":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響說明", "en": "Local impact"}
    elif score and score >= 1:
        impact = {"kind": "indirect", "relevant": True,
                  "zh": "透過供應鏈傳導到台灣", "en": "Reaches Taiwan"}
    else:
        impact = {"kind": "none", "relevant": False,
                  "zh": "與台灣無直接關係", "en": "No direct relation"}
    return {"sourceIndex": idx, "sourceId": sid, "zone": zone,
            "region": "TW" if zone == "taiwan" else "GB",
            "taiwanScore": score if zone == "international" else None,
            "impact": impact}


def tw_articles(n, start=0):
    return [art(start + i, "tw_ey", "TW") for i in range(n)]


def intl_articles(n, start=100):
    return [art(start + i, "govuk", "GB") for i in range(n)]


def zones_of(items):
    return [i["zone"] for i in items]


class TaiwanCapTests(unittest.TestCase):
    def test_taiwan_at_4_fills_one(self):
        articles = tw_articles(7)
        existing = [ai_story(i, "tw_ey", "taiwan") for i in range(4)]
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 1)
        self.assertEqual(zones_of(items), ["taiwan"])

    def test_taiwan_at_5_fills_none(self):
        articles = tw_articles(8)
        existing = [ai_story(i, "tw_ey", "taiwan") for i in range(5)]
        self.assertEqual(un.template_fill_items(articles, existing), [])

    def test_taiwan_at_7_fills_none(self):
        articles = tw_articles(9)
        existing = [ai_story(i, "tw_ey", "taiwan") for i in range(7)]
        self.assertEqual(un.template_fill_items(articles, existing), [])


class InternationalAllowanceTests(unittest.TestCase):
    def test_intl_at_4_allowance_zero_fills_none(self):
        # 已有 4：proven 2＋未證明 2 → 額度 = 2+2-4 = 0（公式上限已滿）
        articles = intl_articles(8)
        existing = ([ai_story(100 + i, "govuk", "international", score=2)
                     for i in range(2)]
                    + [ai_story(102 + i, "govuk", "international", score=0)
                       for i in range(2)])
        self.assertEqual(un.template_fill_items(articles, existing), [])

    def test_intl_at_3_allowance_one_fills_one(self):
        # 已有 3：proven 2＋未證明 1 → 額度 = 2+2-3 = 1；缺口 2 → 補 1
        articles = intl_articles(8)
        existing = ([ai_story(100 + i, "govuk", "international", score=2)
                     for i in range(2)]
                    + [ai_story(102, "govuk", "international", score=0)])
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 1)
        self.assertEqual(zones_of(items), ["international"])

    def test_intl_allowance_two_gap_one_fills_one(self):
        # 已有 4：proven 4 → 額度 = 4+2-4 = 2；缺口 = 5-4 = 1 → 只補 1
        articles = intl_articles(8)
        existing = [ai_story(100 + i, "govuk", "international", score=3)
                    for i in range(4)]
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 1)
        self.assertEqual(zones_of(items), ["international"])


class ZoneIndependenceTests(unittest.TestCase):
    def test_fill_one_zone_leaves_other_alone(self):
        # 台灣已有 3（缺口 2）；國際已有 5（缺口 0）→ 只補台灣 2 則
        articles = tw_articles(7) + intl_articles(8)
        existing = ([ai_story(i, "tw_ey", "taiwan") for i in range(3)]
                    + [ai_story(100 + i, "govuk", "international", score=2)
                       for i in range(5)])
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 2)
        self.assertEqual(zones_of(items), ["taiwan", "taiwan"])


class PoolEdgeTests(unittest.TestCase):
    def test_candidates_insufficient_fills_what_exists(self):
        # 台灣已有 2（缺口 3），候補只剩 1 → 補 1、不出錯
        articles = tw_articles(3)
        existing = [ai_story(i, "tw_ey", "taiwan") for i in range(2)]
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 1)

    def test_no_candidates_no_error(self):
        self.assertEqual(un.template_fill_items([], []), [])
        articles = tw_articles(2)
        existing = [ai_story(i, "tw_ey", "taiwan") for i in range(2)]
        self.assertEqual(un.template_fill_items(articles, existing), [])


class IdempotencyTests(unittest.TestCase):
    def test_repeat_call_does_not_refill(self):
        articles = tw_articles(7) + intl_articles(8)
        existing = ([ai_story(i, "tw_ey", "taiwan") for i in range(3)]
                    + [ai_story(100, "govuk", "international", score=2),
                       ai_story(101, "govuk", "international", score=2),
                       ai_story(102, "govuk", "international", score=0)])
        first = un.template_fill_items(articles, existing)
        # 台灣缺口 2、國際額度 1 → 共補 3
        self.assertEqual(len(first), 3)
        second = un.template_fill_items(articles, existing + first)
        self.assertEqual(second, [])


class AccidentRegressionTests(unittest.TestCase):
    """2027-01-01 早版事故：差 1 則補 29 則、未證明衝爆上限。"""

    def test_fill_never_breaks_no_relation_cap(self):
        # 國際已有 4（proven 2＋未證明 2，已達公式上限）、候補 29 則
        # → 一則都不補；補後未證明計數仍 ≤ 上限。
        articles = intl_articles(33)
        existing = ([ai_story(100 + i, "govuk", "international", score=2)
                     for i in range(2)]
                    + [ai_story(102 + i, "govuk", "international", score=0)
                       for i in range(2)])
        items = un.template_fill_items(articles, existing)
        self.assertEqual(items, [])
        self.assertLessEqual(
            count_unproven_international(existing + items),
            PUBLICATION_RULES["max_no_relation"])

    def test_fill_up_to_cap_boundary_only(self):
        # 國際已有 3（proven 3＋未證明 0）、候補充足 → 補 2 則模板後
        # 未證明恰達上限 2，不多補（缺口 2、額度 2）。
        articles = intl_articles(12)
        existing = [ai_story(100 + i, "govuk", "international", score=2)
                    for i in range(3)]
        items = un.template_fill_items(articles, existing)
        self.assertEqual(len(items), 2)
        self.assertEqual(
            count_unproven_international(existing + items),
            PUBLICATION_RULES["max_no_relation"])
        # 補後總則數恰為安全墊
        self.assertEqual(len(existing) + len(items), TARGET)


if __name__ == "__main__":
    unittest.main()
