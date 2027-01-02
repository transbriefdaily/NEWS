"""受約束重新選稿（定案版設計二・二級組版罰，2027-01-01 第 3 步）離線測試。

覆蓋驗收案例（ChatGPT 10 項中與本步相關者，驗中間過程不只驗結果）：
- 案例 5：國際區未證明 4 則 → 優先以備選替換修復，不裸剔除。
- 案例 6：剔除超額稿會破壞類別下限 → 該剔除方案被模擬否決
  （改走可行剔除／全不可行時回無解＋類別下限原因）。
- 案例 7：剔除後國際區剩 3 則 → 整版不發布＋無解原因含數字。
- 案例 1 對照：全稿合格 → 本機制不介入（回 None、零完整重驗）。
另驗：偏好序（換＋剔 優於純剔）、來源集中換選、不改稿件文字、
輸入不被修改、結果確定性、出刊紀錄欄位（degradedRepair／
unsolvableReasons）。全部離線，不呼叫 Gemini。
"""
import copy
import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redesign_rules  # noqa: E402
import update_news as un  # noqa: E402

TODAY = "2027-01-01"
CATS = [label[0] for label in un.TOPIC_LABELS.values()]

TW_BASE = {
    "tw_ey": "https://www.ey.gov.tw/Page/",
    "moea": "https://www.moea.gov.tw/Mns/news/",
    "mohw": "https://www.mohw.gov.tw/cp-",
    "moe": "https://www.moe.gov.tw/News/",
    "moa": "https://www.moa.gov.tw/news/",
    "mol": "https://www.mol.gov.tw/news/",
    "nstc": "https://www.nstc.gov.tw/news/",
}
INTL_BASE = {
    "govuk": ("https://www.gov.uk/government/news/", "Europe"),
    "eu_commission": ("https://ec.europa.eu/commission/presscorner/", "Europe"),
    "nasa": ("https://www.nasa.gov/news/", "North America"),
    "state_dept": ("https://www.state.gov/press/", "North America"),
    "beehive": ("https://www.beehive.govt.nz/releases/", "Oceania"),
    "noaa": ("https://www.noaa.gov/news/", "North America"),
    "dol": ("https://www.dol.gov/news/", "North America"),
    "global_voices": ("https://globalvoices.org/2026/12/26/", "Global"),
}


_counter = [0]


