"""開發三件組（2026-12-28 站主拍板）離線測試：

1. 換選修法：驗證因國際區 0 分過多擋下時，從已寫好的備選稿換選，
   不新增 Gemini 呼叫；換選仍失敗回傳 None 交既有階梯處理。
2. 內部暫存區：被擋稿件連同原因存進 holding/、去重、保留上限、
   撈回與刊出後移除。
3. 與台灣關係分數（0–3）：寫稿閘門逐則驗分數、驗證計數改用分數、
   分數一路帶進發布格式。

全部離線：Gemini 以 mock urlopen 模擬，不連網、不呼叫真 API。
"""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redesign_rules  # noqa: E402
import update_news as un  # noqa: E402

TODAY = "2026-12-28"
NOW = dt.datetime(2026, 12, 28, 18, 5, tzinfo=un.TZ_TPE)


# ---------------------------------------------------------------- 共用組稿
def candidate(index, zone):
    taiwan = zone == "taiwan"
    return {
        "sourceIndex": index,
        "sourceId": f"src{index}",
        "sourceName": f"Source {index}",
        "category": list(un.TOPIC_LABELS)[index % len(un.TOPIC_LABELS)],
        "region": "TW" if taiwan else "US",
        "continentHint": "Asia" if taiwan else "North America",
        "title": f"Candidate {index}",
        "url": f"https://example.com/{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-28T06:00:00+08:00",
    }


def model_item(article, *, score="keep", kind=None, importance=3):
    """模擬 Gemini 回傳的一則（model 格式）。"""
    zone = un._derived_zone(article)
    if kind is None:
        kind = "local" if zone == "taiwan" else "indirect"
    if kind == "local":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    elif kind == "none":
        impact = {"kind": "none", "relevant": False,
                  "zh": "與台灣無直接傳導路徑", "en": "No direct path to Taiwan"}
    else:
        impact = {"kind": kind, "relevant": True,
                  "zh": "透過供應鏈傳導到台灣市場",
                  "en": "Transmitted to Taiwan through supply chains and markets"}
    item = {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": importance,
        "impact": impact,
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": article["category"],
        "title": f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }
    if score != "keep":
        item["taiwanScore"] = score
    elif zone == "international":
        item["taiwanScore"] = {"none": 0, "indirect": 2, "direct": 3}[kind]
    else:
        item["taiwanScore"] = 0
    return item


TW_SOURCES = [
    ("tw_ey", "https://www.ey.gov.tw/Page/a"),
    ("moea", "https://www.moea.gov.tw/Mns/news/b"),
    ("mohw", "https://www.mohw.gov.tw/cp-c"),
    ("moe", "https://www.moe.gov.tw/News/d"),
    ("moa", "https://www.moa.gov.tw/news/e"),
    ("mol", "https://www.mol.gov.tw/news/f"),
    ("nstc", "https://www.nstc.gov.tw/news/g"),
]
INTL_SOURCES = [
    ("govuk", "https://www.gov.uk/government/news/a", "GB", "Europe"),
    ("nasa", "https://www.nasa.gov/news/a", "US", "North America"),
    ("state_dept", "https://www.state.gov/press/a", "US", "North America"),
    ("beehive", "https://www.beehive.govt.nz/releases/a", "NZ", "Oceania"),
    ("noaa", "https://www.noaa.gov/news/a", "US", "North America"),
    ("dol", "https://www.dol.gov/news/a", "US", "North America"),
    ("global_voices", "https://globalvoices.org/2026/12/26/a", "GLOBAL", "Global"),
]
CATEGORIES_ZH = [label[0] for label in un.TOPIC_LABELS.values()]


