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
                # gate 計分以 taiwanScore 欄位優先：改寫 kind 時若原本
                # 帶分數欄位，須同步成新 kind 的對應分數（indirect=1），
                # 否則加工會製造出寫稿層不會產生的 kind／分數脫節資料。
                if "taiwanScore" in s:
                    s["taiwanScore"] = 1
        none_seen = 0
        for s in stories:
            if (s.get("impact") or {}).get("kind") == "none":
                none_seen += 1
                if none_seen > 2:
                    s["impact"] = {"kind": "indirect", "relevant": True,
                        "zh": "透過國際貿易市場價格傳導，影響台灣進口成本。",
                        "en": "Transmitted to Taiwan through trade market prices and import costs."}
                    # 同上：改寫 kind 時同步分數（indirect=1），否則原本
                    # 的 0 分會被 gate 優先讀取，合規版仍被計成無影響，
                    # none 上限裁切等於沒裁（資料相依誤殺）。
                    if "taiwanScore" in s:
                        s["taiwanScore"] = 1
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
        intl = [x for x in stories if zone_of(x) == "international"]
        # 前提不足（國際區不到 3 則）時直接講清楚，不要默默假失敗。
        self.assertGreaterEqual(len(intl), 3)
        for s in intl:
            s["impact"] = {"kind": "none", "relevant": False,
                "zh": "與台灣無直接傳導路徑。", "en": "No direct path to Taiwan."}
            # gate 的無影響計數以 taiwanScore 欄位優先（欄位在就讀欄位）；
            # 翻成 none 時須同步分數為 0，與寫稿層不變量 kind=none ⇔
            # score=0 一致，否則 AI 稿帶著 1–3 分會讓計數永遠不到上限、
            # 本測試的結果取決於當天資料是人工版還是 AI 版（run #120）。
            s["taiwanScore"] = 0
            # gate 計數排除 degraded 稿（降級版豁免）；本測試要驗的是
            # 上限本身，翻版時須一併解除降級標記，翻出來的稿才計數，
            # 否則當天資料是降級版時計數同樣永遠不到上限。
            s.pop("degraded", None)
        errors = publish_gate(stories)
        self.assertTrue(
            any("國際區未證明與台灣有關" in e and "超過上限2則" in e for e in errors),
            errors)

    def test_none_needs_reason(self):
        story = {"sourceId": "govuk", "region": "EU",
                 "impact": {"kind": "none", "relevant": False, "zh": "略", "en": "n/a"}}
        self.assertFalse(impact_is_valid(story))

if __name__ == "__main__":
    unittest.main()