def make_story(*, sid, zone, cat, kind="indirect", importance=3, tag=""):
    """發布格式稿件（形狀比照 test_reselect_holding_score 的工廠，
    可逐則指定來源／類別／影響型態）。中文標題只用數字編號——
    tag 含拉丁字母會被 publish_gate 的中文標題門檻擋下。"""
    _counter[0] += 1
    num = _counter[0]
    if zone == "taiwan":
        base, continent, region = TW_BASE[sid], "Asia", "TW"
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        base, continent = INTL_BASE[sid]
        region = "US"
        if kind == "none":
            impact = {"kind": "none", "relevant": False,
                      "zh": "與台灣無直接傳導路徑",
                      "en": "No direct path to Taiwan"}
        else:
            impact = {"kind": kind, "relevant": True,
                      "zh": "透過供應鏈傳導到台灣市場",
                      "en": "Transmitted to Taiwan through supply chains and markets"}
    story = {
        "id": f"orig-{tag or sid}",
        "sourceId": sid, "region": region, "zone": zone,
        "url": f"{base}{tag or 'x1'}",
        "continent": continent, "country": "",
        "category": {"zh": CATS[cat], "en": "Category"},
        "title": {"zh": f"標題{num}", "en": f"Title {num}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact, "importance": importance,
    }
    if zone == "taiwan":
        story["taiwanScore"] = None
    return story


def tw_block(cats=(0, 1, 2, 3, 4)):
    sids = ["tw_ey", "moea", "mohw", "moe", "moa", "mol", "nstc"]
    return [make_story(sid=sids[i], zone="taiwan", cat=cats[i],
                       tag=f"tw{i}") for i in range(len(cats))]


def gate_ok(stories):
    """完整重驗（與終驗同一套）：validate 不丟例外且 gate 無錯誤。"""
    try:
        un.validate_editorial_set(stories, allow_degraded=False)
    except RuntimeError:
        return False
    return not redesign_rules.publish_gate(stories)


class Case5SwapPreferredTests(unittest.TestCase):
    """案例 5：國際區未證明 4 則（超額 2），有 2 則有影響備選 →
    全數以替換修復（則數不減），不裸剔除。"""

    def setUp(self):
        self.stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0, tag="i1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="i2"),
            make_story(sid="state_dept", zone="international", cat=2,
                       kind="none", tag="i3"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="none", tag="i4"),
            make_story(sid="noaa", zone="international", cat=4,
                       kind="none", tag="i5"),
            make_story(sid="dol", zone="international", cat=5, tag="i6"),
            make_story(sid="global_voices", zone="international", cat=6,
                       kind="direct", tag="i7"),
        ]
        self.spares = [
            make_story(sid="eu_commission", zone="international", cat=0,
                       tag="s1"),
            make_story(sid="nasa", zone="international", cat=1, tag="s2"),
        ]
        # 前提：原稿組只因未證明超額被擋（4 > 上限 2）。
        self.assertEqual(un.count_unproven_international(self.stories), 4)
        self.assertFalse(gate_ok(self.stories))

    def test_swap_repairs_without_dropping(self):
        result, diag = un.reselect_constrained(
            self.stories, self.spares, today_str=TODAY)
        self.assertIsNotNone(result, diag["reasons"])
        # 替換優先：總則數不減（12 則），沒有走純剔除（10 則）。
        self.assertEqual(len(result["stories"]), len(self.stories))
        self.assertEqual(len(result["removed"]), 2)
        self.assertEqual(len(result["added"]), 2)
        self.assertEqual(
            {s["sourceId"] for s in result["added"]},
            {"eu_commission", "nasa"})
        # 被移除的必須全是未證明稿（不誤傷有影響稿）。
        for story in result["removed"]:
            self.assertEqual(
                redesign_rules.impact_state(story), "none")
        # 勝出組合通過完整重驗、未證明回到上限內。
        self.assertTrue(gate_ok(result["stories"]))
        self.assertEqual(
            un.count_unproven_international(result["stories"]), 2)
        self.assertGreaterEqual(diag["prechecks"], 1)

    def test_partial_spare_prefers_swap_plus_drop_over_double_drop(self):
        # 備選只夠換 1 則（超額 2）：最佳 = 換 1＋剔 1（11 則），
        # 不是純剔 2 則（10 則）——偏好序「則數多」優先。
        result, diag = un.reselect_constrained(
            self.stories, self.spares[:1], today_str=TODAY)
        self.assertIsNotNone(result, diag["reasons"])
        self.assertEqual(len(result["stories"]), len(self.stories) - 1)
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual(len(result["removed"]), 2)
        self.assertTrue(gate_ok(result["stories"]))


class Case6CategoryGuardTests(unittest.TestCase):
    """案例 6：剔除被類別下限護欄擋下。"""

    def test_drop_breaking_category_floor_is_rejected(self):
        # 國際 3 則未證明（超額 1）、無備選。其中一則是全版第 5 類
        # 的唯一持有者：剔它類別跌破 5 → 該方案必須被否決，改剔
        # 另一則未證明稿出刊。
        stories = tw_block(cats=(0, 1, 2, 3, 0)) + [
            make_story(sid="govuk", zone="international", cat=4,
                       kind="none", tag="u-cat"),
            make_story(sid="nasa", zone="international", cat=0,
                       kind="none", tag="u-1"),
            make_story(sid="state_dept", zone="international", cat=1,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=2,
                       tag="p-1"),
            make_story(sid="noaa", zone="international", cat=3, tag="p-2"),
        ]
        self.assertFalse(gate_ok(stories))
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY)
        self.assertIsNotNone(result, diag["reasons"])
        kept_urls = {s["url"] for s in result["stories"]}
        sole_holder = next(s for s in stories if s["id"] == "orig-u-cat")
        self.assertIn(sole_holder["url"], kept_urls,
                      "類別唯一持有者不得被剔除（模擬應否決該方案）")
        self.assertEqual(len(result["removed"]), 1)
        self.assertEqual(
            redesign_rules.impact_state(result["removed"][0]), "none")
        self.assertTrue(gate_ok(result["stories"]))

    def test_all_drops_break_category_floor_returns_unsolvable(self):
        # 台灣 4 則（類別 0/1）＋國際 5 則：3 則未證明各自獨占一類、
        # 全版恰好 5 類。剔任何一則未證明稿類別都跌破下限，無備選
        # → 無解，原因必須點名類別下限與差距數字。
        stories = tw_block(cats=(0, 1, 0, 1)) + [
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=0, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=1,
                       tag="p-2"),
        ]
        self.assertFalse(gate_ok(stories))
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY)
        self.assertIsNone(result)
        joined = "；".join(diag["reasons"])
        self.assertIn("類別下限", joined)
        self.assertIn("仍差 1 則", joined)
        # T1：證明含類別唯一持有者的剔除計劃確實被生成並送驗否
        # 決——計劃數／預檢數 >0，且否決原因裡有類別下限類（主題
        # 太集中）的失敗紀錄，不是搜尋根本沒試。
        self.assertGreater(diag["plans"], 0)
        self.assertGreater(diag["prechecks"], 0)
        self.assertTrue(
            any("主題太集中" in reason for reason in diag["failReasons"]),
            diag["failReasons"])

    def test_same_case_rescued_when_category_spare_exists(self):
        # T1 正向對照：補一則同類別（cat 2）的合格備選後，原本被
        # 類別下限擋住的唯一持有者 govuk 就能被換出救回。
        stories = tw_block(cats=(0, 1, 0, 1)) + [
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=0, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=1,
                       tag="p-2"),
        ]
        spares = [make_story(sid="dol", zone="international", cat=2,
                             tag="s-cat")]
        result, _diag = un.reselect_constrained(
            stories, spares, today_str=TODAY)
        self.assertIsNotNone(result)
        self.assertEqual([s["id"] for s in result["removed"]],
                         ["orig-u-1"])
        self.assertEqual([s["sourceId"] for s in result["added"]],
                         ["dol"])
        self.assertTrue(gate_ok(result["stories"]))


