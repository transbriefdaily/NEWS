import json, tempfile, unittest
from pathlib import Path
from transbrief_v2.trial_output import write_trial_output, main
ROOT = Path(__file__).resolve().parents[1]
class TrialOutputTests(unittest.TestCase):
    def test_simulate_writes_files(self):
        bundle = json.loads((ROOT/"examples"/"preview-bundle.json").read_text())
        with tempfile.TemporaryDirectory() as d:
            rec = write_trial_output(d, "2026-12-25-simulate-test", "simulate", bundle)
            self.assertTrue(rec["simulated"]); self.assertFalse(rec["countsTowardTrial"])
            for name in ("trial-record.json","checks.json","summary.md","drafts/README.md"):
                self.assertTrue((Path(d)/name).exists(), name)
            saved = json.loads((Path(d)/"trial-record.json").read_text())
            self.assertEqual(saved["editionId"], "2026-12-25-simulate-test")
    def test_trial_skeleton_not_passed(self):
        with tempfile.TemporaryDirectory() as d:
            rec = write_trial_output(d, "2026-12-27-0700", "trial")
            self.assertFalse(rec["passed"]); self.assertTrue(rec["countsTowardTrial"])
            self.assertFalse(any(rec["checks"].values()))
    def test_cli_simulate(self):
        with tempfile.TemporaryDirectory() as d:
            rc = main(["--edition-id","x","--mode","simulate","--out",d,
                       "--bundle",str(ROOT/"examples"/"preview-bundle.json")])
            self.assertEqual(rc, 0); self.assertTrue((Path(d)/"trial-record.json").exists())
if __name__ == "__main__":
    unittest.main()
