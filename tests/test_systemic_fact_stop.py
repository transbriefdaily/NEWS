"""第 7 步・系統性事實失敗整版停發（定案版補修驗收落差 #1）。

定案設計二・三級罰：多篇同類捏造同版出現＝系統性事實失敗，
整版停發、保留上一版——不是逐則淘汰能了事的單篇錯誤。第 6 步
驗收證實原先只有 stats 標記、無人消費；本步補上判定與總閘。

- 單位測試：draft_repair.systemic_fact_triggers 的計數口徑
  （只計事實關 mode="gate" 的 blocking 發現、同故事去重、
  簽名格式與 stats v2 同源、門檻 3）。
- main 整合測試：比照 test_edition_records 的 MainRecordBase
  骨架（全 mock）；call_model 的替身在回傳乾淨版面的同時，
  把「寫稿階段事實關會記下的 blocking 發現」append 進
  FACT_GATE_FINDINGS——驗的是判定點接線（發現紀錄 → 總閘 →
  kept_previous＋紀錄欄位），事實關本身的判定另有
  test_fact_gate／test_draft_repair 覆蓋。
"""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import draft_repair  # noqa: E402
import fact_gate  # noqa: E402
import update_news as un  # noqa: E402
from test_edition_records import (  # noqa: E402
    MainRecordBase, clean_edition, model_item)


def finding(source_id, title, type_="FACT_NUMBER", field="zh",
            blocking=True, mode="gate", story_key="", detail=None):
    """FACT_GATE_FINDINGS 的紀錄形狀（第 2 步 _note_fact_gate_findings；
    storyKey 為第 7 步審查修正 W3 起捕捉點寫入的穩定故事身分）。"""
    return {
        "storyId": "", "storyKey": story_key,
        "sourceId": source_id, "titleZh": title,
        "type": type_, "field": field,
        "detail": detail or "數字對不上：草稿「900億元」在來源找不到對應",
        "blocking": blocking, "mode": mode,
    }


def fabricated_findings(count, type_="FACT_NUMBER", field="zh"):
    """count 個不同故事、同簽名的 blocking 發現（案例 9 形狀）。"""
    return [
        finding(f"src{i}", f"捏造標題{i}", type_, field)
        for i in range(count)
    ]


# ── 單位測試：計數口徑 ──