class Case7FloorUnsolvableTests(unittest.TestCase):
    """案例 7：國際恰在每區下限 4 則、未證明超額 1、無備選 →
    剔除會跌破下限，整版不發布＋無解原因寫明空間為 0。"""

    def test_unsolvable_with_reason(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=2,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=3, tag="p-1"),
        ]
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY)
        self.assertIsNone(result)
        joined = "；".join(diag["reasons"])
        self.assertIn("仍差 1 則", joined)
        self.assertIn("空間 0 則", joined)


class Case1NoInterventionTests(unittest.TestCase):
    """案例 1 對照：全稿合格 → 無嫌疑稿、本機制不介入、零重驗、
    輸入原封不動。"""

    def test_valid_edition_untouched(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0, tag="i1"),
            make_story(sid="nasa", zone="international", cat=1, tag="i2"),
            make_story(sid="beehive", zone="international", cat=2,
                       kind="direct", tag="i3"),
            make_story(sid="noaa", zone="international", cat=3,
                       kind="none", tag="i4"),
            make_story(sid="dol", zone="international", cat=4, tag="i5"),
        ]
        self.assertTrue(gate_ok(stories))
        snapshot = copy.deepcopy(stories)
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY)
        self.assertIsNone(result)
        self.assertEqual(diag["prechecks"], 0)
        self.assertEqual(stories, snapshot)


class SourceConcentrationTests(unittest.TestCase):
    """來源集中（SRC_OVER）：同區同來源 3 則 → 以同區異來源備選
    換出 1 則修復。"""

    def test_tw_source_concentration_swapped(self):
        stories = [
            make_story(sid="tw_ey", zone="taiwan", cat=0, tag="a1"),
            make_story(sid="tw_ey", zone="taiwan", cat=1, tag="a2"),
            make_story(sid="tw_ey", zone="taiwan", cat=2, tag="a3"),
            make_story(sid="moea", zone="taiwan", cat=3, tag="a4"),
            make_story(sid="mohw", zone="taiwan", cat=4, tag="a5"),
        ] + [
            make_story(sid="govuk", zone="international", cat=0, tag="i1"),
            make_story(sid="nasa", zone="international", cat=1, tag="i2"),
            make_story(sid="beehive", zone="international", cat=2,
                       kind="direct", tag="i3"),
            make_story(sid="noaa", zone="international", cat=3, tag="i4"),
            make_story(sid="dol", zone="international", cat=4, tag="i5"),
        ]
        self.assertFalse(gate_ok(stories))
        spares = [make_story(sid="nstc", zone="taiwan", cat=5, tag="s1")]
        result, diag = un.reselect_constrained(
            stories, spares, today_str=TODAY)
        self.assertIsNotNone(result, diag["reasons"])
        tw_ey = [s for s in result["stories"]
                 if s["sourceId"] == "tw_ey"]
        self.assertEqual(len(tw_ey), 2)
        self.assertEqual([s["sourceId"] for s in result["added"]],
                         ["nstc"])
        self.assertEqual(len(result["stories"]), len(stories))
        self.assertTrue(gate_ok(result["stories"]))


