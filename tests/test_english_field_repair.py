"""英文欄位修補（2026-12-29 站主核准定版修法）離線測試。

背景：enrich 對 enTitle 的 fallback 不對稱（有值卻是中文時原樣
穿過）、寫稿正規化只查非空、publish_gate 不查 title.en 語言，
一格壞欄位能拖垮整版（2026-12-29 18:00 版 run #117）。修法放
在救援鏈之後、終驗之前：統一語言檢查 → 每版最多一次批次定向
修補 → 來源原文標題備援（僅標題）→ 捨棄該則；門檻不放寬。

驗收四案（定版修法明列）：
(1) 缺陷備選稿不得擋版——修補只看發布清單；備選被換入後的二次
    修補只走確定性路徑（allow_model_call=False），不新增呼叫。
(2) 修補呼叫失敗不得崩潰——走備援／捨棄，函式不丟例外。
(3) 捨棄後組版仍過——其餘照常通過終驗判準。
(4) 捨棄後組版不過——驗證照舊擋下（主流程保留上一版）。
另測：低於下限短路、缺陷 >3 則系統性異常不呼叫、數字核對
（竄改數字拒收、萬→完整數字接受）、未點名字段不得被覆寫、
修補回中文照樣拒收、main 接線（缺陷稿修補後照常出刊）。

全部離線：Gemini 以 mock urlopen 模擬，不連網。
"""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redesign_rules  # noqa: E402
import safeguards  # noqa: E402
import stockpile  # noqa: E402
import update_news as un  # noqa: E402

TODAY = dt.datetime.now(un.TZ_TPE).strftime("%Y-%m-%d")
NOW = dt.datetime.now(un.TZ_TPE)

CONCRETE_IMPACT = {
    "zh": "透過供應鏈傳導到台灣市場",
    "en": "Transmitted to Taiwan through supply chains and markets",
}
LOCAL_IMPACT = {"kind": "local", "relevant": True,
                "zh": "在地影響完整說明", "en": "Complete local impact"}

TW_INFO = {
    "tw_ey": "https://www.ey.gov.tw/Page/",
    "moea": "https://www.moea.gov.tw/Mns/news/",
    "mohw": "https://www.mohw.gov.tw/cp-",
    "moe": "https://www.moe.gov.tw/News/",
    "moa": "https://www.moa.gov.tw/news/",
    "mol": "https://www.mol.gov.tw/news/",
    "nstc": "https://www.nstc.gov.tw/news/",
}
INTL_INFO = {
    "govuk": ("https://www.gov.uk/government/news/", "GB", "Europe"),
    "eu_commission": ("https://ec.europa.eu/commission/presscorner/", "EU", "Europe"),
    "nasa": ("https://www.nasa.gov/news/", "US", "North America"),
    "beehive": ("https://www.beehive.govt.nz/releases/", "NZ", "Oceania"),
    "state_dept": ("https://www.state.gov/press/", "US", "North America"),
    "noaa": ("https://www.noaa.gov/news/", "US", "North America"),
    "dol": ("https://www.dol.gov/news/", "US", "North America"),
}


def pub_story(index, zone, *, sid, category_zh, score=None, kind="indirect",
              continent=None, en_title=None, zh_title=None):
    if zone == "taiwan":
        base = TW_INFO[sid]
        region = "TW"
        impact = dict(LOCAL_IMPACT)
        continent = continent or "Asia"
    else:
        base, region, hint = INTL_INFO[sid]
        impact = {"kind": kind, "relevant": True, **CONCRETE_IMPACT}
        continent = continent or hint
    story = {
        "id": f"{TODAY}-{index}",
        "sourceIndex": index,
        "sourceId": sid,
        "region": region,
        "zone": zone,
        "url": f"{base}{index}",
        "continent": continent,
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": {"zh": category_zh, "en": "Category"},
        "title": {"zh": zh_title or f"中文標題{index}",
                  "en": en_title if en_title is not None else f"English Title {index}"},
        "summary": {"zh": f"中文摘要{index}", "en": f"English summary {index}"},
        "content": {"zh": f"中文內文{index}。第二段內容。",
                    "en": f"English body text for story {index}."},
        "impact": impact,
        "importance": 3,
        "taiwanScore": score if zone == "international" else None,
        "source": {"id": sid, "name": f"Name {sid}", "en": f"Name {sid}",
                   "url": f"{base}{index}"},
        "degraded": False,
        "fromStockpile": False,
    }
    return story


