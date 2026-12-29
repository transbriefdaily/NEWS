"""中文標題規則對齊（2026-12-30 站主核准 B＋E 案）離線測試。

背景（第 3 項疑點定版）：publish_gate 查中文標題混英文字串，但
寫稿層不查、欄位修補只查英文字段、換選／補稿只處理國際 0 分
超額——中文標題缺陷在全管線沒有任何出口。2026-12-30 06:13
run #9 第 10 則因此拖垮整版（補稿 0、換選不觸發、終驗擋下）。

修法（站主 2026-12-30 核准，結論檔 2026-12-30-欄位修補與終驗
不同步-查證結論.md）：
- B 寫稿攔截：_normalized_model_story 以 redesign_rules.
  zh_title_latin_run（與 publish_gate 同一函式、同一條規則）逐則
  擋下中文標題混英文字串的稿，出生就攔，不進組版。
- E 剔除降量：終驗被 publish_gate 擋下、救援鏈未成立時，把逐則
  點名的缺陷稿剔除，重跑完整終驗（validate_editorial_set＋
  publish_gate，門檻一條不放寬），全過才出刊；剔除稿進暫存區。
  零 Gemini 呼叫。

全部離線：Gemini 以 mock 模擬，不連網。
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import unittest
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
    return {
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
                  "en": en_title if en_title is not None
                  else f"English Title {index}"},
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


# ---------------------------------------------------------------- B：共用規則
class LatinRunTests(unittest.TestCase):
    def test_latin_run(self):
        f = redesign_rules.zh_title_latin_run
        self.assertIsNone(f("美國太空總署發射火箭"))
        self.assertIsNone(f("中文標題完全沒有英文"))
        self.assertIsNone(f(""))
        self.assertIsNone(f(None))
        self.assertEqual(f("NASA 發射火箭"), "NASA")
        self.assertEqual(f("AI客服上線"), "AI")
        self.assertEqual(f("iPhone 新機發表"), "iPhone")
        self.assertEqual(f("GDP成長率創新高"), "GDP")
        # 單一字母不觸發（與 gate 既有 ≥2 字母門檻一致）
        self.assertIsNone(f("A型流感疫情升溫"))
        self.assertIsNone(f("3G 網路升級"))
        # 已知盲區：全形字母不在 [A-Za-z] 範圍（文件化，不在本案修）
        self.assertIsNone(f("ＡＩ客服上線"))


class GateRegressionTests(unittest.TestCase):
    def test_gate_still_blocks_latin_zh_title(self):
        stories = make_set()
        un.validate_editorial_set(stories, allow_degraded=False)
        self.assertEqual(redesign_rules.publish_gate(stories), [])
        stories[0]["title"]["zh"] = "NASA 合作計畫公布"
        errors = redesign_rules.publish_gate(stories)
        self.assertEqual(
            errors, ["第1則中文標題混英文未翻譯/縮寫未展開"])


# ---------------------------------------------------------------- B：寫稿攔截
class WritingInterceptTests(unittest.TestCase):
    def normalize(self, article, **kwargs):
        src = {"sourceId": article["sourceId"],
               "region": article["region"],
               "category": article["category"]}
        item = model_item(article, **kwargs)
        zone = un._derived_zone(article)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = un._normalized_model_story(item, src, zone)
        return result, out.getvalue()

    def test_clean_title_passes(self):
        article = cand(0, "tw_ey", "security")
        result, _log = self.normalize(article, score=0, kind="local")
        self.assertIsNotNone(result)

    def test_latin_title_rejected_with_log(self):
        article = cand(0, "tw_ey", "security")
        result, log = self.normalize(
            article, score=0, kind="local", zh_title="NASA 宣布合作計畫")
        self.assertIsNone(result)
        self.assertIn("寫稿攔截", log)
        self.assertIn("NASA", log)

    def test_abbreviation_rejected(self):
        article = cand(1, "moea", "energy")
        result, _log = self.normalize(
            article, score=0, kind="local", zh_title="AI 客服系統上線")
        self.assertIsNone(result)

    def test_single_letter_passes(self):
        article = cand(2, "mohw", "health")
        result, _log = self.normalize(
            article, score=0, kind="local", zh_title="A型流感疫情升溫")
        self.assertIsNotNone(result)

    def test_intl_brand_title_rejected(self):
        article = cand(100, "govuk", "security")
        result, _log = self.normalize(
            article, score=2, kind="indirect", zh_title="OpenAI 發表新模型")
        self.assertIsNone(result)


# ---------------------------------------------------------------- E：剔除降量
class DropDefectiveTests(unittest.TestCase):
    def test_run9_replay_single_defect_dropped(self):
        stories = make_set()
        stories[2]["title"]["zh"] = "NASA 合作計畫公布"
        errors = redesign_rules.publish_gate(stories)
        self.assertEqual(len(errors), 1)
        result = un._try_drop_defective(stories, errors)
        self.assertIsNotNone(result)
        kept, dropped, reasons = result
        self.assertEqual(len(kept), 9)
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["sourceId"], "mohw")
        self.assertTrue(any("中文標題混英文" in r for r in reasons))
        # 保留稿重驗全過（門檻未放寬的證明）
        un.validate_editorial_set(kept, allow_degraded=False)
        self.assertEqual(redesign_rules.publish_gate(kept), [])
        # 原清單未被修改
        self.assertEqual(len(stories), 10)

    def test_two_defects_dropped(self):
        stories = make_set()
        stories[0]["title"]["zh"] = "NASA 合作計畫公布"
        stories[6]["title"]["zh"] = "AI 晶片出口管制"
        errors = redesign_rules.publish_gate(stories)
        self.assertEqual(len(errors), 2)
        result = un._try_drop_defective(stories, errors)
        self.assertIsNotNone(result)
        kept, dropped, _reasons = result
        self.assertEqual(len(kept), 8)
        self.assertEqual(len(dropped), 2)
        self.assertEqual(redesign_rules.publish_gate(kept), [])

    def test_drop_below_zone_floor_fails(self):
        stories = make_set(tw_n=4, intl_n=5)
        stories[0]["title"]["zh"] = "NASA 合作計畫公布"
        errors = redesign_rules.publish_gate(stories)
        self.assertEqual(len(errors), 1)
        # 剔除後台灣區剩 3 則、低於下限 4 → 不得硬出
        self.assertIsNone(un._try_drop_defective(stories, errors))

    def test_set_level_error_not_droppable(self):
        stories = make_set()
        errors = ["國際區無台灣影響 3 則超過上限2則，應改選與台灣有關新聞"]
        self.assertEqual(un._gate_story_indices(errors), [])
        self.assertIsNone(un._try_drop_defective(stories, errors))

    def test_no_errors_no_drop(self):
        stories = make_set()
        self.assertIsNone(un._try_drop_defective(stories, []))

    def test_out_of_range_index_ignored(self):
        stories = make_set()
        errors = ["第99則中文標題混英文未翻譯/縮寫未展開"]
        self.assertIsNone(un._try_drop_defective(stories, errors))


# ---------------------------------------------------------------- E：main 接線
class MainWiringTests(unittest.TestCase):
    def run_main(self, *, articles, generated):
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
        holding_mock = stack.enter_context(mock.patch.object(
            un, "save_to_holding", return_value=0))
        stack.enter_context(mock.patch.object(
            un, "consume_holding", return_value=None))
        writes = []

        def fake_write(path, payload):
            writes.append((str(path), payload))

        stack.enter_context(mock.patch.object(
            un, "atomic_write_json", side_effect=fake_write))
        stack.enter_context(mock.patch.object(
            un, "_DATA_DIR_OVERRIDE", "/tmp/zh-title-test"))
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

        def no_network(request, timeout=45):  # noqa: ARG001
            raise AssertionError("本案不得新增任何網路呼叫")

        stack.enter_context(mock.patch.object(
            un.urllib.request, "urlopen", side_effect=no_network))
        out = io.StringIO()
        with stack, contextlib.redirect_stdout(out):
            rc = un.main()
        news_payload = next(
            (p for path, p in writes if path == str(un.NEWS_JSON_PATH)), None)
        return rc, out.getvalue(), news_payload, holding_mock

    def build_generated(self, *, defective_tw=(), tw_n=7, intl_n=7):
        tw_articles = [
            cand(i, sid, cat) for i, (sid, cat) in enumerate([
                ("tw_ey", "security"), ("moea", "energy"),
                ("mohw", "health"), ("moe", "culture"), ("moa", "climate"),
                ("mol", "finance"), ("nstc", "tech")], 0)
        ][:tw_n]
        intl_articles = [
            cand(100 + j, sid, cat) for j, (sid, cat) in enumerate([
                ("govuk", "security"), ("eu_commission", "finance"),
                ("nasa", "tech"), ("beehive", "health"),
                ("state_dept", "energy"), ("noaa", "climate"),
                ("dol", "culture")], 0)
        ][:intl_n]
        stories = []
        for pos, a in enumerate(tw_articles):
            stories.append(model_item(
                a, score=0, kind="local",
                zh_title="NASA 合作計畫公布" if pos in defective_tw else None))
        specs = [(2, "indirect"), (3, "direct"), (1, "indirect"),
                 (2, "indirect"), (2, "direct"), (2, "indirect"),
                 (0, "none")]
        for article, (score, kind) in zip(intl_articles, specs):
            stories.append(model_item(article, score=score, kind=kind))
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
        return tw_articles + intl_articles, generated

    def test_main_drops_defective_and_publishes_reduced(self):
        articles, generated = self.build_generated(defective_tw={0})
        rc, log, payload, holding_mock = self.run_main(
            articles=articles, generated=generated)
        self.assertEqual(rc, 0, log)
        self.assertIn("剔除降量統計：剔除 1 則", log)
        self.assertIn("重驗全過，照常出刊", log)
        self.assertIsNotNone(payload)
        self.assertEqual(len(payload["newsList"]), 13)
        titles = [s["title"]["zh"] for s in payload["newsList"]]
        self.assertNotIn("NASA 合作計畫公布", titles)
        # 剔除稿有進暫存區（帶剔除原因），不是默默消失
        reasons = [c.kwargs.get("reason", "") for c in
                   holding_mock.call_args_list]
        self.assertTrue(any("剔除降量" in r for r in reasons), reasons)

    def test_main_drop_below_floor_keeps_previous(self):
        articles, generated = self.build_generated(
            defective_tw={0, 1}, tw_n=5, intl_n=5)
        rc, log, payload, _holding = self.run_main(
            articles=articles, generated=generated)
        self.assertEqual(rc, 1, log)
        self.assertIn("剔除後重驗仍未通過", log)
        self.assertIsNone(payload)


if __name__ == "__main__":
    unittest.main()