def published_story(index, zone, *, score="derive", kind=None, importance=3):
    """發布格式稿件（validate_editorial_set／publish_gate／換選用）。"""
    if zone == "taiwan":
        sid, base = TW_SOURCES[index % len(TW_SOURCES)]
        region, continent = "TW", "Asia"
        kind = kind or "local"
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
        url = f"{base}{index}"
    else:
        sid, base, region, continent = INTL_SOURCES[index % len(INTL_SOURCES)]
        kind = kind or "indirect"
        if kind == "none":
            impact = {"kind": "none", "relevant": False,
                      "zh": "與台灣無直接傳導路徑", "en": "No direct path to Taiwan"}
        else:
            impact = {"kind": kind, "relevant": True,
                      "zh": "透過供應鏈傳導到台灣市場",
                      "en": "Transmitted to Taiwan through supply chains and markets"}
        url = f"{base}{index}"
    story = {
        "id": f"{TODAY}-{index}",
        "sourceId": sid, "region": region, "zone": zone, "url": url,
        "continent": continent, "country": "",
        "category": {"zh": CATEGORIES_ZH[index % 7], "en": "Category"},
        "title": {"zh": f"標題{index}", "en": f"Title {index}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact,
        "importance": importance,
    }
    if score != "derive":
        story["taiwanScore"] = score
    elif zone == "taiwan":
        story["taiwanScore"] = None
    return story


def edition(tw=5, intl_specs=((2, "indirect"),) * 5):
    """組一版可通過完整驗證的稿件；intl_specs 為 (score, kind) 清單。"""
    stories = [published_story(i, "taiwan") for i in range(tw)]
    for j, (score, kind) in enumerate(intl_specs):
        stories.append(published_story(
            100 + j, "international", score=score, kind=kind,
            importance=3 + (j % 3)))
    return stories


# ---------------------------------------------------------------- 分數閘門
class ScoreNormalizationTests(unittest.TestCase):
    def normalize(self, zone, **kwargs):
        article = candidate(1 if zone == "taiwan" else 101, zone)
        src = {"sourceId": article["sourceId"], "region": article["region"],
               "category": "security"}
        return un._normalized_model_story(model_item(article, **kwargs), src, zone)

    def test_valid_scores_pass(self):
        for score, kind in ((0, "none"), (1, "indirect"), (2, "indirect"),
                            (2, "direct"), (3, "direct")):
            result = self.normalize("international", score=score, kind=kind)
            self.assertIsNotNone(result, f"score={score} kind={kind} 應通過")
            self.assertEqual(result["taiwanScore"], score)

    def test_missing_score_rejected_per_story(self):
        article = candidate(101, "international")
        src = {"sourceId": article["sourceId"], "region": "US", "category": "security"}
        item = model_item(article)
        del item["taiwanScore"]
        self.assertIsNone(un._normalized_model_story(item, src, "international"))

    def test_out_of_range_and_wrong_type_rejected(self):
        for bad in (4, -1, "2", 2.0, True, None):
            self.assertIsNone(
                self.normalize("international", score=bad, kind="indirect"),
                f"score={bad!r} 應逐則擋下")

    def test_score_impact_inconsistent_rejected(self):
        self.assertIsNone(self.normalize("international", score=2, kind="none"))
        self.assertIsNone(self.normalize("international", score=0, kind="direct"))
        self.assertIsNone(self.normalize("international", score=0, kind="indirect"))

    def test_taiwan_score_normalized_to_none(self):
        result = self.normalize("taiwan", score=3)
        self.assertIsNotNone(result)
        self.assertIsNone(result["taiwanScore"])


class TaiwanRelationScoreTests(unittest.TestCase):
    def test_field_wins_over_kind(self):
        story = {"taiwanScore": 2, "impact": {"kind": "none"}}
        self.assertEqual(un.taiwan_relation_score(story), 2)
        self.assertEqual(redesign_rules.taiwan_relation_score(story), 2)

    def test_derivation_without_field(self):
        for kind, expected in (("none", 0), ("indirect", 1), ("direct", 2),
                               ("local", None)):
            story = {"impact": {"kind": kind}}
            self.assertEqual(un.taiwan_relation_score(story), expected, kind)
            self.assertEqual(redesign_rules.taiwan_relation_score(story), expected, kind)

    def test_none_field_falls_back_to_derivation(self):
        story = {"taiwanScore": None, "impact": {"kind": "none"}}
        self.assertEqual(un.taiwan_relation_score(story), 0)

    def test_invalid_field_is_minus_one(self):
        for bad in (4, -1, "1", 1.5, True):
            story = {"taiwanScore": bad, "impact": {"kind": "indirect"}}
            self.assertEqual(un.taiwan_relation_score(story), -1, bad)
            self.assertEqual(redesign_rules.taiwan_relation_score(story), -1, bad)


# ---------------------------------------------------------------- 驗證計數
class ValidateScoreCountTests(unittest.TestCase):
    def test_four_zero_scores_raise_impact_count_error(self):
        stories = edition(intl_specs=((0, "none"),) * 4 + ((2, "indirect"),))
        with self.assertRaises(un.ImpactCountError):
            un.validate_editorial_set(stories)
        # ImpactCountError 是 RuntimeError 子類，舊有 except 寫法相容。
        with self.assertRaises(RuntimeError):
            un.validate_editorial_set(stories)

    def test_three_zero_scores_rejected_after_unification(self):
        # 2027-01-01 地基步：未證明上限兩道門檻統一為 2（定案版），
        # 舊制「validate 上限 3 放行 3 則」已廢止——3 則 0 分現在
        # 在 validate 就擋下，與 publish_gate 同一把尺。
        stories = edition(intl_specs=((0, "none"),) * 3 + ((2, "indirect"),) * 2)
        with self.assertRaises(un.ImpactCountError) as ctx:
            un.validate_editorial_set(stories)
        self.assertIn("上限2", str(ctx.exception))

    def test_two_zero_scores_pass(self):
        stories = edition(intl_specs=((0, "none"),) * 2 + ((2, "indirect"),) * 3)
        un.validate_editorial_set(stories)  # 不應拋出

    def test_legacy_kind_none_derivation_still_counts(self):
        specs = []
        stories = [published_story(i, "taiwan") for i in range(5)]
        for j in range(5):
            kind = "none" if j < 4 else "indirect"
            stories.append(published_story(100 + j, "international", kind=kind))
        with self.assertRaises(un.ImpactCountError):
            un.validate_editorial_set(stories)

    def test_invalid_score_rejected_per_story_message(self):
        stories = edition()
        stories[-1]["taiwanScore"] = 9
        with self.assertRaises(RuntimeError) as ctx:
            un.validate_editorial_set(stories)
        self.assertIn("與台灣關係分數不合法", str(ctx.exception))


class PublishGateScoreCountTests(unittest.TestCase):
    def test_gate_counts_score_not_kind(self):
        # impact 形式上是 indirect（舊規則不計），但分數 0 → 新定義要計。
        stories = edition(tw=7, intl_specs=((0, "indirect"),) * 3 + ((2, "indirect"),) * 4)
        errors = redesign_rules.publish_gate(stories)
        self.assertTrue(any("超過上限2則" in e for e in errors), errors)

    def test_gate_two_zero_scores_pass(self):
        stories = edition(tw=7, intl_specs=((0, "none"),) * 2 + ((2, "indirect"),) * 5)
        errors = redesign_rules.publish_gate(stories)
        self.assertFalse(any("超過上限2則" in e for e in errors), errors)


# ---------------------------------------------------------------- spares
class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def gemini_payload(stories):
    body = {
        "hook": "本版重點",
        "stories": stories,
        "taiwanImpact": {k: "【間接影響】測試" for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test" for k in ("security", "energy", "finance", "tech", "conclusion")},
    }
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(body, ensure_ascii=False)}]}}]}