class IntegrityTests(unittest.TestCase):
    """不改稿、輸入不變、結果確定性。"""

    def _case5(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0, tag="i1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="i2"),
            make_story(sid="state_dept", zone="international", cat=2,
                       kind="none", tag="i3"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="none", tag="i4"),
            make_story(sid="noaa", zone="international", cat=4,
                       kind="none", tag="i5"),
            make_story(sid="dol", zone="international", cat=5, tag="i6"),
            make_story(sid="global_voices", zone="international", cat=6,
                       kind="direct", tag="i7"),
        ]
        spares = [
            make_story(sid="eu_commission", zone="international", cat=0,
                       tag="s1"),
            make_story(sid="nasa", zone="international", cat=1, tag="s2"),
        ]
        return stories, spares

    def test_inputs_not_mutated_and_texts_unchanged(self):
        stories, spares = self._case5()
        snapshot = copy.deepcopy(stories)
        result, _diag = un.reselect_constrained(
            stories, spares, today_str=TODAY)
        self.assertIsNotNone(result)
        self.assertEqual(stories, snapshot, "輸入稿組不得被函式修改")
        originals = {s["url"]: s for s in snapshot}
        originals.update({s["url"]: s for s in spares})
        for story in result["stories"]:
            original = originals[story["url"]]
            for field in ("title", "summary", "content", "impact"):
                self.assertEqual(story[field], original[field],
                                 f"{field} 不得被二級處理改動")

    def test_deterministic(self):
        stories, spares = self._case5()
        first, _ = un.reselect_constrained(
            copy.deepcopy(stories), copy.deepcopy(spares),
            today_str=TODAY)
        second, _ = un.reselect_constrained(
            copy.deepcopy(stories), copy.deepcopy(spares),
            today_str=TODAY)
        self.assertEqual(
            [s["sourceId"] for s in first["removed"]],
            [s["sourceId"] for s in second["removed"]])
        self.assertEqual(
            [s["sourceId"] for s in first["added"]],
            [s["sourceId"] for s in second["added"]])


class RecordFieldTests(unittest.TestCase):
    """出刊紀錄欄位：degradedRepair／constrainedReselection／
    unsolvableReasons 由 _finalize_edition_record 寫入。"""

    def _finalize(self, ctx_extra):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        records_dir = Path(tmp.name) / "edition_records"
        import datetime as dt
        ctx = {
            "todayStr": TODAY, "slot": "12:00",
            "now": dt.datetime(2027, 1, 1, 12, 5, tzinfo=un.TZ_TPE),
            "editionRecord": None,
            "stageMarks": {}, "startedMonotonic": 0.0,
            "eliminations": [],
            "writingRejectionsStart": len(un.WRITING_REJECTIONS),
            "factGateStart": len(un.FACT_GATE_FINDINGS),
            "lifecycleEventsStart": len(un.HOLDING_LIFECYCLE_EVENTS),
            "editionFailureCode": "VALIDATION_FAIL",
            "outcome": "kept_previous",
            "holdingRetrieveEnabled": False,
        }
        ctx.update(ctx_extra)
        with mock.patch.object(un, "EDITION_RECORDS_DIR", records_dir):
            un._finalize_edition_record(ctx)
        files = sorted(records_dir.glob("*.json"))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_unsolvable_reasons_recorded(self):
        record = self._finalize(
            {"unsolvableReasons": ["國際區未證明仍差 1 則"]})
        self.assertEqual(record["unsolvableReasons"],
                         ["國際區未證明仍差 1 則"])
        self.assertFalse(record["degradedRepair"])
        self.assertIsNone(record["constrainedReselection"])

    def test_degraded_repair_marker_recorded(self):
        record = self._finalize({"constrainedReselect": {
            "removed": ["govuk"], "added": ["noaa"], "prechecks": 3}})
        self.assertTrue(record["degradedRepair"])
        self.assertEqual(record["constrainedReselection"]["added"],
                         ["noaa"])
        self.assertEqual(record["unsolvableReasons"], [])


