import copy, json, re, unittest
from pathlib import Path
import build_site
from check_build import REQUIRED_FILES
from redesign_rules import publish_gate, impact_is_valid, impact_has_concrete_path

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
        # 現行版次的中文標題可能出現上面兩個寫死替換涵蓋不到的拉丁字
        # （例如 AI、Ib 型），本測試的目的是驗合規版次能過 gate，不是
        # 逐版追趕已發布標題用字，故再做一次通用清除：任何拉丁字母
        # 串一律換成中文占位字，確保合規版次的標題不含拉丁字母。
        for s in stories:
            s["title"]["zh"] = re.sub(r"[A-Za-z]+", "外文", s["title"]["zh"])
        # 同理，現行版次的國際則 impact 可能是模板推論（無具體傳導
        # 路徑），合規版次須換成帶具體路徑的寫法，與下方 none 轉換
        # 用的句子相同；gate 規則本身不動。
        for s in stories:
            imp = s.get("impact") or {}
            if str(imp.get("kind") or "") in ("direct", "indirect") \
                    and not impact_has_concrete_path(s):
                s["impact"] = {"kind": "indirect", "relevant": True,
                    "zh": "透過國際貿易市場價格傳導，影響台灣進口成本。",
                    "en": "Transmitted to Taiwan through trade market prices and import costs."}
        none_seen = 0
        for s in stories:
            if s["impact"]["kind"] == "none":
                none_seen += 1
                if none_seen > 2:
                    s["impact"] = {"kind": "indirect", "relevant": True,
                        "zh": "透過國際貿易市場價格傳導，影響台灣進口成本。",
                        "en": "Transmitted to Taiwan through trade market prices and import costs."}
        # 2026-12-26 新規則：每區每來源≤2、每分類≤2。repo 內現行版次
        # 可能是新規則上線前的版次，建構合規版次時一併裁掉超額則數
        # （每區仍保留至少 4 則，維持重點版下限）。
        from redesign_rules import zone_of
        kept, counts = [], {}
        for s in stories:
            z = zone_of(s)
            sid = str(s.get("sourceId") or (s.get("source") or {}).get("id") or "")
            cat = str((s.get("category") or {}).get("zh") or "")
            c = counts.setdefault(z, {"s": {}, "c": {}})
            if c["s"].get(sid, 0) >= 2 or c["c"].get(cat, 0) >= 2:
                continue
            c["s"][sid] = c["s"].get(sid, 0) + 1
            c["c"][cat] = c["c"].get(cat, 0) + 1
            kept.append(s)
        return kept

    def test_compliant_edition_passes(self):
        self.assertEqual(publish_gate(self._stories()), [])

    def test_latin_title_rejected(self):
        stories = self._stories()
        stories[-1]["title"]["zh"] = "竹製樂器Tirudui ped文化傳承"
        self.assertTrue(any("中文標題混英文" in e for e in publish_gate(stories)))

    def test_too_many_none_rejected(self):
        stories = self._stories()
        # 重點版則數浮動，改為把國際區全數改成 none（至少 4 則 > 上限 2）。
        from redesign_rules import zone_of
        for s in [x for x in stories if zone_of(x) == "international"]:
            s["impact"] = {"kind": "none", "relevant": False,
                "zh": "與台灣無直接傳導路徑。", "en": "No direct path to Taiwan."}
        self.assertTrue(any("超過上限2則" in e for e in publish_gate(stories)))

    def test_none_needs_reason(self):
        story = {"sourceId": "govuk", "region": "EU",
                 "impact": {"kind": "none", "relevant": False, "zh": "略", "en": "n/a"}}
        self.assertFalse(impact_is_valid(story))

if __name__ == "__main__":
    unittest.main()