class SparesTests(unittest.TestCase):
    def test_spares_kept_with_zero_extra_gemini_calls(self):
        taiwan_articles = [candidate(i, "taiwan") for i in range(7)]
        intl_articles = [candidate(100 + i, "international") for i in range(10)]
        articles = taiwan_articles + intl_articles
        requests = []

        def fake_urlopen(request, timeout=45):
            body = json.loads(request.data.decode("utf-8"))
            prompt = json.loads(body["contents"][0]["parts"][0]["text"])
            requests.append(prompt["zone"])
            if prompt["zone"] == "taiwan":
                return FakeResponse(gemini_payload(
                    [model_item(a) for a in taiwan_articles]))
            # 國際區一次回 9 則：7 則選入、2 則成為備選。
            return FakeResponse(gemini_payload(
                [model_item(a) for a in intl_articles[:9]]))

        calls_before = un.GEMINI_STATS["calls"]
        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            mock.patch.object(un, "discover_model_v1beta", return_value="model-a"),
            mock.patch.object(un, "DISCOVERED_MODELS", ["model-a"]),
            mock.patch.object(un.urllib.request, "urlopen", side_effect=fake_urlopen),
            mock.patch.object(un.time, "sleep", return_value=None),
        ):
            result = un.call_model(articles, TODAY)

        intl_stories = [s for s in result["stories"] if s["zone"] == "international"]
        self.assertEqual(len(intl_stories), 7)
        spare_indices = sorted(s["sourceIndex"] for s in result["spares"])
        self.assertEqual(spare_indices, [107, 108])
        # 備選來自同批回應：全程只有兩次呼叫（每區一次），零額外呼叫。
        self.assertEqual(len(requests), 2)
        self.assertEqual(un.GEMINI_STATS["calls"] - calls_before, 2)


