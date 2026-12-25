import copy, json, unittest
from pathlib import Path
import build_site
from check_build import REQUIRED_FILES
from redesign_rules import publish_gate, impact_is_valid

ROOT = Path(__file__).resolve().parent.parent

class TestPrivacyImpactTitle(unittest.TestCase):
    def test_privacy_page(self):
        html = build_site.render_privacy({"editionDate": "2026-12-25"})
        for needle in ("隱私政策", "Privacy Policy", "Google Analytics 4", "cookie",
                       "transbriefdaily@gmail.com", "Substack"):
            self.assertIn(needle, html)
        self.assertTrue((ROOT / "privacy.html").is_file())

    def test_build_copies_every_required_file(self):
        # Deploy run #314: privacy.html was required by check_build and linked
        # from every footer, but package.json build never copied it to dist/.
        build = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]["build"]
        for name in REQUIRED_FILES:
            if name.startswith("news-"):
                self.assertIn("news-*.html", build)
            else:
                self.assertIn(name, build, f"build script does not copy {name} to dist/")

    def _stories(self):
        data = json.loads((ROOT / "news.json").read_text(encoding="utf-8"))
        stories = copy.deepcopy(data["newsList"])
        # Make a compliant edition: translate Latin titles, cap none at 2.
        for s in stories:
            s["title"]["zh"] = s["title"]["zh"].replace("NASA", "美國太空總署").replace("Tirudui ped", "提魯杜伊佩德")
        none_seen = 0
        for s in stories:
            if s["impact"]["kind"] == "none":
                none_seen += 1
                if none_seen > 2:
                    s["impact"] = {"kind": "indirect", "relevant": True,
                        "zh": "透過國際貿易市場價格傳導，影響台灣進口成本。",
                        "en": "Transmitted to Taiwan through trade market prices and import costs."}
        return stories

    def test_compliant_edition_passes(self):
        self.assertEqual(publish_gate(self._stories()), [])

    def test_latin_title_rejected(self):
        stories = self._stories()
        stories[8]["title"]["zh"] = "竹製樂器Tirudui ped文化傳承"
        self.assertTrue(any("中文標題混英文" in e for e in publish_gate(stories)))

    def test_too_many_none_rejected(self):
        stories = self._stories()
        for s in stories[7:10]:
            s["impact"] = {"kind": "none", "relevant": False,
                "zh": "與台灣無直接傳導路徑。", "en": "No direct path to Taiwan."}
        self.assertTrue(any("超過上限2則" in e for e in publish_gate(stories)))

    def test_none_needs_reason(self):
        story = {"sourceId": "govuk", "region": "EU",
                 "impact": {"kind": "none", "relevant": False, "zh": "略", "en": "n/a"}}
        self.assertFalse(impact_is_valid(story))

if __name__ == "__main__":
    unittest.main()
