"""Offline tests: degraded template fill when Gemini fails (2026-12-25)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import update_news as un  # noqa: E402


def cand(i, sid, region, title, desc=""):
    return {"sourceIndex": i, "sourceId": sid, "sourceName": sid,
            "region": region, "title": title, "description": desc,
            "url": "https://www.ey.gov.tw/Page/x" if region == "TW"
                   else "https://www.gov.uk/government/news/x",
            "publishedAt": "2026-12-25T10:00:00+08:00", "author": ""}


class DegradedTemplateTests(unittest.TestCase):
    def test_taiwan_template_standard_fields(self):
        item = un.template_story_item(cand(
            0, "tw_ey", "TW", "行政院發布最新措施說明",
            "行政院今日發布最新措施，相關單位配合辦理，民眾請留意時程。"))
        for f in ("title", "enTitle", "summary", "enSummary",
                  "zhContent", "enContent", "impact", "importance"):
            self.assertTrue(item[f], f)
        self.assertTrue(item["_degraded"])
        self.assertTrue(un._impact_is_valid(item["impact"], "taiwan"))
        self.assertTrue(un._is_zh_text(item["summary"]))

    def test_intl_template_honest_no_fabricated_impact(self):
        item = un.template_story_item(cand(
            1, "govuk", "GB", "Local council opens new library",
            "A local council opened a new library for residents."))
        # 影響補齊但誠實：條件式傳導＋註明原文未提台灣，不宣稱已影響。
        self.assertEqual(item["impact"]["kind"], "indirect")
        self.assertIn("原文未提台灣", item["impact"]["zh"])
        self.assertIn("尚無已確認", item["impact"]["zh"])
        self.assertIn("降級版", item["summary"])
        self.assertTrue(un._impact_is_valid(item["impact"], "international"))

    def test_language_separation_no_mixed_fields(self):
        import re
        intl = un.template_story_item(cand(
            2, "govuk", "GB", "UK raises tariffs on steel imports by 25%",
            "The government announced new tariffs on steel imports."))
        tw = un.template_story_item(cand(
            3, "tw_ey", "TW", "行政院發布最新措施說明",
            "行政院今日發布最新措施，相關單位配合辦理。"))
        for item in (intl, tw):
            for f in ("title", "summary", "zhContent"):
                self.assertIsNone(re.search(r"[A-Za-z]{2,}", item[f]), (f, item[f]))
            for f in ("enTitle", "enSummary", "enContent"):
                self.assertIsNone(re.search(r"[一-鿿]", item[f]), (f, item[f]))
            self.assertIsNone(re.search(r"[A-Za-z]{2,}", item["impact"]["zh"]))
            self.assertIsNone(re.search(r"[一-鿿]", item["impact"]["en"]))
        # 英文原文標題保留在英文欄位，中文標題為主題＋來源中文名。
        self.assertIn("tariffs", intl["enTitle"])
        self.assertIn("英國政府", intl["title"])
        self.assertIn("Executive Yuan", tw["enTitle"])

    def test_intl_impact_filled_passes_none_cap(self):
        items = [un.template_story_item(cand(
            10 + i, "govuk", "GB", f"Local story number {i} about daily life",
            "Residents gathered for a community event."))
            for i in range(7)]
        none_n = sum(1 for i in items if i["impact"]["kind"] == "none")
        self.assertLessEqual(none_n, 2)  # publish_gate 上限
        for i in items:
            self.assertTrue(un._impact_is_valid(i["impact"], "international"))

    def test_fill_skips_used_and_covers_zones(self):
        articles = ([cand(i, "tw_ey", "TW", f"台灣新聞標題第{i}則說明") for i in range(7)]
                    + [cand(10 + i, "govuk", "GB", f"World story number {i}") for i in range(7)])
        items = un.template_fill_items(articles, [{"sourceIndex": 0}])
        self.assertEqual(len(items), 13)
        self.assertNotIn(0, [i["sourceIndex"] for i in items])
        zones = [i["zone"] for i in items]
        self.assertEqual(zones.count("taiwan"), 6)
        self.assertEqual(zones.count("international"), 7)

    def test_degraded_validate_allows_none_over_cap(self):
        stories = []
        for i in range(7):
            stories.append({"sourceId": "tw_ey", "region": "TW", "zone": "taiwan",
                            "url": f"https://www.ey.gov.tw/Page/a{i}",
                            "category": {"zh": un.TOPIC_LABELS[list(un.TOPIC_LABELS)[i % 7]][0]},
                            "continent": "Asia", "country": "Taiwan",
                            "title": {"zh": f"台灣標題{i}", "en": f"Taiwan {i}"},
                            "summary": {"zh": "摘要", "en": "s"}, "content": {"zh": "內文", "en": "b"},
                            "impact": {"kind": "local", "relevant": True, "zh": "在地影響說明文字", "en": "local impact"}})
        for i in range(7):
            stories.append({"sourceId": "govuk", "region": "GB", "zone": "international",
                            "url": f"https://www.gov.uk/government/news/b{i}",
                            "category": {"zh": un.TOPIC_LABELS[list(un.TOPIC_LABELS)[i % 7]][0]},
                            "continent": ["Europe", "Asia", "Oceania"][i % 3], "country": "UK",
                            "title": {"zh": f"國際標題{i}", "en": f"World {i}"},
                            "summary": {"zh": "摘要", "en": "s"}, "content": {"zh": "內文", "en": "b"},
                            "impact": {"kind": "none", "relevant": False, "zh": "無具體路徑", "en": "none"}})
        with self.assertRaises(RuntimeError):
            un.validate_editorial_set(stories)
        # source cap 3 also applies; use degraded flag only for none cap:
        for i, s in enumerate(stories):
            s["sourceId"] = ["tw_ey", "moea", "mol", "mohw", "moe", "nstc", "moa"][i] if i < 7 else \
                            ["govuk", "nasa", "noaa", "dol", "beehive", "global_voices", "state_dept"][i - 7]
            s["url"] = ["https://www.ey.gov.tw/Page/a0","https://www.moea.gov.tw/a1",
                        "https://www.mol.gov.tw/a2","https://www.mohw.gov.tw/a3",
                        "https://www.moe.gov.tw/a4","https://www.nstc.gov.tw/a5",
                        "https://www.moa.gov.tw/a6"][i] if i < 7 else \
                       ["https://www.gov.uk/government/news/b0", "https://www.nasa.gov/b1",
                        "https://www.noaa.gov/b2", "https://www.dol.gov/b3",
                        "https://www.beehive.govt.nz/b4", "https://globalvoices.org/b5",
                        "https://www.state.gov/b6"][i - 7]
        un.validate_editorial_set(stories, allow_degraded=True)


if __name__ == "__main__":
    unittest.main()