# ---------------------------------------------------------------- 換選
class ReselectionTests(unittest.TestCase):
    def test_reselect_success(self):
        stories = edition(intl_specs=((0, "none"),) * 4 + ((2, "indirect"),) * 3)
        # 0 分稿給不同重要度，驗證先換掉重要度最低的兩則。
        zero_stories = [s for s in stories if s.get("taiwanScore") == 0]
        for story, importance in zip(zero_stories, (5, 1, 4, 2)):
            story["importance"] = importance
        spares = [
            published_story(200, "international", score=3, kind="direct"),
            published_story(201, "international", score=1, kind="indirect"),
            published_story(202, "international", score=2, kind="indirect"),
        ]
        result = un.reselect_for_impact(stories, spares, today_str=TODAY)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(len(new_stories), len(stories))
        self.assertEqual(
            sorted(s["sourceId"] for s in swapped_out),
            sorted(zero_stories[i]["sourceId"] for i in (1, 3)))
        self.assertEqual([s["sourceId"] for s in swapped_in],
                         [spares[0]["sourceId"], spares[2]["sourceId"]])
        zero_n = sum(1 for s in new_stories
                     if un.taiwan_relation_score(s) == 0
                     and un.zone_of_story(s) == "international")
        self.assertEqual(zero_n, 2)
        ids = [s["id"] for s in new_stories]
        self.assertEqual(ids, [f"{TODAY}-{i}" for i in range(1, len(ids) + 1)])
        # 換完的清單要能通過完整驗證與發布門檻的 0 分計數。
        un.validate_editorial_set(new_stories)
        gate_errors = redesign_rules.publish_gate(new_stories)
        self.assertFalse(any("超過上限2則" in e for e in gate_errors), gate_errors)

    def test_reselect_partial_swap_and_shrink(self):
        # 0 分 5 則（excess 3）、備選只有 1 則可用：換 1 則＋純移出 2 則，
        # 國際區 7 → 5 則、0 分降到 2 則，仍達每區最低 4 則 → 救援成立。
        stories = edition(intl_specs=((0, "none"),) * 5 + ((2, "indirect"),) * 2)
        spares = [published_story(200, "international", score=3, kind="direct")]
        result = un.reselect_for_impact(stories, spares, today_str=TODAY)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(len(swapped_in), 1)
        self.assertEqual(len(swapped_out), 3)
        intl = [s for s in new_stories if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 5)
        zero_n = sum(1 for s in intl if un.taiwan_relation_score(s) == 0)
        self.assertEqual(zero_n, 2)
        un.validate_editorial_set(new_stories)
        gate_errors = redesign_rules.publish_gate(new_stories)
        self.assertFalse(any("超過上限2則" in e for e in gate_errors), gate_errors)

    def test_reselect_pure_drop_without_spares(self):
        # 2026-12-29 早版實況：0 分 4 則、備選可用 0 則 → 純移出 2 則，
        # 國際區剩 5 則、0 分 2 則即可出刊，不必整版保留上一版。
        stories = edition(intl_specs=((0, "none"),) * 4 + ((2, "indirect"),) * 3)
        result = un.reselect_for_impact(stories, [], today_str=TODAY)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(swapped_in, [])
        self.assertEqual(len(swapped_out), 2)
        intl = [s for s in new_stories if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 5)
        zero_n = sum(1 for s in intl if un.taiwan_relation_score(s) == 0)
        self.assertEqual(zero_n, 2)
        un.validate_editorial_set(new_stories)

    def test_reselect_shrink_below_floor_returns_none(self):
        # 0 分 6 則（excess 4）、無備選：移出 4 則後國際區只剩 3 則，
        # 低於每區最低 4 則 → 放棄救援、回傳 None 交沒料階梯處理。
        stories = edition(intl_specs=((0, "none"),) * 6 + ((2, "indirect"),) * 1)
        self.assertIsNone(un.reselect_for_impact(stories, [], today_str=TODAY))

    def test_reselect_shrink_to_exact_floor(self):
        # 0 分 5 則、無備選：移出 3 則後國際區剛好 4 則 → 救援成立。
        stories = edition(intl_specs=((0, "none"),) * 5 + ((2, "indirect"),) * 2)
        result = un.reselect_for_impact(stories, [], today_str=TODAY)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        intl = [s for s in new_stories if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 4)
        zero_n = sum(1 for s in intl if un.taiwan_relation_score(s) == 0)
        self.assertEqual(zero_n, 2)
        un.validate_editorial_set(new_stories)

    def test_reselect_not_needed_returns_none(self):
        stories = edition(intl_specs=((0, "none"),) * 2 + ((2, "indirect"),) * 3)
        spares = [published_story(200, "international", score=3, kind="direct")]
        self.assertIsNone(un.reselect_for_impact(stories, spares, today_str=TODAY))

    def test_reselect_ignores_zero_score_and_taiwan_spares(self):
        # 備選池過濾不變：0 分國際稿與台灣稿都不算可用備選；可用 0 則時
        # 改走純移出（國際 7 → 5 則），換入必須是空的。
        stories = edition(intl_specs=((0, "none"),) * 4 + ((2, "indirect"),) * 3)
        spares = [
            published_story(200, "international", score=0, kind="none"),
            published_story(201, "taiwan"),
        ]
        result = un.reselect_for_impact(stories, spares, today_str=TODAY)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(swapped_in, [])
        self.assertEqual(len(swapped_out), 2)
        intl = [s for s in new_stories if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 5)