class CappedSearchTests(unittest.TestCase):
    """T2／S2：預檢上限把搜尋切斷時，必須誠實標記未完成——回
    None、capped=True、searchComplete=False，原因清單明示不排除
    搜尋範圍外有可行組合，不得假裝已證明無解。"""

    def test_precheck_cap_marks_search_incomplete(self):
        # 案例 6b 的無解情境：第一組預檢（剔 govuk）因類別下限
        # 被否決後即達上限 1 → 搜尋中止。
        stories = tw_block(cats=(0, 1, 0, 1)) + [
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=0, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=1,
                       tag="p-2"),
        ]
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY, max_precheck=1)
        self.assertIsNone(result)
        self.assertTrue(diag["capped"])
        self.assertFalse(diag["searchComplete"])
        self.assertFalse(diag["optimalityProven"])
        self.assertEqual(diag["prechecks"], 1)
        joined = "；".join(diag["reasons"])
        self.assertIn("搜尋未完成", joined)


class NasaSuspectTests(unittest.TestCase):
    """S4：配比碼觸發（未證明超額）＋NASA 同時超限時，NASA 稿
    必須列入嫌疑——否則任何計劃都動不了 NASA 超限，永遠無解。"""

    def test_nasa_over_cap_becomes_suspect_and_is_dropped(self):
        stories = tw_block() + [
            make_story(sid="nasa", zone="international", cat=0,
                       tag="n-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="direct", tag="n-2"),
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="noaa", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="dol", zone="international", cat=5, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=6,
                       tag="p-2"),
        ]
        self.assertFalse(gate_ok(stories))  # 未證明 3 則超額
        result, diag = un.reselect_constrained(
            stories, [], today_str=TODAY)
        self.assertIsNotNone(result, diag["reasons"])
        removed_sources = [s["sourceId"] for s in result["removed"]]
        self.assertIn("nasa", removed_sources)
        nasa_left = sum(1 for s in result["stories"]
                        if s["sourceId"] == "nasa")
        self.assertEqual(nasa_left, un.MAX_NASA_PER_EDITION)
        self.assertEqual(
            redesign_rules.count_unproven_international(
                result["stories"]),
            un.MAX_NO_TAIWAN_RELATION)
        self.assertTrue(gate_ok(result["stories"]))


class SpareSortAiKeyTests(unittest.TestCase):
    """S5：備選池截斷（≤6）時，AI 備選優先於模板（降級）備選
    ——模板備選不得只因關係分數高就擠掉 AI 備選。情境：來源集
    中需換出 1 則 govuk；可行的 AI 備選排在池尾（第 7 位），前
    面 5 則 AI 備選都是同源 govuk（換入仍超限、不可行），第 1
    位是關係分數 3 的模板備選。沒有 S5 時模板備選佔掉截斷名
    額、可行 AI 備選被擠出池外；有 S5 時可行備選留在池內。"""

    def test_ai_spare_survives_truncation_over_degraded_spare(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0,
                       tag="g-1"),
            make_story(sid="govuk", zone="international", cat=1,
                       tag="g-2"),
            make_story(sid="govuk", zone="international", cat=2,
                       tag="g-3"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="direct", tag="b-1"),
            make_story(sid="noaa", zone="international", cat=4, tag="n-1"),
            make_story(sid="dol", zone="international", cat=5, tag="d-1"),
            make_story(sid="state_dept", zone="international", cat=6,
                       tag="s-1"),
        ]
        degraded_spare = make_story(
            sid="eu_commission", zone="international", cat=0, tag="dg-1")
        degraded_spare["_degraded"] = True
        degraded_spare["taiwanScore"] = 3
        spares = [degraded_spare] + [
            make_story(sid="govuk", zone="international", cat=cat,
                       kind="none", tag=f"a-{i}")
            for i, cat in enumerate((0, 1, 2, 3, 4), start=1)
        ] + [make_story(sid="eu_commission", zone="international",
                        cat=5, kind="none", tag="a-6")]
        result, diag = un.reselect_constrained(
            stories, spares, today_str=TODAY)
        self.assertTrue(diag["truncated"]["spares"])
        self.assertIsNotNone(result, diag["reasons"])
        self.assertEqual(len(result["added"]), 1)
        added = result["added"][0]
        self.assertEqual(added["sourceId"], "eu_commission")
        self.assertFalse(added.get("_degraded"),
                         "換入的應是 AI 備選，不是被截斷擠入的模板備選")
        self.assertTrue(gate_ok(result["stories"]))