class SystemicFactTriggersTests(unittest.TestCase):
    def test_three_same_signature_triggers(self):
        triggers = draft_repair.systemic_fact_triggers(
            fabricated_findings(3))
        self.assertEqual(len(triggers), 1)
        trigger = triggers[0]
        self.assertEqual(trigger["type"], "FACT_NUMBER")
        # 簽名是描述標籤：格式與 error_signature 同源（類型｜
        # 最常見欄位｜類型），不含任何數字／人名／欄位值（W2）。
        self.assertEqual(trigger["signature"],
                         "FACT_NUMBER|zh|FACT_NUMBER")
        self.assertEqual(trigger["storyCount"], 3)
        self.assertEqual(
            {s["sourceId"] for s in trigger["stories"]},
            {"src0", "src1", "src2"})

    def test_two_same_signature_no_trigger(self):
        self.assertEqual(
            draft_repair.systemic_fact_triggers(
                fabricated_findings(2)), [])

    def test_split_signatures_no_trigger(self):
        # 逐型計數下：src0/src1 各同時有 NUMBER 與 TERM——每型
        # 都只有 2 個不同故事，未達門檻。
        findings = (fabricated_findings(2, "FACT_NUMBER")
                    + fabricated_findings(2, "FACT_TERM"))
        self.assertEqual(
            draft_repair.systemic_fact_triggers(findings), [])

    def test_same_story_repeated_findings_counted_once(self):
        findings = [finding("src0", "同一標題")] * 3
        self.assertEqual(
            draft_repair.systemic_fact_triggers(findings), [])

    def test_template_mode_and_non_blocking_ignored(self):
        findings = fabricated_findings(3)
        for f in findings:
            f["mode"] = "template"
        self.assertEqual(
            draft_repair.systemic_fact_triggers(findings), [])
        findings = fabricated_findings(3)
        for f in findings:
            f["blocking"] = False
        self.assertEqual(
            draft_repair.systemic_fact_triggers(findings), [])

    def test_per_type_counting_mixed_story(self):
        # W1 反例：A 同時有 NUMBER＋STATE、B／C 只有 STATE。
        # 舊主型互斥口徑把 A 歸進 NUMBER，STATE 只湊到 2 不
        # 觸發；逐型計數下 STATE 實有 3 則 → 必須觸發 STATE，
        # NUMBER 只有 1 則不觸發。
        findings = [
            finding("sA", "甲", "FACT_NUMBER"),
            finding("sA", "甲", "FACT_STATE"),
            finding("sB", "乙", "FACT_STATE"),
            finding("sC", "丙", "FACT_STATE"),
        ]
        triggers = draft_repair.systemic_fact_triggers(findings)
        self.assertEqual([t["type"] for t in triggers], ["FACT_STATE"])
        self.assertEqual(triggers[0]["storyCount"], 3)
        self.assertEqual(
            draft_repair.systemic_fact_type_counts(findings),
            {"FACT_NUMBER": 1, "FACT_STATE": 3})

    def test_different_content_same_type_triggers(self):
        # W2：3 則捏造稿數字各異、敘述各異、欄位也不同，同為
        # FACT_NUMBER 類 → 聚合鍵是類型，必須觸發（簽名不含
        # 具體內容，內容差異不得把同類錯誤拆散）。
        findings = [
            finding("s0", "甲", "FACT_NUMBER", field="zh",
                    detail="數字對不上：草稿「900億元」"),
            finding("s1", "乙", "FACT_NUMBER", field="en",
                    detail="數字對不上：草稿「12 billion」"),
            finding("s2", "丙", "FACT_NUMBER", field="zh",
                    detail="數字對不上：草稿「3.5萬人」"),
        ]
        triggers = draft_repair.systemic_fact_triggers(findings)
        self.assertEqual([t["type"] for t in triggers], ["FACT_NUMBER"])
        self.assertEqual(triggers[0]["storyCount"], 3)

    def test_story_key_dedupes_across_title_changes(self):
        # W3：同一候補（同 storyKey）重寫後改了草稿標題，兩筆
        # 發現只計一則；加上另一則不同故事也只有 2 則，不觸發。
        findings = [
            finding("src0", "重寫前標題", story_key="u:aaa"),
            finding("src0", "重寫後標題", story_key="u:aaa"),
            finding("src1", "另一標題", story_key="u:bbb"),
        ]
        self.assertEqual(
            draft_repair.systemic_fact_type_counts(findings),
            {"FACT_NUMBER": 2})
        self.assertEqual(
            draft_repair.systemic_fact_triggers(findings), [])
        # 第三個不同故事進來才觸發，且故事清單每鍵只列一筆。
        findings.append(finding("src2", "第三標題", story_key="u:ccc"))
        triggers = draft_repair.systemic_fact_triggers(findings)
        self.assertEqual(len(triggers), 1)
        self.assertEqual(triggers[0]["storyCount"], 3)
        self.assertEqual(len(triggers[0]["stories"]), 3)

    def test_evaluation_shape(self):
        # W6：評估結果一次給全——門檻、口徑版本、逐型計數。
        evaluation = draft_repair.systemic_fact_evaluation(
            fabricated_findings(3))
        self.assertEqual(evaluation["threshold"], 3)
        self.assertEqual(evaluation["counting"], "per-type-v1")
        self.assertEqual(evaluation["typeCounts"], {"FACT_NUMBER": 3})
        self.assertEqual(len(evaluation["triggers"]), 1)
        empty = draft_repair.systemic_fact_evaluation([])
        self.assertEqual(empty["typeCounts"], {})
        self.assertEqual(empty["triggers"], [])

    def test_threshold_matches_stats_constant(self):
        self.assertEqual(draft_repair.SYSTEMIC_SIGNATURE_MIN_STORIES, 3)


# ── main 整合測試：總閘接線 ──