def make_set(tw_n=5, intl_n=5):
    tw_specs = [
        ("tw_ey", "安全與外交"), ("moea", "能源與物價"),
        ("mohw", "健康與社會"), ("moe", "文化與生活"),
        ("moa", "氣候與災害"),
    ]
    intl_specs = [
        ("govuk", "安全與外交", 2, "indirect"),
        ("eu_commission", "金融與貿易", 3, "direct"),
        ("nasa", "科技與供應鏈", 1, "indirect"),
        ("beehive", "金融與貿易", 2, "indirect"),
        ("state_dept", "健康與社會", 2, "direct"),
    ]
    stories = []
    for i, (sid, cat) in enumerate(tw_specs[:tw_n], 1):
        stories.append(pub_story(i, "taiwan", sid=sid, category_zh=cat))
    for j, (sid, cat, score, kind) in enumerate(intl_specs[:intl_n], 11):
        stories.append(pub_story(j, "international", sid=sid,
                                 category_zh=cat, score=score, kind=kind))
    return stories


def source_titles_for(stories, overrides=None):
    titles = {s["sourceIndex"]: f"Original Feed Title {s['sourceIndex']}"
              for s in stories}
    if overrides:
        titles.update(overrides)
    return titles


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def gemini_repairs_response(repairs):
    body = {"repairs": repairs}
    return {"candidates": [{"content": {"parts": [
        {"text": json.dumps(body, ensure_ascii=False)}]}}]}


def run_repair(stories, source_titles, *, urlopen_side=None,
               allow_model_call=True):
    """跑 repair_english_fields；urlopen_side=None 表示不得呼叫網路。"""
    if urlopen_side is None:
        def urlopen_side(request, timeout=45):  # noqa: ARG001
            raise AssertionError("不應呼叫網路")
    calls_before = un.GEMINI_STATS["calls"]
    with (
        mock.patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
        mock.patch.object(un, "discover_model_v1beta",
                          return_value="model-a"),
        mock.patch.object(un, "DISCOVERED_MODELS", ["model-a", "model-b"]),
        mock.patch.object(un.urllib.request, "urlopen",
                          side_effect=urlopen_side) as urlopen_mock,
        contextlib.redirect_stdout(io.StringIO()) as out,
    ):
        result, stats = un.repair_english_fields(
            stories, source_titles, today_str=TODAY,
            allow_model_call=allow_model_call)
    return result, stats, urlopen_mock, \
        un.GEMINI_STATS["calls"] - calls_before, out.getvalue()


def assert_gates_pass(testcase, stories):
    un.validate_editorial_set(stories, allow_degraded=False)
    testcase.assertEqual(redesign_rules.publish_gate(stories), [])