class SwapTruncationRegressionTests(unittest.TestCase):
    """T6（Claude 反例）：未證明嫌疑 4、超額 2、備選 6 時，不減
    則數的替換計劃有 C(4,2)·C(6,2)+C(4,3)·C(6,3)+C(4,4)·C(6,4)
    ＝90+80+15＝185 組 > 舊版每區 150 截斷——舊版會把可行解
    （含純剔除與減量替換）擠出搜尋範圍。情境：版內已有 1 則
    noaa、6 則備選全是 noaa → 換入 ≥2 則必破來源上限，前段替
    換計劃全滅；可行解是「剔 2 換 1」（減量替換）。"""

    def _stories(self):
        return tw_block() + [
            make_story(sid="govuk", zone="international", cat=0,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="u-2"),
            make_story(sid="state_dept", zone="international", cat=2,
                       kind="none", tag="u-3"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="none", tag="u-4"),
            make_story(sid="noaa", zone="international", cat=4, tag="p-1"),
            make_story(sid="dol", zone="international", cat=5, tag="p-2"),
            make_story(sid="global_voices", zone="international", cat=6,
                       kind="direct", tag="p-3"),
        ]

    def _spares(self):
        return [make_story(sid="noaa", zone="international", cat=cat,
                           tag=f"sp-{i}")
                for i, cat in enumerate((0, 1, 2, 3, 4, 5), start=1)]

    def test_feasible_plan_beyond_old_150_cap_is_found(self):
        result, diag = un.reselect_constrained(
            self._stories(), self._spares(), today_str=TODAY)
        # 國際區計劃總數 357（>185 的替換子集），證明未被截斷
        self.assertEqual(diag["plans"], 357)
        self.assertGreater(diag["plans"], 185)
        self.assertIsNotNone(result, diag["reasons"])
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual(len(result["removed"]), 2)
        self.assertEqual(len(result["stories"]), 11)
        self.assertTrue(diag["optimalityProven"])
        self.assertTrue(gate_ok(result["stories"]))


def _pref_key(candidate):
    stats = [un._constrained_story_stats(s) for s in candidate]
    return (len(candidate), sum(x[0] for x in stats),
            sum(x[1] for x in stats), sum(x[2] for x in stats))


def _brute_force_best_key(stories, spares):
    """T4 窮舉參考實作：與 reselect_constrained 相同的搜尋空間
    定義（嫌疑稿、備選池、|換入|≤|剔除|、每區剔除 ≤4），但不排
    序、不截斷、不設上限，逐組完整驗證，回傳最佳可行偏好鍵；
    無可行組合回 None。只用於小案例對照。"""
    current_keys = {un._story_key(s) for s in stories}
    pool = {"taiwan": [], "international": []}
    seen = set()
    for spare in spares:
        key = un._story_key(spare)
        if not key or key in current_keys or key in seen:
            continue
        seen.add(key)
        pool[un.zone_of_story(spare)].append(spare)
    suspects = {"taiwan": [], "international": []}
    unproven = [i for i, s in enumerate(stories)
                if redesign_rules.is_unproven_international(s)]
    if len(unproven) > un.MAX_NO_TAIWAN_RELATION:
        suspects["international"].extend(unproven)
    for zone in ("taiwan", "international"):
        for key_of, cap in (
                (lambda s: str(s.get("sourceId") or "").strip(),
                 un.MAX_PER_ZONE_SOURCE),
                (un._category_zh, un.MAX_PER_ZONE_CATEGORY)):
            groups = {}
            for i, story in enumerate(stories):
                if un.zone_of_story(story) != zone:
                    continue
                group_key = key_of(story)
                if group_key:
                    groups.setdefault(group_key, []).append(i)
            for members in groups.values():
                if len(members) > cap:
                    for i in members:
                        if i not in suspects[zone]:
                            suspects[zone].append(i)
    nasa_idx = [i for i, s in enumerate(stories)
                if str(s.get("sourceId") or "").strip() == "nasa"]
    if len(nasa_idx) > un.MAX_NASA_PER_EDITION:
        for i in nasa_idx:
            zone = un.zone_of_story(stories[i])
            if i not in suspects[zone]:
                suspects[zone].append(i)

    def zone_options(zone):
        sus = suspects[zone]
        options = []
        for r in range(0, min(len(sus), 4) + 1):
            for removed in itertools.combinations(sus, r):
                for a in range(0, r + 1):
                    for added in itertools.combinations(
                            range(len(pool[zone])), a):
                        options.append((removed, added))
        return options or [((), ())]

    best = None
    for removed_tw, added_tw in zone_options("taiwan"):
        for removed_in, added_in in zone_options("international"):
            removed = set(removed_tw) | set(removed_in)
            replacements = {}
            for zone, rem, add in (("taiwan", removed_tw, added_tw),
                                   ("international", removed_in,
                                    added_in)):
                zone_added = [pool[zone][p] for p in add]
                for idx, spare in zip(sorted(rem), zone_added):
                    replacements[idx] = spare
            candidate = []
            for idx, story in enumerate(stories):
                if idx in removed:
                    if idx in replacements:
                        candidate.append(
                            copy.deepcopy(replacements[idx]))
                    continue
                candidate.append(copy.deepcopy(story))
            counts = {"taiwan": 0, "international": 0}
            for story in candidate:
                counts[un.zone_of_story(story)] += 1
            if not all(un.ZONE_STORY_MIN <= counts[z]
                       <= un.ZONE_STORY_TARGET for z in counts):
                continue
            for n, story in enumerate(candidate, 1):
                story["id"] = f"bf-{n}"
            if not gate_ok(candidate):
                continue
            if sum(1 for s in candidate if s.get("sourceId") == "nasa") \
                    > un.MAX_NASA_PER_EDITION:
                continue
            key = _pref_key(candidate)
            if best is None or key > best:
                best = key
    return best