# ---------------------------------------------------------------- 暫存區
class HoldingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.holding_path = root / "holding" / "holding.json"
        self.news_path = root / "news.json"
        self.archive_path = root / "news_archive.json"
        self.news_path.write_text(json.dumps({"newsList": []}), encoding="utf-8")
        self.archive_path.write_text(json.dumps([]), encoding="utf-8")
        patches = [
            mock.patch.object(un, "HOLDING_JSON_PATH", self.holding_path),
            mock.patch.object(un, "NEWS_JSON_PATH", self.news_path),
            mock.patch.object(un, "ARCHIVE_JSON_PATH", self.archive_path),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def save(self, stories, reason="測試擋版"):
        return un.save_to_holding(
            stories, reason=reason, today_str=TODAY, slot="18:00", now=NOW)

    def test_save_and_load_candidates(self):
        stories = [published_story(100 + i, "international") for i in range(3)]
        self.assertEqual(self.save(stories), 3)
        entries = json.loads(self.holding_path.read_text(encoding="utf-8"))
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0]["reason"], "測試擋版")
        self.assertEqual(entries[0]["slot"], "18:00")
        candidates = un.load_holding_candidates(TODAY)
        self.assertEqual(len(candidates), 3)

    def test_dedupe_within_holding(self):
        stories = [published_story(100, "international")]
        self.assertEqual(self.save(stories), 1)
        self.assertEqual(self.save(stories), 0)
        self.assertEqual(len(un.load_holding()), 1)

    def test_published_stories_never_enter_holding(self):
        story = published_story(100, "international")
        self.news_path.write_text(
            json.dumps({"newsList": [story]}), encoding="utf-8")
        self.assertEqual(self.save([story]), 0)
        self.assertEqual(un.load_holding_candidates(TODAY), [])

    def test_consume_holding_after_publish(self):
        stories = [published_story(100 + i, "international") for i in range(2)]
        self.save(stories)
        un.consume_holding(stories[:1])
        remaining = un.load_holding()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["story"]["sourceId"], stories[1]["sourceId"])

    def test_retention_prunes_old_entries(self):
        old = published_story(100, "international")
        un.save_to_holding([old], reason="舊", today_str="2026-12-24",
                           slot="07:00",
                           now=dt.datetime(2026, 12, 24, 7, 5, tzinfo=un.TZ_TPE))
        fresh = published_story(101, "international")
        self.save([fresh])
        entries = un.load_holding()
        self.assertEqual([e["story"]["sourceId"] for e in entries],
                         [fresh["sourceId"]])
        self.assertEqual(
            [s["sourceId"] for s in un.load_holding_candidates(TODAY)],
            [fresh["sourceId"]])

    def test_cap_keeps_newest_sixty(self):
        many = []
        for i in range(65):
            story = published_story(100 + i, "international")
            story["url"] = f"https://www.gov.uk/government/news/a{i}"
            many.append(story)
        self.save(many)
        entries = un.load_holding()
        self.assertEqual(len(entries), un.HOLDING_MAX_ENTRIES)
        self.assertEqual(entries[-1]["story"]["url"], many[-1]["url"])

    def test_save_failure_never_raises(self):
        blocker = Path(self.tmp.name) / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        with mock.patch.object(un, "HOLDING_JSON_PATH", blocker / "holding.json"):
            self.assertEqual(self.save([published_story(100, "international")]), 0)