class DefectPredicateTests(unittest.TestCase):
    def test_predicate(self):
        self.assertIsNone(un._english_field_defect("NASA Announces Mission"))
        self.assertEqual(un._english_field_defect(""), "empty")
        self.assertEqual(un._english_field_defect("   "), "empty")
        self.assertEqual(un._english_field_defect("這是中文標題沒有英文"), "chinese")
        self.assertEqual(un._english_field_defect("NASA Announces New Mission 計畫"), "mixed")
        self.assertEqual(un._english_field_defect("2027 101"), "no_english")

    def test_numerals_match(self):
        self.assertTrue(un._numerals_match(
            "經濟成長率13.28%創48年新高",
            "Economic growth reaches 13.28 percent, a 48-year high"))
        self.assertFalse(un._numerals_match(
            "經濟成長率13.28%創48年新高", "Growth hits 9.99% this year"))
        self.assertTrue(un._numerals_match(
            "45.8萬戶家庭受影響", "458,000 households affected"))
        self.assertFalse(un._numerals_match(
            "45.8萬戶家庭受影響", "45.8 thousand households affected"))
        self.assertTrue(un._numerals_match(
            "預算15億元", "Budget of 1.5 billion dollars"))
        self.assertTrue(un._numerals_match(
            "中文內文沒有大數字", "English body without big numbers"))

    def test_source_title_fallback(self):
        self.assertEqual(
            un._source_title_fallback(
                "Ministers Announce New Flood Defences - GOV.UK", "GOV.UK"),
            "Ministers Announce New Flood Defences")
        self.assertEqual(
            un._source_title_fallback("Plain English Title", "GOV.UK"),
            "Plain English Title")
        self.assertIsNone(un._source_title_fallback("這是中文標題", "GOV.UK"))
        self.assertIsNone(un._source_title_fallback("", "GOV.UK"))