class BruteForceComparisonTests(unittest.TestCase):
    """T4：小案例上，本函式找到的偏好鍵必須與無截斷窮舉的最佳
    可行鍵一致（含無解案例雙方都回 None）。"""

    def _check(self, stories, spares):
        expected = _brute_force_best_key(stories, spares)
        result, diag = un.reselect_constrained(
            copy.deepcopy(stories), copy.deepcopy(spares),
            today_str=TODAY)
        if expected is None:
            self.assertIsNone(result, diag)
            return
        self.assertIsNotNone(result, diag)
        self.assertEqual(_pref_key(result["stories"]), expected)
        self.assertTrue(diag["optimalityProven"])

    def test_swap_case(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=2,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=3, tag="p-1"),
            make_story(sid="dol", zone="international", cat=4, tag="p-2"),
            make_story(sid="state_dept", zone="international", cat=5,
                       tag="p-3"),
            make_story(sid="global_voices", zone="international",
                       cat=6, tag="p-4"),
        ]
        spares = [
            make_story(sid="eu_commission", zone="international", cat=0,
                       tag="s-1"),
            make_story(sid="global_voices", zone="international", cat=1,
                       tag="s-2"),
        ]
        self._check(stories, spares)

    def test_category_guard_case(self):
        stories = tw_block(cats=(0, 1, 0, 1)) + [
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=0, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=1,
                       tag="p-2"),
        ]
        self._check(stories, [])

    def test_unsolvable_case(self):
        stories = tw_block() + [
            make_story(sid="govuk", zone="international", cat=0,
                       kind="none", tag="u-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="none", tag="u-2"),
            make_story(sid="beehive", zone="international", cat=2,
                       kind="none", tag="u-3"),
            make_story(sid="noaa", zone="international", cat=3, tag="p-1"),
        ]
        self._check(stories, [])

    def test_nasa_case(self):
        stories = tw_block() + [
            make_story(sid="nasa", zone="international", cat=0,
                       tag="n-1"),
            make_story(sid="nasa", zone="international", cat=1,
                       kind="direct", tag="n-2"),
            make_story(sid="govuk", zone="international", cat=2,
                       kind="none", tag="u-1"),
            make_story(sid="beehive", zone="international", cat=3,
                       kind="none", tag="u-2"),
            make_story(sid="noaa", zone="international", cat=4,
                       kind="none", tag="u-3"),
            make_story(sid="dol", zone="international", cat=5, tag="p-1"),
            make_story(sid="state_dept", zone="international", cat=6,
                       tag="p-2"),
        ]
        self._check(stories, [])

    def test_185_scenario(self):
        case = SwapTruncationRegressionTests()
        self._check(case._stories(), case._spares())


if __name__ == "__main__":
    unittest.main()
