import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safeguards as sg
class SafeguardsTests(unittest.TestCase):
    def test_degraded_no_social_no_shorts(self):
        f = sg.distribution_flags([{"degraded": True}])
        self.assertFalse(f["socialAutoPost"]); self.assertFalse(f["shortsAutoMake"])
        self.assertTrue(sg.distribution_flags([{}])["socialAutoPost"])
    def test_fact_check(self):
        self.assertEqual(sg.fact_check_numbers_dates("漲47%，12月25日", "漲47% 12月25日"), [])
        self.assertTrue(sg.fact_check_numbers_dates("漲99%", "漲47%"))
    def test_retry_no_duplicate_edition(self):
        self.assertTrue(sg.already_published("2026-12-26", "07:00", ["2026-12-26-0700"]))
        self.assertFalse(sg.already_published("2026-12-26", "12:00", ["2026-12-26-0700"]))
        for s in sg.SCHEDULE_SLOTS:
            self.assertNotEqual(s["fetch"].split(":")[1], "00")
    def test_thresholds_separate(self):
        self.assertEqual(sg.WEBSITE_REQUIRED["taiwan"], 7)
        self.assertFalse(sg.shorts_eligible(5)); self.assertTrue(sg.shorts_eligible(6))
    def test_alert_kill_quota_youtube(self):
        self.assertTrue(sg.alert_payload("degraded", "x")["notifyOwner"])
        os.environ["TRANSBRIEF_STOP"] = "1"
        try: self.assertTrue(sg.kill_switch_on("/tmp"))
        finally: del os.environ["TRANSBRIEF_STOP"]
        self.assertFalse(sg.quota_record(10, 2, 3)["paidRisk"])
        self.assertIn("譯界簡報", sg.youtube_script_line())
if __name__ == "__main__":
    unittest.main()
