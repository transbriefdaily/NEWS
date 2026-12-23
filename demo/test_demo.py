import os, re, unittest
import fetch_plan as fp

HERE = os.path.dirname(os.path.abspath(__file__))
PAGES = ["index.html", "today.html", "taiwan.html",
         "international.html", "yesterday.html", "support.html"]
NAV_LABELS = ["首頁", "今日重點", "台灣", "國際", "昨日短片", "支持"]


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class TestPages(unittest.TestCase):
    def test_six_pages_exist(self):
        for p in PAGES:
            self.assertTrue(os.path.exists(os.path.join(HERE, p)), p)

    def test_nav_six_labels_every_page(self):
        for p in PAGES:
            html = read(p)
            for label in NAV_LABELS:
                self.assertIn(label, html, f"{p} 缺 {label}")
            self.assertNotIn("台灣影響</a>", html)  # 不再是獨立導覽頁

    def test_taiwan_seven_cards_with_impact(self):
        html = read("taiwan.html")
        self.assertEqual(html.count('class="card"'), 7)
        self.assertEqual(html.count("台灣影響："), 7)

    def test_international_seven_cards_with_impact(self):
        html = read("international.html")
        self.assertEqual(html.count('class="card"'), 7)
        self.assertEqual(html.count("台灣影響："), 7)


class TestFetchPlan(unittest.TestCase):
    def test_staggered_taiwan_before_international(self):
        self.assertLess(fp.FETCH_OFFSET_MIN["taiwan"],
                        fp.FETCH_OFFSET_MIN["international"])
        self.assertLess(fp.FETCH_OFFSET_MIN["international"], 0)

    def test_seven_plus_seven_three_editions(self):
        jobs = fp.plan_day()
        self.assertEqual(len(jobs), 6)  # 3 版 × 2 scope
        self.assertTrue(all(j.stories == 7 for j in jobs))

    def test_flash_lite_first(self):
        self.assertIn("lite", fp.MODEL_PRIORITY[0])
        self.assertTrue(all("lite" in j.model for j in fp.plan_day()))

    def test_budget_fits_lite_not_flash(self):
        self.assertTrue(fp.fits_free_tier("gemini-flash-lite"))
        # Flash 免費約 20 次/天：含重試估計 24 次會超，證明不能主力用 Flash
        self.assertFalse(fp.fits_free_tier("gemini-flash"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