class RepairFunctionTests(unittest.TestCase):
    def test_no_defects_no_call(self):
        stories = make_set()
        result, stats, _m, calls, _log = run_repair(
            stories, source_titles_for(stories))
        self.assertEqual(stats["defective"], 0)
        self.assertEqual(stats["model_calls"], 0)
        self.assertEqual(calls, 0)
        self.assertEqual([s["id"] for s in result],
                         [s["id"] for s in stories])
        assert_gates_pass(self, result)

    def test_model_repair_fixes_title(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "nasa")
        target["title"]["en"] = "美國太空總署宣布新任務計畫"
        repairs = [{"id": target["id"],
                    "enTitle": "NASA Announces New Mission Plan"}]
        result, stats, _m, calls, log = run_repair(
            stories, source_titles_for(stories),
            urlopen_side=lambda request, timeout=45:
                FakeResponse(gemini_repairs_response(repairs)))
        fixed = next(s for s in result if s["sourceId"] == "nasa")
        self.assertEqual(fixed["title"]["en"], "NASA Announces New Mission Plan")
        self.assertEqual(stats["repaired"], 1)
        self.assertEqual(stats["dropped"], 0)
        self.assertEqual(stats["model_calls"], 1)
        self.assertEqual(calls, 1)
        self.assertIn("欄位修補統計", log)
        assert_gates_pass(self, result)
        # 輸入不得被修改（回傳深拷貝）。
        self.assertEqual(target["title"]["en"], "美國太空總署宣布新任務計畫")

    def test_unrequested_field_not_overwritten(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "nasa")
        target["title"]["en"] = "美國太空總署宣布新任務計畫"
        original_summary = target["summary"]["en"]
        repairs = [{"id": target["id"],
                    "enTitle": "NASA Announces New Mission Plan",
                    "enSummary": "Model tried to overwrite this summary"}]
        result, stats, _m, _c, _log = run_repair(
            stories, source_titles_for(stories),
            urlopen_side=lambda request, timeout=45:
                FakeResponse(gemini_repairs_response(repairs)))
        fixed = next(s for s in result if s["sourceId"] == "nasa")
        self.assertEqual(fixed["summary"]["en"], original_summary)
        self.assertEqual(stats["repaired"], 1)

    def test_repair_returning_chinese_rejected_then_fallback(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "govuk")
        target["title"]["en"] = "英國政府宣布新政策措施"
        titles = source_titles_for(
            stories, {target["sourceIndex"]:
                      "Ministers Announce New Policy Measures - GOV.UK"})
        target["source"]["en"] = "GOV.UK"
        repairs = [{"id": target["id"], "enTitle": "英國政府宣布新政策"}]
        result, stats, _m, _c, _log = run_repair(
            stories, titles,
            urlopen_side=lambda request, timeout=45:
                FakeResponse(gemini_repairs_response(repairs)))
        fixed = next(s for s in result if s["sourceId"] == "govuk")
        self.assertEqual(fixed["title"]["en"],
                         "Ministers Announce New Policy Measures")
        self.assertEqual(stats["fallback"], 1)
        self.assertEqual(stats["repaired"], 0)

    def test_numeral_mismatch_rejected(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "moea")
        target["title"]["zh"] = "經濟成長率13.28%創48年新高"
        target["title"]["en"] = "經濟成長率創新高紀錄"
        titles = source_titles_for(
            stories, {target["sourceIndex"]: "經濟部中文標題"})
        repairs = [{"id": target["id"],
                    "enTitle": "Growth Hits 9.99 Percent This Year"}]
        result, stats, _m, _c, _log = run_repair(
            stories, titles,
            urlopen_side=lambda request, timeout=45:
                FakeResponse(gemini_repairs_response(repairs)))
        # 數字竄改 → 拒收；來源備援也是中文 → 捨棄該則。
        self.assertNotIn(target["id"], [s["id"] for s in result])
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(stats["repaired"], 0)

    # 驗收 (2)：修補呼叫失敗不崩潰，走備援。
    def test_call_failure_falls_back_without_crash(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "govuk")
        target["title"]["en"] = "英國政府宣布新政策措施"
        target["source"]["en"] = "GOV.UK"
        titles = source_titles_for(
            stories, {target["sourceIndex"]:
                      "Ministers Announce New Policy Measures - GOV.UK"})

        def boom(request, timeout=45):  # noqa: ARG001
            raise urllib.error.URLError("network down")

        result, stats, _m, _c, _log = run_repair(
            stories, titles, urlopen_side=boom)
        fixed = next(s for s in result if s["sourceId"] == "govuk")
        self.assertEqual(fixed["title"]["en"],
                         "Ministers Announce New Policy Measures")
        self.assertEqual(stats["fallback"], 1)
        self.assertEqual(stats["dropped"], 0)

    # 驗收 (3)：捨棄後組版仍過。
    def test_drop_then_composition_passes(self):
        stories = make_set()
        target = next(s for s in stories if s["sourceId"] == "beehive")
        target["title"]["en"] = "紐西蘭政府宣布新措施政策"
        target["summary"]["en"] = "這是中文摘要完全沒有英文"
        titles = source_titles_for(
            stories, {target["sourceIndex"]: "紐西蘭中文標題"})

        def boom(request, timeout=45):  # noqa: ARG001
            raise urllib.error.URLError("network down")

        result, stats, _m, _c, _log = run_repair(
            stories, titles, urlopen_side=boom)
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(len(result), 9)
        assert_gates_pass(self, result)

    # 驗收 (4)：捨棄後組版不過，驗證照舊擋下。
    def test_drop_then_composition_fails(self):
        stories = make_set(tw_n=4, intl_n=4)
        target = next(s for s in stories if s["sourceId"] == "moe")
        target["title"]["en"] = "教育部宣布新措施政策"
        titles = source_titles_for(
            stories, {target["sourceIndex"]: "教育部中文標題"})

        def boom(request, timeout=45):  # noqa: ARG001
            raise urllib.error.URLError("network down")

        result, stats, _m, _c, _log = run_repair(
            stories, titles, urlopen_side=boom)
        self.assertEqual(stats["dropped"], 1)
        with self.assertRaises(RuntimeError):
            un.validate_editorial_set(result, allow_degraded=False)
        self.assertNotEqual(redesign_rules.publish_gate(result), [])

    # 驗收 (1)：備選不在發布清單就不受影響；換入後的確定性修補不呼叫。
    def test_spare_outside_list_untouched_and_deterministic_pass(self):
        stories = make_set()
        spare = pub_story(99, "international", sid="nasa",
                          category_zh="科技與供應鏈", score=2,
                          en_title="美國太空總署備選稿標題")
        result, stats, _m, calls, _log = run_repair(
            stories, source_titles_for(stories))
        self.assertEqual(stats["defective"], 0)
        self.assertEqual(calls, 0)
        self.assertEqual(spare["title"]["en"], "美國太空總署備選稿標題")
        # 備選被換入後：allow_model_call=False → 只走確定性備援。
        adopted = stories + [spare]
        titles = source_titles_for(adopted)
        result2, stats2, _m2, calls2, _log2 = run_repair(
            adopted, titles, allow_model_call=False)
        self.assertEqual(calls2, 0)
        self.assertEqual(stats2["model_calls"], 0)
        fixed = next(s for s in result2 if s["id"] == spare["id"])
        self.assertEqual(fixed["title"]["en"], "Original Feed Title 99")

    def test_below_floor_short_circuit(self):
        stories = make_set(tw_n=3, intl_n=5)
        target = stories[0]
        target["title"]["en"] = "行政院宣布新措施政策"
        result, stats, _m, calls, _log = run_repair(
            stories, source_titles_for(stories))
        self.assertEqual(stats["skipped"], "below_floor")
        self.assertEqual(calls, 0)
        self.assertEqual(len(result), 8)
        self.assertEqual(result[0]["title"]["en"], "行政院宣布新措施政策")

    def test_systemic_defects_no_call(self):
        stories = make_set()
        victims = [s for s in stories
                   if s["sourceId"] in ("tw_ey", "moea", "govuk", "nasa")]
        for s in victims:
            s["title"]["en"] = "這是中文標題缺陷需要修補處理"
        titles = source_titles_for(stories)
        for s in victims:
            titles[s["sourceIndex"]] = "來源中文標題"
        result, stats, _m, calls, log = run_repair(stories, titles)
        self.assertTrue(stats["systemic"])
        self.assertEqual(stats["model_calls"], 0)
        self.assertEqual(calls, 0)
        self.assertEqual(stats["dropped"], 4)
        self.assertIn("系統性異常", log)


