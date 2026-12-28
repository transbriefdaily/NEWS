import json, tempfile, unittest
from datetime import date
from pathlib import Path
from transbrief_v2.real_trial import run_drill, run_prep, run_gemini, PREFERRED, discover_models
class RealTrialTests(unittest.TestCase):
    def test_preferred_models_synced_with_main_pr47_lite_only(self):
        # 2026-12-28 同步：新手版 PR #47（merge b6278cc）站主決策
        # Lite-only，v2 清單改為完全相同的 5 項與順序；高價模型
        # （gemini-4-hydrogen、gemini-3.8-flash、gemini-3.6-flash、
        # gemini-3-flash-preview、gemini-flash-latest）全數剃除。
        # 2.5 在本專案 generateContent 回 404，只作名單最後的休眠
        # 後備，第一優先為實測可用的 3.5-flash-lite。
        self.assertEqual(PREFERRED, (
            "gemini-3.5-flash-lite", "gemini-flash-lite-latest",
            "gemini-3.1-flash-lite-preview", "gemini-3.1-flash-lite",
            "gemini-2.5-flash-lite"))
    def test_preferred_excludes_expensive_models(self):
        for name in ("gemini-3.8-flash", "gemini-3.6-flash",
                     "gemini-4-hydrogen", "gemini-flash-latest",
                     "gemini-3-flash-preview"):
            self.assertNotIn(name, PREFERRED)
    def test_discovery_never_adds_expensive_models(self):
        from unittest import mock
        payload = {"models": [
            {"name": "models/gemini-3.5-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.8-flash",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-flash-latest",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9.9-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
        ]}
        class _Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(payload).encode("utf-8")
        with mock.patch("transbrief_v2.real_trial.urllib.request.urlopen",
                        return_value=_Resp()):
            models = discover_models("fake-key")
        for name in ("gemini-3.8-flash", "gemini-3.6-flash",
                     "gemini-4-hydrogen", "gemini-flash-latest",
                     "gemini-3-flash-preview"):
            self.assertNotIn(name, models)
        self.assertIn("gemini-9.9-flash-lite", models)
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
