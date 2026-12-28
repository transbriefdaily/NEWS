import json
import unittest
from datetime import date
from pathlib import Path

from transbrief_v2.parallel_trial import (
    PENDING_APPROVALS, REQUIRED_CHECKS, RETIREMENT_PLAN, TrialRecorder,
    expected_slots, simulate_one_edition, switch_rollback_drill,
)

ALL_PASS = {c: True for c in REQUIRED_CHECKS}
ROOT = Path(__file__).resolve().parents[1]


class ParallelTrialTests(unittest.TestCase):
    def test_nine_slots_three_days(self):
        slots = expected_slots(date(2026, 12, 26))
        self.assertEqual(len(slots), 9)
        self.assertEqual(slots[0], {"date": "2026-12-26", "slot": "0700"})
        self.assertEqual(slots[-1], {"date": "2026-12-28", "slot": "1800"})

    def test_simulated_never_counts(self):
        rec = TrialRecorder(date(2026, 12, 26))
        rec.record("2026-12-26", "0700", ALL_PASS, simulated=True)
        summary = rec.summary()
        self.assertEqual(summary["recordedEditions"], 0)
        self.assertEqual(summary["simulatedEditions"], 1)
        self.assertFalse(summary["trialPassed"])

    def test_nine_of_nine_required(self):
        rec = TrialRecorder(date(2026, 12, 26))
        for s in expected_slots(date(2026, 12, 26))[:8]:
            rec.record(s["date"], s["slot"], ALL_PASS)
        self.assertFalse(rec.summary()["trialPassed"])  # 8/9 不通過
        last = expected_slots(date(2026, 12, 26))[-1]
        rec.record(last["date"], last["slot"], ALL_PASS)
        self.assertTrue(rec.summary()["trialPassed"])
        self.assertTrue(rec.summary()["readyForSwitchApproval"])

    def test_failed_edition_blocks_pass(self):
        rec = TrialRecorder(date(2026, 12, 26))
        for s in expected_slots(date(2026, 12, 26)):
            checks = dict(ALL_PASS)
            if s["slot"] == "1200":
                checks["voiceOk"] = False
            rec.record(s["date"], s["slot"], checks)
        self.assertFalse(rec.summary()["trialPassed"])

    def test_duplicate_and_out_of_window_rejected(self):
        rec = TrialRecorder(date(2026, 12, 26))
        rec.record("2026-12-26", "0700", ALL_PASS)
        with self.assertRaises(ValueError):
            rec.record("2026-12-26", "0700", ALL_PASS)
        with self.assertRaises(ValueError):
            rec.record("2026-12-30", "0700", ALL_PASS)
        with self.assertRaises(ValueError):
            rec.record("2026-12-26", "1200", {"onTime": True})

    def test_simulate_one_edition_from_preview(self):
        bundle = json.loads((ROOT / "examples" / "preview-bundle.json").read_text())
        result = simulate_one_edition(bundle)
        self.assertTrue(result["simulated"])
        # preview-bundle 是 2026-12-26「每區每來源≤2、每分類≤2」新規則
        # 之前的範例版次（台灣區健康與社會 3 則、國際區安全與外交 3 則），
        # 範例資料原樣保留；新規則下兩區檢查應為 False——斷言隨新規則
        # 語意遷移，合規版次的通過路徑由 test_source_category_cap 覆蓋。
        self.assertFalse(result["checks"]["taiwan7"])
        self.assertFalse(result["checks"]["international7"])
        self.assertIn("不是正式", result["note"])

    def test_switch_rollback_drill_offline(self):
        drill = switch_rollback_drill()
        self.assertTrue(drill["drill"])
        self.assertFalse(drill["formalSwitch"])
        self.assertTrue(drill["rollbackOk"])
        self.assertEqual(drill["current"], "old-system")

    def test_pending_approvals_and_retirement(self):
        for key in ("cloudflare_registration", "workflow_install",
                    "real_gemini_source_verify", "distribution_takeover",
                    "shorts_takeover_and_tts", "formal_switch"):
            self.assertIn(key, PENDING_APPROVALS)
        self.assertTrue(any("不刪除" in line for line in RETIREMENT_PLAN))


if __name__ == "__main__":
    unittest.main()
