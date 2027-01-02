"""G2 模式開關（2027-01-02 事實閘門修法包 PR-2・站主核准）。

SYSTEMIC_STOP_MODE 兩種模式的行為對照：
- record_only（PR-2 出廠預設・影子期）：系統性評估照常計算、照常寫入
  出刊紀錄（triggers／typeCounts 全保留，另加 stopMode 與
  stopSuppressed 標記），但不回傳停發效果——同版有 3 則同型
  blocking 發現也照常出刊。逐則 blocking 不受影響（本測試的
  發現是直接注入 FACT_GATE_FINDINGS 的紀錄，驗的是判定點接線；
  逐則出生閘門行為由 test_fact_gate／test_systemic_fact_stop
  覆蓋）。
- enforce：行為與 2027-01-01 定案版完全一致——同型 ≥3 則不同
  故事即整版停發、保留上一版（test_systemic_fact_stop 已在
  enforce 下全套覆蓋，本檔只補一支對照）。
武裝條件：重放（壞狀態基線）通過＋移植後影子量測通過＋站主
核准，才由後續一步改回 enforce（定版規格 G2 節・兩段式）。
本檔把「出廠預設＝record_only」釘住；武裝那一步須同步改釘。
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
import update_news as un  # noqa: E402
from test_edition_records import MainRecordBase  # noqa: E402
from test_systemic_fact_stop import fabricated_findings  # noqa: E402


class StopModeUnitTests(unittest.TestCase):
    def test_default_mode_is_record_only(self):
        # PR-2 出廠狀態：影子期 record_only。刻意釘住——武裝
        # 改回 enforce 的那一步必須同步改本測試，逼施工者在
        # PR 裡出示武裝條件證據，不讓開關被無聲翻動。
        self.assertEqual(draft_repair.SYSTEMIC_STOP_MODE,
                         "record_only")
        self.assertFalse(draft_repair.systemic_stop_enforced())

    def test_record_only_evaluation_marks_suppressed(self):
        with mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                               "record_only"):
            evaluation = draft_repair.systemic_fact_evaluation(
                fabricated_findings(3))
        self.assertEqual(len(evaluation["triggers"]), 1)
        self.assertEqual(evaluation["typeCounts"], {"FACT_NUMBER": 3})
        self.assertEqual(evaluation["stopMode"], "record_only")
        self.assertTrue(evaluation["stopSuppressed"])

    def test_enforce_evaluation_not_suppressed(self):
        with mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                               "enforce"):
            evaluation = draft_repair.systemic_fact_evaluation(
                fabricated_findings(3))
            self.assertTrue(draft_repair.systemic_stop_enforced())
        self.assertEqual(len(evaluation["triggers"]), 1)
        self.assertEqual(evaluation["stopMode"], "enforce")
        self.assertFalse(evaluation["stopSuppressed"])

    def test_record_only_no_triggers_not_suppressed(self):
        with mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                               "record_only"):
            evaluation = draft_repair.systemic_fact_evaluation(
                fabricated_findings(2))
        self.assertEqual(evaluation["triggers"], [])
        self.assertFalse(evaluation["stopSuppressed"])


class StopModeMainTests(MainRecordBase):
    def _run(self, findings, mode=None):
        from test_edition_records import clean_edition
        articles, generated = clean_edition()
        self._generated = generated

        def _call_model(*args, **kwargs):
            un.FACT_GATE_FINDINGS.extend(copy.deepcopy(findings))
            return copy.deepcopy(generated)

        patches = [mock.patch.object(un, "call_model",
                                     side_effect=_call_model)]
        if mode is not None:
            patches.append(mock.patch.object(
                draft_repair, "SYSTEMIC_STOP_MODE", mode))
        return self.run_main(payload=(articles, generated),
                             extra_patches=tuple(patches))

    def _record(self):
        files = self.record_files()
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_record_only_publishes_but_records_triggers(self):
        rc, out = self._run(fabricated_findings(3), mode="record_only")
        self.assertEqual(rc, 0)
        self.assertIn("record_only", out)
        record = self._record()
        self.assertTrue(record["published"])
        self.assertIsNone(record["editionFailureCode"])
        fail = record["systemicFactFail"]
        self.assertTrue(fail["evaluated"])
        self.assertEqual(fail["stopMode"], "record_only")
        self.assertTrue(fail["stopSuppressed"])
        self.assertEqual(fail["typeCounts"], {"FACT_NUMBER": 3})
        self.assertEqual(len(fail["triggers"]), 1)
        self.assertEqual(fail["triggers"][0]["storyCount"], 3)
        # 照常出刊：news.json 有落盤。
        self.assertTrue(self.news_path.exists())

    def test_default_mode_is_record_only_in_main(self):
        # 不給 mode＝用程式出廠預設（PR-2 影子期 record_only）：
        # 照常出刊，triggers 照樣寫進紀錄。
        rc, _out = self._run(fabricated_findings(3))
        self.assertEqual(rc, 0)
        record = self._record()
        self.assertTrue(record["published"])
        self.assertEqual(
            record["systemicFactFail"]["stopMode"], "record_only")
        self.assertTrue(record["systemicFactFail"]["stopSuppressed"])

    def test_enforce_still_stops(self):
        rc, _out = self._run(fabricated_findings(3), mode="enforce")
        self.assertEqual(rc, 1)
        record = self._record()
        self.assertFalse(record["published"])
        self.assertEqual(record["editionFailureCode"],
                         "SYSTEMIC_FACT_FAIL")
        fail = record["systemicFactFail"]
        self.assertEqual(fail["stopMode"], "enforce")
        self.assertFalse(fail["stopSuppressed"])
        self.assertFalse(self.news_path.exists())


if __name__ == "__main__":
    unittest.main()