# ---------------------------------------------------------------- 分數帶入
class EnrichFlowThroughTests(unittest.TestCase):
    def enrich(self, items, articles):
        return un.enrich_stories(items, articles, TODAY, NOW)

    def test_scores_flow_into_published_format(self):
        intl_article = {
            "sourceIndex": 1, "sourceId": "state_dept",
            "sourceName": "U.S. Department of State", "region": "US",
            "category": "security", "continentHint": "North America",
            "title": "Candidate", "url": "https://www.state.gov/press/x",
            "description": "Description", "author": "",
            "publishedAt": "2026-12-28T06:00:00+08:00",
        }
        tw_article = {
            "sourceIndex": 2, "sourceId": "tw_ey", "sourceName": "行政院",
            "region": "TW", "category": "security", "continentHint": "Asia",
            "title": "候選", "url": "https://www.ey.gov.tw/Page/x",
            "description": "說明", "author": "",
            "publishedAt": "2026-12-28T06:00:00+08:00",
        }
        items = [model_item(intl_article, score=3, kind="direct"),
                 model_item(tw_article)]
        enriched, used = self.enrich(items, [intl_article, tw_article])
        self.assertEqual(len(enriched), 2)
        by_zone = {s["zone"]: s for s in enriched}
        self.assertEqual(by_zone["international"]["taiwanScore"], 3)
        self.assertIsNone(by_zone["taiwan"]["taiwanScore"])
        self.assertEqual(used, {1, 2})

    def test_template_story_score_is_none(self):
        article = {
            "sourceIndex": 1, "sourceId": "state_dept",
            "sourceName": "U.S. Department of State", "region": "US",
            "category": "security", "continentHint": "North America",
            "title": "Candidate", "url": "https://www.state.gov/press/x",
            "description": "Description", "author": "",
            "publishedAt": "2026-12-28T06:00:00+08:00",
        }
        template_item = un.template_story_item(article)
        enriched, _ = self.enrich([template_item], [article])
        self.assertEqual(len(enriched), 1)
        self.assertIsNone(enriched[0]["taiwanScore"])