class SystemicStopMainTests(MainRecordBase):
    def run_main_with_findings(self, findings):
        articles, generated = clean_edition()

        def _call_model(*args, **kwargs):
            # 模擬寫稿階段事實關在本版留下的 blocking 發現紀錄。
            un.FACT_GATE_FINDINGS.extend(copy.deepcopy(findings))
            return copy.deepcopy(generated)

        # 本 class 驗的是 enforce 模式的停發行為（2027-01-02
        # 修法包 PR-1 起預設為 record_only 止血模式，雙模式行為
        # 由 test_systemic_stop_mode 對照覆蓋）。
        return self.run_main(
            payload=(articles, generated),
            extra_patches=(
                mock.patch.object(un, "call_model",
                                  side_effect=_call_model),
                mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                                  "enforce"),))

    def run_main_with_payload_findings(self, articles, generated,
                                       findings):
        def _call_model(*args, **kwargs):
            un.FACT_GATE_FINDINGS.extend(copy.deepcopy(findings))
            return copy.deepcopy(generated)

        return self.run_main(
            payload=(articles, generated),
            extra_patches=(
                mock.patch.object(un, "call_model",
                                  side_effect=_call_model),
                mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                                  "enforce"),))

    def _record(self):
        files = self.record_files()
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_case9_three_fabricated_stops_edition(self):
        rc, out = self.run_main_with_findings(fabricated_findings(3))
        self.assertEqual(rc, 1)
        self.assertIn("系統性事實失敗", out)
        record = self._record()
        self.assertEqual(record["outcome"], "kept_previous")
        self.assertEqual(record["editionFailureCode"],
                         "SYSTEMIC_FACT_FAIL")
        self.assertFalse(record["published"])
        fail = record["systemicFactFail"]
        self.assertTrue(fail["evaluated"])
        self.assertEqual(fail["threshold"], 3)
        self.assertEqual(fail["counting"], "per-type-v1")
        self.assertEqual(fail["typeCounts"], {"FACT_NUMBER": 3})
        trigger = fail["triggers"][0]
        self.assertEqual(trigger["type"], "FACT_NUMBER")
        self.assertEqual(trigger["signature"],
                         "FACT_NUMBER|zh|FACT_NUMBER")
        self.assertEqual(trigger["storyCount"], 3)
        self.assertEqual(len(trigger["stories"]), 3)
        # 保留上一版：news.json 不落盤。
        self.assertFalse(self.news_path.exists())

    def test_two_fabricated_publishes(self):
        rc, _out = self.run_main_with_findings(fabricated_findings(2))
        self.assertEqual(rc, 0)
        record = self._record()
        self.assertTrue(record["published"])
        # 已評估、未觸發：evaluated=True、triggers 空（W4 三態）。
        fail = record["systemicFactFail"]
        self.assertTrue(fail["evaluated"])
        self.assertEqual(fail["triggers"], [])
        self.assertEqual(fail["typeCounts"], {"FACT_NUMBER": 2})
        self.assertIsNone(record["editionFailureCode"])

    def test_split_signatures_publish(self):
        findings = (fabricated_findings(2, "FACT_NUMBER")
                    + fabricated_findings(2, "FACT_TERM"))
        rc, _out = self.run_main_with_findings(findings)
        self.assertEqual(rc, 0)
        record = self._record()
        self.assertTrue(record["published"])
        self.assertEqual(record["systemicFactFail"]["triggers"], [])
        self.assertEqual(record["systemicFactFail"]["typeCounts"],
                         {"FACT_NUMBER": 2, "FACT_TERM": 2})

    def test_no_findings_record_shows_evaluated_not_triggered(self):
        rc, _out = self.run_main()
        self.assertEqual(rc, 0)
        record = self._record()
        fail = record["systemicFactFail"]
        self.assertTrue(fail["evaluated"])
        self.assertEqual(fail["triggers"], [])
        self.assertEqual(fail["typeCounts"], {})

    def test_systemic_priority_over_count_below_floor(self):
        # W4：系統性觸發與則數不足同版並存（台灣只有 3 則）→
        # 較早的則數出口不得遮蔽系統性判定，回傳碼必須是
        # SYSTEMIC_FACT_FAIL 而非 COUNT_BELOW_FLOOR。
        articles, generated = clean_edition()
        generated["stories"] = (generated["stories"][:3]
                                + generated["stories"][7:10])
        generated["spares"] = []
        rc, _out = self.run_main_with_payload_findings(
            articles, generated, fabricated_findings(3))
        self.assertEqual(rc, 1)
        record = self._record()
        self.assertEqual(record["editionFailureCode"],
                         "SYSTEMIC_FACT_FAIL")
        self.assertEqual(record["outcome"], "kept_previous")
        self.assertEqual(
            len(record["systemicFactFail"]["triggers"]), 1)
        self.assertFalse(self.news_path.exists())

    def test_systemic_priority_over_composition_block(self):
        # W4：系統性觸發與組版擋下同版並存（國際全數未證明、
        # 無備選可換、重選無解）→ 終驗擋下出口不得遮蔽系統性
        # 判定，回傳碼必須是 SYSTEMIC_FACT_FAIL。
        articles, generated = clean_edition()
        articles = articles[:14]  # 去掉備選候補，補稿無路
        for i in range(7, 14):
            generated["stories"][i] = model_item(
                articles[i], score=0, kind="none")
        generated["spares"] = []
        rc, _out = self.run_main_with_payload_findings(
            articles, generated, fabricated_findings(3))
        self.assertEqual(rc, 1)
        record = self._record()
        self.assertEqual(record["editionFailureCode"],
                         "SYSTEMIC_FACT_FAIL")
        self.assertEqual(record["outcome"], "kept_previous")
        self.assertEqual(
            len(record["systemicFactFail"]["triggers"]), 1)
        self.assertFalse(self.news_path.exists())

    def test_fact_gate_error_aborts_edition(self):
        # W9：事實關機制失效（check_draft 拋例外 → FactGateError
        # 穿透寫稿層）→ 整版中止、紀錄標 EXCEPTION_ABORT，且
        # systemicFactFail 為 None（未評估，三態之一），不得
        # 比照 Gemini 失敗降級照常出刊。
        with self.assertRaises(fact_gate.FactGateError):
            self.run_main(extra_patches=(
                mock.patch.object(
                    un, "call_model",
                    side_effect=fact_gate.FactGateError("gate broken")),))
        record = self._record()
        self.assertEqual(record["editionFailureCode"],
                         "EXCEPTION_ABORT")
        self.assertEqual(record["outcome"], "exception")
        self.assertIsNone(record["systemicFactFail"])
        self.assertFalse(self.news_path.exists())

    def test_failure_code_registered(self):
        self.assertIn("SYSTEMIC_FACT_FAIL", un.EDITION_FAILURE_CODES)


if __name__ == "__main__":
    unittest.main()
