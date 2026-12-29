"""定點補稿（2026-12-29 修法 2(a)）離線測試。

情境：國際批次 0 分過半、備選池也全 0 分時，reselect_for_impact 無米
下鍋。定點補稿在 reselect 回傳 None 後，用未用過的國際候選向 Gemini
多打一輪、只收 taiwanScore ≥1 的新稿，補進備選池重跑一次 reselect。

全部離線：Gemini 以 mock urlopen／mock supplement 模擬，不連網。
main() 流程測試以 mock 取代抓取、寫稿、庫存與檔案寫入，只保留真實的
enrich_stories／validate_editorial_set／publish_gate／reselect_for_impact
在跑，驗證接線行為本身。
"""
import contextlib
import datetime as dt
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
TOPICS = list(un.TOPIC_LABELS)

TW_SOURCES = [
    ("tw_ey", "https://www.ey.gov.tw/Page/"),
    ("moea", "https://www.moea.gov.tw/Mns/news/"),
    ("mohw", "https://www.mohw.gov.tw/cp-"),
    ("moe", "https://www.moe.gov.tw/News/"),
    ("moa", "https://www.moa.gov.tw/news/"),
    ("mol", "https://www.mol.gov.tw/news/"),
    ("nstc", "https://www.nstc.gov.tw/news/"),
]
INTL_SOURCE_INFO = {
    "govuk": ("https://www.gov.uk/government/news/", "GB", "Europe"),
    "eu_commission": ("https://ec.europa.eu/commission/presscorner/", "EU", "Europe"),
    "nasa": ("https://www.nasa.gov/news/", "US", "North America"),
    "state_dept": ("https://www.state.gov/press/", "US", "North America"),
    "beehive": ("https://www.beehive.govt.nz/releases/", "NZ", "Oceania"),
    "noaa": ("https://www.noaa.gov/news/", "US", "North America"),
    "dol": ("https://www.dol.gov/news/", "US", "North America"),
    "global_voices": ("https://globalvoices.org/2026/12/29/", "GLOBAL", "Global"),
}


def cand(index, sid, category, continent=None):
    if sid in INTL_SOURCE_INFO:
        base, region, hint = INTL_SOURCE_INFO[sid]
    else:
        base = dict(TW_SOURCES)[sid]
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


def tw_candidates():
    return [cand(i, sid, TOPICS[i % len(TOPICS)])
            for i, (sid, _base) in enumerate(TW_SOURCES)]


def model_item(article, *, score, kind, importance=3, category=None):
    zone = un._derived_zone(article)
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
    return {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": importance,
        "taiwanScore": score,
        "impact": impact,
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": category or article["category"],
        "title": f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }


def tw_items(articles):
    return [model_item(a, score=0, kind="local", importance=3)
            for a in articles]


def generated_payload(stories, spares):
    return {
        "stories": stories,
        "spares": spares,
        "hook": "本版重點",
        "taiwanImpact": {k: "【間接影響】測試文字，透過供應鏈傳導到台灣，後續持續觀察發展。"
                         for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test text transmitted to Taiwan through supply chains."
                           for k in ("security", "energy", "finance", "tech", "conclusion")},
    }


def normalized_for(article, **kwargs):
    result = un._normalized_model_story(
        model_item(article, **kwargs), article, "international")
    assert result is not None, f"fixture 正規化失敗：{article['sourceId']}"
    return result


# ---------------------------------------------------------------- 函式層
class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def gemini_response(stories):
    body = {"stories": stories}
    return {"candidates": [{"content": {"parts": [
        {"text": json.dumps(body, ensure_ascii=False)}]}}]}


