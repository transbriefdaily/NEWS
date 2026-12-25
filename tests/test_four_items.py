import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import edition_ops as ops
import update_news as un

class DegradedQualityTests(unittest.TestCase):
    def test_extractive_no_midword_truncation(self):
        text = ("The rover crossed the surface of Mars slowly. "
                "It recorded 12 new images of the crater rim today. "
                "Scientists said the surface data will guide the next mission.")
        out = ops.extractive_summary(text, "Mars rover surface", max_chars=90)
        self.assertTrue(out.endswith("."))
        self.assertNotIn("surfac.", out.replace("surface.", ""))
        for sent in ops.split_sentences(out):
            self.assertIn(sent.rstrip("."), text)

    def test_term_titles_not_canned(self):
        zh = ops.zh_title_from_en("New tariff on semiconductor imports rises 25%", "金融與貿易", "美國國務院")
        self.assertIn("關稅", zh); self.assertIn("半導體", zh); self.assertIn("25%", zh)
        en = ops.en_title_from_zh("勞動部推動友善家庭照顧職場標章", "Health & society", "Ministry of Labor")
        self.assertIn("family", en.lower()); self.assertNotIn("update from", en)

    def test_weighted_category_family_not_energy(self):
        self.assertEqual(ops.weighted_category("勞動部推動友善家庭照顧職場標章", "電價與能源"), "health")
        item = un.template_story_item({"sourceId": "mol", "sourceName": "勞動部",
            "title": "勞動部推動「友善家庭照顧職場標章」號召企業留才",
            "description": "勞動部推動友善家庭照顧職場標章。企業提供家庭照顧假與彈性工時，可申請認證。共有120家企業響應。",
            "publishedAt": "2026-12-25T08:00:00+08:00", "sourceIndex": 0})
        self.assertIn("family", item["enTitle"].lower())
        self.assertTrue(item["summary"].endswith("。"))

class DedupTests(unittest.TestCase):
    HIST = [{"url": "https://example.gov/a", "title": {"zh": "行政院宣布明年最低工資調漲"},
             "summary": {"zh": "最低工資調漲，民眾受惠。"}}]
    def test_same_url_blocked(self):
        v = ops.duplicate_verdict({"url": "https://example.gov/a", "title": "別的標題"}, self.HIST)
        self.assertTrue(v["duplicate"])
    def test_similar_no_new_numbers_blocked(self):
        v = ops.duplicate_verdict({"url": "https://example.gov/b",
            "title": "行政院宣布明年最低工資調漲", "description": "最低工資調漲"}, self.HIST)
        self.assertTrue(v["duplicate"])
    def test_event_update_with_new_numbers_allowed(self):
        v = ops.duplicate_verdict({"url": "https://example.gov/c",
            "title": "行政院宣布明年最低工資調漲至29500元",
            "description": "最低工資調漲至29500元，漲幅4.08%"}, self.HIST)
        self.assertFalse(v["duplicate"]); self.assertTrue(v["is_update"])
    def test_unrelated_allowed(self):
        v = ops.duplicate_verdict({"url": "https://example.gov/d",
            "title": "NASA好奇號火星車創紀錄"}, self.HIST)
        self.assertFalse(v["duplicate"])

class RecordReportTests(unittest.TestCase):
    def _rec(self, slot, degraded):
        return ops.edition_record(date="2026-12-26", slot=slot, updated_at="x",
            source_ok=14, source_total=15, pool_taiwan=25, pool_international=35,
            selected_taiwan=7, selected_international=7, degraded_count=degraded,
            fallback_count=0, gemini_calls=10, gemini_429=1, gemini_503=2,
            duration_seconds=300, duplicates_blocked=3, event_updates=1,
            links_ok=14, links_total=14, published=True, kept_previous=False)
    def test_record_fields_and_mode(self):
        r = self._rec("07:00", 0)
        self.assertTrue(r["sevenPlusSeven"]); self.assertEqual(r["generationMode"], "normal")
        self.assertEqual(self._rec("12:00", 14)["generationMode"], "degraded")
        self.assertEqual(self._rec("18:00", 3)["generationMode"], "mixed")
        for k in ("sourceOk","poolTaiwan","gemini429","duplicatesBlocked","linksOk","mobileChecked","voiceChecked"):
            self.assertIn(k, r)
    def test_daily_report(self):
        md = ops.daily_trial_report("2026-12-26",
            [self._rec("07:00",0), self._rec("12:00",14), self._rec("18:00",3)])
        self.assertIn("試運日報 2026-12-26", md)
        self.assertIn("成功發布 3 版", md)
        self.assertIn("| 12:00 |", md)
    def test_slot(self):
        self.assertEqual(ops.slot_for_hour(7), "07:00")
        self.assertEqual(ops.slot_for_hour(12), "12:00")
        self.assertEqual(ops.slot_for_hour(18), "18:00")

if __name__ == "__main__":
    unittest.main()