# ------------------------------------------------------- 換選 v2：全列舉＋預檢
def make_story(*, sid, url, region, zone, continent, category_zh, score,
               kind, importance, tag):
    """發布格式稿件，欄位全可指定（洲別／分類／來源／分數／重要度）。"""
    if kind == "none":
        impact = {"kind": "none", "relevant": False,
                  "zh": "與台灣無直接傳導路徑", "en": "No direct path to Taiwan"}
    elif kind == "local":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        impact = {"kind": kind, "relevant": True,
                  "zh": "透過供應鏈傳導到台灣市場",
                  "en": "Transmitted to Taiwan through supply chains and markets"}
    return {
        "id": f"{TODAY}-{tag}",
        "sourceId": sid, "region": region, "zone": zone, "url": url,
        "continent": continent, "country": "",
        "category": {"zh": category_zh, "en": "Category"},
        "title": {"zh": f"標題{tag}", "en": f"Title {tag}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact,
        "importance": importance,
        "taiwanScore": score,
    }


INTL_URL_BASES = {
    "govuk": "https://www.gov.uk/government/news/",
    "nasa": "https://www.nasa.gov/news/",
    "state_dept": "https://www.state.gov/press/",
    "beehive": "https://www.beehive.govt.nz/releases/",
    "noaa": "https://www.noaa.gov/news/",
    "dol": "https://www.dol.gov/news/",
    "global_voices": "https://globalvoices.org/2026/12/26/",
}


def intl_story(num, *, sid, continent, category_zh, score, kind, importance):
    return make_story(
        sid=sid, url=f"{INTL_URL_BASES[sid]}x{num}", region="US",
        zone="international", continent=continent, category_zh=category_zh,
        score=score, kind=kind, importance=importance, tag=f"國{num}")


def case_a_edition():
    """run #113 型態：國際 5 則 0 分、備選池空。照重要度移出最低 3 則
    （state_dept/dol/beehive）會只剩亞洲＋歐洲 2 洲被擋；改移
    dol/beehive/noaa、保住唯一的北美稿（state_dept）才湊滿 3 洲。"""
    stories = [published_story(i, "taiwan") for i in range(7)]
    stories += [
        intl_story(1, sid="govuk", continent="Asia",
                   category_zh="安全與外交", score=2, kind="indirect", importance=3),
        intl_story(2, sid="nasa", continent="Europe",
                   category_zh="能源與物價", score=2, kind="indirect", importance=3),
        intl_story(3, sid="state_dept", continent="North America",
                   category_zh="金融與貿易", score=0, kind="none", importance=1),
        intl_story(4, sid="dol", continent="Asia",
                   category_zh="科技與供應鏈", score=0, kind="none", importance=2),
        intl_story(5, sid="beehive", continent="Europe",
                   category_zh="氣候與災害", score=0, kind="none", importance=3),
        intl_story(6, sid="noaa", continent="Asia",
                   category_zh="健康與社會", score=0, kind="none", importance=4),
        intl_story(7, sid="global_voices", continent="Europe",
                   category_zh="文化與生活", score=0, kind="none", importance=5),
    ]
    return stories


def run_reselect(stories, spares):
    """呼叫換選並擷取 stdout（驗搜尋摘要用）。"""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        result = un.reselect_for_impact(stories, spares, today_str=TODAY)
    return result, buffer.getvalue()


class ReselectionSearchTests(unittest.TestCase):
    def test_case_a_drop_choice_keeps_three_continents(self):
        stories = case_a_edition()
        # 原版只因 0 分過多被擋（洲別本來有 3 洲）。
        with self.assertRaises(un.ImpactCountError):
            un.validate_editorial_set(stories)
        result, out = run_reselect(stories, [])
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(swapped_in, [])
        # 勝出組合：移 dol／beehive／noaa（重要度次序），保住北美稿。
        self.assertEqual([s["sourceId"] for s in swapped_out],
                         ["dol", "beehive", "noaa"])
        self.assertIn("state_dept",
                      [s["sourceId"] for s in new_stories])
        # 前 5 組（含照重要度貪婪移法）都撞洲別門檻，第 6 組才過。
        self.assertIn("共試 6 組", out)
        intl = [s for s in new_stories
                if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 4)
        zero_n = sum(1 for s in intl if un.taiwan_relation_score(s) == 0)
        self.assertEqual(zero_n, 2)
        un.validate_editorial_set(new_stories)
        self.assertEqual(redesign_rules.publish_gate(new_stories), [])

    def test_case_b_no_combination_keeps_three_continents(self):
        # 唯一的歐洲稿（noaa）與已達上限的來源同名：保住它來源變 3 則
        # 被擋；移掉它又只剩 2 個洲。任何移法都過不了 → None，
        # 且輸入清單（含 id）與備選完全未被改動。
        stories = [published_story(i, "taiwan") for i in range(7)]
        stories += [
            intl_story(1, sid="noaa", continent="Asia",
                       category_zh="安全與外交", score=2, kind="indirect", importance=3),
            intl_story(2, sid="noaa", continent="Asia",
                       category_zh="能源與物價", score=2, kind="indirect", importance=3),
            intl_story(3, sid="noaa", continent="Europe",
                       category_zh="金融與貿易", score=0, kind="none", importance=1),
            intl_story(4, sid="state_dept", continent="North America",
                       category_zh="科技與供應鏈", score=0, kind="none", importance=2),
            intl_story(5, sid="dol", continent="Asia",
                       category_zh="氣候與災害", score=0, kind="none", importance=3),
            intl_story(6, sid="beehive", continent="Asia",
                       category_zh="健康與社會", score=0, kind="none", importance=4),
            intl_story(7, sid="govuk", continent="Asia",
                       category_zh="文化與生活", score=0, kind="none", importance=5),
        ]
        spares = []
        stories_before = copy.deepcopy(stories)
        spares_before = copy.deepcopy(spares)
        result, out = run_reselect(stories, spares)
        self.assertIsNone(result)
        self.assertIn("全部試完", out)
        self.assertEqual(stories, stories_before)
        self.assertEqual([s["id"] for s in stories],
                         [s["id"] for s in stories_before])
        self.assertEqual(spares, spares_before)

    def test_case_c_swap_two_drop_one_beats_full_swap(self):
        # 備選 3 則：全換（換 3）必帶入第 3 則備選（noaa），與國際區
        # 既有 2 則 noaa 撞來源上限；換 2 移 1（避開 noaa 備選）才過。
        stories = [published_story(i, "taiwan") for i in range(7)]
        stories += [
            intl_story(1, sid="noaa", continent="North America",
                       category_zh="安全與外交", score=2, kind="indirect", importance=3),
            intl_story(2, sid="noaa", continent="North America",
                       category_zh="能源與物價", score=2, kind="indirect", importance=3),
            intl_story(3, sid="dol", continent="North America",
                       category_zh="金融與貿易", score=0, kind="none", importance=3),
            intl_story(4, sid="beehive", continent="Oceania",
                       category_zh="科技與供應鏈", score=0, kind="none", importance=3),
            intl_story(5, sid="global_voices", continent="Global",
                       category_zh="氣候與災害", score=0, kind="none", importance=3),
            intl_story(6, sid="nasa", continent="North America",
                       category_zh="健康與社會", score=0, kind="none", importance=3),
            intl_story(7, sid="state_dept", continent="North America",
                       category_zh="文化與生活", score=0, kind="none", importance=3),
        ]
        spares = [
            intl_story(11, sid="govuk", continent="Europe",
                       category_zh="金融與貿易", score=3, kind="direct", importance=4),
            intl_story(12, sid="beehive", continent="Oceania",
                       category_zh="科技與供應鏈", score=2, kind="indirect", importance=4),
            intl_story(13, sid="noaa", continent="North America",
                       category_zh="氣候與災害", score=1, kind="indirect", importance=4),
        ]
        result, out = run_reselect(stories, spares)
        self.assertIsNotNone(result)
        new_stories, swapped_out, swapped_in = result
        self.assertEqual(len(swapped_in), 2)
        self.assertEqual(len(swapped_out), 3)
        self.assertEqual([s["sourceId"] for s in swapped_in],
                         ["govuk", "beehive"])
        # 全換的 10 組先全滅，第 11 組（換 2 移 1）勝出。
        self.assertIn("共試 11 組", out)
        intl = [s for s in new_stories
                if un.zone_of_story(s) == "international"]
        self.assertEqual(len(intl), 6)
        zero_n = sum(1 for s in intl if un.taiwan_relation_score(s) == 0)
        self.assertEqual(zero_n, 2)
        un.validate_editorial_set(new_stories)
        self.assertEqual(redesign_rules.publish_gate(new_stories), [])

    def test_case_d_deterministic(self):
        first, _ = run_reselect(case_a_edition(), [])
        second, _ = run_reselect(case_a_edition(), [])
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first[0], second[0])
        self.assertEqual([s["sourceId"] for s in first[1]],
                         [s["sourceId"] for s in second[1]])
        self.assertEqual([s["sourceId"] for s in first[2]],
                         [s["sourceId"] for s in second[2]])


if __name__ == "__main__":
    unittest.main()