class SupplementFunctionTests(unittest.TestCase):
    def setUp(self):
        self.candidates = [
            cand(200, "noaa", "security"),
            cand(201, "dol", "energy"),
            cand(202, "beehive", "finance"),
        ]

    def run_supplement(self, urlopen_side, *, want=2, target=None, env_key=True):
        calls_before = un.GEMINI_STATS["calls"]
        env = {"GEMINI_API_KEY": "fake-key"} if env_key else {}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(un, "discover_model_v1beta", return_value="model-a"),
            mock.patch.object(un, "DISCOVERED_MODELS",
                              ["model-a", "model-b", "model-c"]),
            mock.patch.object(un.urllib.request, "urlopen",
                              side_effect=urlopen_side) as urlopen_mock,
        ):
            if not env_key:
                with mock.patch.dict(os.environ, {}, clear=True):
                    result = un.supplement_international(
                        self.candidates, today_str=TODAY, want=want,
                        target_continents=target or [])
            else:
                result = un.supplement_international(
                    self.candidates, today_str=TODAY, want=want,
                    target_continents=target or [])
        return result, urlopen_mock, un.GEMINI_STATS["calls"] - calls_before

    def test_returns_only_ge1_normalized(self):
        stories = [
            model_item(self.candidates[0], score=2, kind="indirect"),
            model_item(self.candidates[1], score=0, kind="none"),
            model_item(self.candidates[2], score=3, kind="direct"),
            # 不在候選清單裡的 sourceIndex：應被略過。
            model_item(cand(999, "nasa", "tech"), score=3, kind="direct"),
        ]
        result, _mock, calls = self.run_supplement(
            lambda request, timeout=45: FakeResponse(gemini_response(stories)))
        self.assertEqual(calls, 1)
        self.assertEqual([s["sourceIndex"] for s in result], [200, 202])
        self.assertTrue(all(
            (un.taiwan_relation_score(s) or 0) >= 1 for s in result))

    def test_empty_stories_is_legal(self):
        result, _mock, calls = self.run_supplement(
            lambda request, timeout=45: FakeResponse(gemini_response([])))
        self.assertEqual(result, [])
        self.assertEqual(calls, 1)

    def test_payload_contract(self):
        captured = {}

        def fake_urlopen(request, timeout=45):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse(gemini_response([]))

        self.run_supplement(fake_urlopen, want=2, target=["Oceania"])
        self.assertIn("/models/model-a:generateContent", captured["url"])
        prompt = json.loads(captured["body"]["contents"][0]["parts"][0]["text"])
        self.assertEqual(prompt["zone"], "international")
        self.assertEqual(
            [a["sourceIndex"] for a in prompt["articles"]], [200, 201, 202])
        self.assertTrue(all(
            a["derivedZone"] == "international" for a in prompt["articles"]))
        self.assertIn("最多 2 則", prompt["instructions"])
        schema = captured["body"]["generationConfig"]["responseSchema"]
        self.assertEqual(schema["required"], ["stories"])
        self.assertNotIn("hook", schema["properties"])
        self.assertNotIn("minItems", json.dumps(schema))

    def test_http_404_all_models_returns_empty(self):
        def always_404(request, timeout=45):
            raise urllib.error.HTTPError(
                request.full_url, 404, "not found", None, None)

        result, _mock, calls = self.run_supplement(always_404)
        self.assertEqual(result, [])
        self.assertEqual(calls, 3)  # 最多 3 次 HTTP 嘗試

    def test_no_api_key_returns_empty_without_http(self):
        result, urlopen_mock, calls = self.run_supplement(
            lambda request, timeout=45: FakeResponse(gemini_response([])),
            env_key=False)
        self.assertEqual(result, [])
        self.assertEqual(calls, 0)
        urlopen_mock.assert_not_called()

    def test_bad_json_then_next_model_succeeds(self):
        good = gemini_response(
            [model_item(self.candidates[0], score=2, kind="indirect")])
        bad = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        responses = [FakeResponse(bad), FakeResponse(good)]
        result, _mock, calls = self.run_supplement(
            lambda request, timeout=45: responses.pop(0))
        self.assertEqual(calls, 2)
        self.assertEqual([s["sourceIndex"] for s in result], [200])