# ------------------------------------------------------------ main 接線
def cand(index, sid, category, continent=None):
    if sid in INTL_INFO:
        base, region, hint = INTL_INFO[sid]
    else:
        base = TW_INFO[sid]
        region, hint = "TW", "Asia"
    return {
        "sourceIndex": index,
        "sourceId": sid,
        "sourceName": f"Name {sid}",
        "category": category,
        "region": region,
        "continentHint": continent or hint,
        "title": f"Candidate {index}",
        "url": f"{base}{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-29T06:00:00+08:00",
    }


def model_item(article, *, score, kind, en_title=None, zh_title=None):
    zone = un._derived_zone(article)
    if kind == "local":
        impact = dict(LOCAL_IMPACT)
    elif kind == "none":
        impact = {"kind": "none", "relevant": False,
                  "zh": "與台灣無直接傳導路徑", "en": "No direct path to Taiwan"}
    else:
        impact = {"kind": kind, "relevant": True, **CONCRETE_IMPACT}
    return {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": 3,
        "taiwanScore": score,
        "impact": impact,
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": article["category"],
        "title": zh_title if zh_title is not None
                 else f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": en_title if en_title is not None
                   else f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }


class MainWiringTests(unittest.TestCase):
    def run_main(self, *, articles, generated, repair_urlopen):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(
            safeguards, "kill_switch_on", return_value=False))
        stack.enter_context(mock.patch.object(
            un, "collect_diverse_articles", return_value=articles))
        stack.enter_context(mock.patch.object(
            un, "call_model", return_value=generated))
        stack.enter_context(mock.patch.object(
            un, "template_fill_items", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_load_stockpile", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_load_history_stories", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_stockpile_injection", return_value=([], [])))
        stack.enter_context(mock.patch.object(
            un, "load_holding_candidates", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "save_to_holding", return_value=0))
        stack.enter_context(mock.patch.object(
            un, "consume_holding", return_value=None))
        writes = []

        def fake_write(path, payload):
            writes.append((str(path), payload))

        stack.enter_context(mock.patch.object(
            un, "atomic_write_json", side_effect=fake_write))
        stack.enter_context(mock.patch.object(
            un, "_DATA_DIR_OVERRIDE", "/tmp/en-repair-test"))
        stack.enter_context(mock.patch.object(
            stockpile, "mark_used",
            side_effect=lambda entries, *a, **k: entries))
        stack.enter_context(mock.patch.object(
            stockpile, "deposit",
            side_effect=lambda entries, dep, *a, **k: (entries, 0)))
        stack.enter_context(mock.patch.object(
            stockpile, "purge_expired",
            side_effect=lambda entries, *a, **k: entries))
        stack.enter_context(mock.patch.object(
            un, "supplement_international", return_value=[]))
        stack.enter_context(mock.patch.dict(
            os.environ, {"GEMINI_API_KEY": "fake-key"}))
        stack.enter_context(mock.patch.object(
            un, "discover_model_v1beta", return_value="model-a"))
        stack.enter_context(mock.patch.object(
            un, "DISCOVERED_MODELS", ["model-a", "model-b"]))
        stack.enter_context(mock.patch.object(
            un.urllib.request, "urlopen", side_effect=repair_urlopen))
        out = io.StringIO()
        with stack, contextlib.redirect_stdout(out):
            rc = un.main()
        news_payload = next(
            (p for path, p in writes if path == str(un.NEWS_JSON_PATH)), None)
        return rc, out.getvalue(), news_payload

    def test_main_repairs_defective_title_and_publishes(self):
        tw_articles = [
            cand(i, sid, cat) for i, (sid, cat) in enumerate([
                ("tw_ey", "security"), ("moea", "energy"),
                ("mohw", "health"), ("moe", "culture"), ("moa", "climate"),
                ("mol", "finance"), ("nstc", "tech")], 0)
        ]
        intl_articles = [
            cand(100 + j, sid, cat) for j, (sid, cat) in enumerate([
                ("govuk", "security"), ("eu_commission", "finance"),
                ("nasa", "tech"), ("beehive", "health"),
                ("state_dept", "energy"), ("noaa", "climate"),
                ("dol", "culture")], 0)
        ]
        articles = tw_articles + intl_articles
        stories = [model_item(a, score=0, kind="local") for a in tw_articles]
        specs = [(2, "indirect"), (3, "direct"), (1, "indirect"),
                 (2, "indirect"), (2, "direct"), (2, "indirect"),
                 (0, "none")]
        for article, (score, kind) in zip(intl_articles, specs):
            is_nasa = article["sourceId"] == "nasa"
            stories.append(model_item(
                article, score=score, kind=kind,
                en_title="美國太空總署宣布新任務計畫" if is_nasa else None,
                zh_title="太空總署宣布新任務計畫" if is_nasa else None))
        generated = {
            "stories": stories,
            "spares": [],
            "hook": "本版重點",
            "taiwanImpact": {k: "【間接影響】測試文字，透過供應鏈傳導到台灣，後續持續觀察發展。"
                             for k in ("security", "energy", "finance",
                                       "tech", "conclusion")},
            "taiwanImpactEn": {k: "[Indirect impact] Test text transmitted to Taiwan through supply chains."
                               for k in ("security", "energy", "finance",
                                         "tech", "conclusion")},
        }

        def repair_urlopen(request, timeout=45):  # noqa: ARG001
            prompt = json.loads(request.data.decode("utf-8"))
            inner = json.loads(prompt["contents"][0]["parts"][0]["text"])
            item = inner["items"][0]
            return FakeResponse(gemini_repairs_response(
                [{"id": item["id"], "enTitle": "NASA Announces New Mission Plan"}]))

        rc, log, payload = self.run_main(
            articles=articles, generated=generated,
            repair_urlopen=repair_urlopen)
        self.assertEqual(rc, 0, log)
        self.assertIn("欄位修補統計", log)
        self.assertIsNotNone(payload)
        nasa = next(s for s in payload["newsList"]
                    if s["sourceId"] == "nasa")
        self.assertEqual(nasa["title"]["en"], "NASA Announces New Mission Plan")


if __name__ == "__main__":
    unittest.main()
