import json, tempfile, unittest
from datetime import date
from pathlib import Path
from transbrief_v2.real_trial import run_drill, run_prep, run_gemini
class RealTrialTests(unittest.TestCase):
    def test_drill_rollback_ok_no_formal_switch(self):
        with tempfile.TemporaryDirectory() as d:
            s=run_drill(Path(d)); self.assertTrue(s["passed"]); self.assertFalse(s["formalSwitch"])
            self.assertTrue((Path(d)/"switch-rollback-drill.json").exists())
    def test_prep_nine_slots(self):
        with tempfile.TemporaryDirectory() as d:
            s=run_prep(Path(d), date(2026,12,27))
            self.assertEqual(s["editions"],9); self.assertTrue(s["passed"])
            self.assertEqual(s["slots"][0],{"date":"2026-12-27","slot":"0700"})
    def test_gemini_without_key_fails_honestly(self):
        import os
        old=os.environ.pop("GEMINI_API_KEY",None)
        try:
            with tempfile.TemporaryDirectory() as d:
                s=run_gemini(Path(d),"v2/data/sources.json","x")
                self.assertFalse(s["passed"]); self.assertIn("未設定",s["error"])
        finally:
            if old: os.environ["GEMINI_API_KEY"]=old
if __name__=="__main__": unittest.main()