# ---------------------------------------------------------------- main 接線
class MainFlowTests(unittest.TestCase):
    def run_main(self, *, articles, generated, supplement_side=None,
                 use_real_supplement=False, extra_patches=()):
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
        save_mock = stack.enter_context(mock.patch.object(
            un, "save_to_holding", return_value=0))
        stack.enter_context(mock.patch.object(
            un, "consume_holding", return_value=None))
        stack.enter_context(mock.patch.object(
            un, "atomic_write_json", return_value=None))
        stack.enter_context(mock.patch.object(
            un, "_DATA_DIR_OVERRIDE", "/tmp/supplement-test"))
        stack.enter_context(mock.patch.object(
            stockpile, "mark_used",
            side_effect=lambda entries, *a, **k: entries))
        stack.enter_context(mock.patch.object(
            stockpile, "deposit",
            side_effect=lambda entries, dep, *a, **k: (entries, 0)))
        stack.enter_context(mock.patch.object(
            stockpile, "purge_expired",
            side_effect=lambda entries, *a, **k: entries))
        reselect_spy = stack.enter_context(mock.patch.object(
            un, "reselect_for_impact", wraps=un.reselect_for_impact))
        supp_mock = None
        if not use_real_supplement:
            supp_mock = stack.enter_context(mock.patch.object(
                un, "supplement_international", side_effect=supplement_side))
        for patcher in extra_patches:
            stack.enter_context(patcher)
        with stack:
            rc = un.main()
        return rc, supp_mock, reselect_spy, save_mock

    # ---- 案例 A 共用 fixture：國際 6 則（0 分 5＋分數 2 一則），備選空。
    def case_a_articles(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "nasa", "health"),
            cand(101, "govuk", "security"),
            cand(102, "eu_commission", "energy"),
            cand(103, "beehive", "finance"),
            cand(104, "global_voices", "tech"),
            cand(105, "dol", "climate"),
        ]
        intl_unused = [
            cand(106, "noaa", "security"),
            cand(107, "beehive", "energy"),
            cand(108, "state_dept", "finance"),
        ]
        return tw, intl_selected, intl_unused

    def case_a_generated(self, intl_selected):
        stories = tw_items(tw_candidates())
        specs = [(2, "indirect", 3), (0, "none", 1), (0, "none", 2),
                 (0, "none", 3), (0, "none", 4), (0, "none", 5)]
        for article, (score, kind, imp) in zip(intl_selected, specs):
            stories.append(model_item(
                article, score=score, kind=kind, importance=imp))
        return generated_payload(stories, [])

    def test_case_a_supplement_rescues_edition(self):
        tw, intl_selected, intl_unused = self.case_a_articles()
        articles = tw + intl_selected + intl_unused

        def fake_supplement(articles_unused, *, today_str, want,
                            target_continents):
            # 呼叫端已鎖定缺洲別 Oceania：只會送 beehive 候選進來。
            return [normalized_for(a, score=2, kind="indirect", importance=3)
                    for a in articles_unused]

        rc, supp, reselect_spy, _save = self.run_main(
            articles=articles,
            generated=self.case_a_generated(intl_selected),
            supplement_side=fake_supplement)
        self.assertEqual(rc, 0)  # 救回出刊
        supp.assert_called_once()
        call_kwargs = supp.call_args
        sent = call_kwargs.args[0]
        self.assertEqual([a["sourceIndex"] for a in sent], [107])
        self.assertEqual(call_kwargs.kwargs["target_continents"], ["Oceania"])
        self.assertEqual(call_kwargs.kwargs["want"], 3)
        self.assertEqual(reselect_spy.call_count, 2)  # 原換選＋補稿後重跑

    def test_case_b_supplement_empty_keeps_previous(self):
        tw, intl_selected, intl_unused = self.case_a_articles()
        articles = tw + intl_selected + intl_unused
        rc, supp, reselect_spy, save_mock = self.run_main(
            articles=articles,
            generated=self.case_a_generated(intl_selected),
            supplement_side=lambda *a, **k: [])
        self.assertEqual(rc, 1)  # 保留上一版
        supp.assert_called_once()  # 補稿只打一輪
        self.assertEqual(reselect_spy.call_count, 1)  # 沒料可重跑換選
        save_mock.assert_called()  # 被擋稿件進暫存區

    def test_case_c_missing_continent_targeting(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "govuk", "security"),
            cand(101, "nasa", "finance"),
            cand(102, "state_dept", "tech"),
            cand(103, "beehive", "climate"),
            cand(104, "dol", "health"),
        ]
        intl_unused = [
            cand(110, "noaa", "security"),
            cand(111, "global_voices", "energy", continent="Asia"),
            cand(112, "beehive", "finance"),
        ]
        articles = tw + intl_selected + intl_unused
        stories = tw_items(tw)
        # 1 則有分數（govuk／歐洲）＋4 則 0 分：validate 以 0 分過多擋下，
        # reselect 純移出 2 則後國際僅剩 3 則 <4 → 回傳 None，觸發補稿。
        specs = [(2, "indirect", 3), (0, "none", 1), (0, "none", 2),
                 (0, "none", 3), (0, "none", 4)]
        for article, (score, kind, imp) in zip(intl_selected, specs):
            stories.append(model_item(
                article, score=score, kind=kind, importance=imp))
        rc, supp, _spy, _save = self.run_main(
            articles=articles,
            generated=generated_payload(stories, []),
            supplement_side=lambda *a, **k: [])
        self.assertEqual(rc, 1)
        supp.assert_called_once()
        sent = supp.call_args.args[0]
        # 已涵蓋 {Asia, Europe}；未用候選只有北美與大洋洲屬缺洲別，
        # Asia 候選（111）不得送進補稿。
        self.assertEqual([a["sourceIndex"] for a in sent], [110, 112])
        self.assertEqual(supp.call_args.kwargs["target_continents"],
                         ["North America", "Oceania"])

    def test_case_d_supplement_http_failure_keeps_previous(self):
        tw, intl_selected, intl_unused = self.case_a_articles()
        articles = tw + intl_selected + intl_unused

        def always_404(request, timeout=45):
            raise urllib.error.HTTPError(
                request.full_url, 404, "not found", None, None)

        extra = (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            mock.patch.object(un, "discover_model_v1beta",
                              return_value="model-a"),
            mock.patch.object(un, "DISCOVERED_MODELS",
                              ["model-a", "model-b", "model-c"]),
            mock.patch.object(un.urllib.request, "urlopen",
                              side_effect=always_404),
        )
        rc, _supp, _spy, _save = self.run_main(
            articles=articles,
            generated=self.case_a_generated(intl_selected),
            use_real_supplement=True, extra_patches=extra)
        self.assertEqual(rc, 1)  # 不爆例外、保留上一版
        self.assertEqual(un.GEMINI_STATS["calls"], 3)  # 補稿 3 次嘗試

    def test_case_e1_reselect_success_never_supplements(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "govuk", "security"),
            cand(101, "eu_commission", "energy"),
            cand(102, "beehive", "finance"),
            cand(103, "global_voices", "tech"),
            cand(104, "nasa", "health"),
            cand(105, "state_dept", "climate"),
            cand(106, "dol", "culture"),
        ]
        spare_articles = [
            cand(107, "noaa", "security"),
            cand(108, "govuk", "energy"),
        ]
        articles = tw + intl_selected + spare_articles
        stories = tw_items(tw)
        specs = [(0, "none", 1), (0, "none", 2), (0, "none", 3),
                 (0, "none", 4), (2, "indirect", 3), (2, "indirect", 3),
                 (3, "direct", 3)]
        for article, (score, kind, imp) in zip(intl_selected, specs):
            stories.append(model_item(
                article, score=score, kind=kind, importance=imp))
        spares = [model_item(spare_articles[0], score=2, kind="indirect",
                             importance=4),
                  model_item(spare_articles[1], score=2, kind="indirect",
                             importance=4)]
        rc, supp, reselect_spy, _save = self.run_main(
            articles=articles,
            generated=generated_payload(stories, spares),
            supplement_side=lambda *a, **k: [])
        self.assertEqual(rc, 0)
        supp.assert_not_called()
        self.assertEqual(reselect_spy.call_count, 1)

    def test_case_e2_supplement_at_most_once(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "govuk", "security"),
            cand(101, "eu_commission", "energy"),
            cand(102, "beehive", "finance"),
            cand(103, "global_voices", "tech"),
            cand(104, "dol", "climate"),
        ]
        intl_unused = [
            cand(105, "noaa", "security"),
            cand(106, "state_dept", "energy"),
            cand(107, "beehive", "finance"),
        ]
        articles = tw + intl_selected + intl_unused
        stories = tw_items(tw)
        for j, article in enumerate(intl_selected):
            stories.append(model_item(
                article, score=0, kind="none", importance=j + 1))

        def fake_supplement(articles_unused, *, today_str, want,
                            target_continents):
            return [normalized_for(articles_unused[0], score=2,
                                   kind="indirect", importance=4)]

        rc, supp, reselect_spy, _save = self.run_main(
            articles=articles,
            generated=generated_payload(stories, []),
            supplement_side=fake_supplement)
        # 補 1 則仍湊不滿：重跑換選仍 None → 保留上一版，且只補一次。
        self.assertEqual(rc, 1)
        supp.assert_called_once()
        self.assertEqual(reselect_spy.call_count, 2)


if __name__ == "__main__":
    unittest.main()
