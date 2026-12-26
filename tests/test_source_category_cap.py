"""單一來源／單一分類不得占滿一區（2026-12-26 站主規則）。

同一區內：同一來源最多 2 則、同一分類最多 2 則，每區分別計算。
publish_gate（redesign_rules）、validate_editorial_set（update_news）、
validate_news 與 check_build 四個入口共用同一套邏輯，結果必須一致。
池子不夠時寧可出重點版（每區 4 則起），不放寬這條上限。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import check_build
import redesign_rules
import update_news as un
import validate_news

CATS = redesign_rules.CATEGORIES
# CATS: 安全與外交 / 能源與物價 / 金融與貿易 / 科技與供應鏈 /
#       氣候與災害 / 健康與社會 / 文化與生活

TW_BASE = {
    "tw_ey": "https://www.ey.gov.tw/Page/a",
    "moea": "https://www.moea.gov.tw/Mns/news/b",
    "mohw": "https://www.mohw.gov.tw/cp-c",
    "moe": "https://www.moe.gov.tw/News/d",
    "moa": "https://www.moa.gov.tw/news/e",
    "mol": "https://www.mol.gov.tw/news/f",
    "nstc": "https://www.nstc.gov.tw/news/g",
}
INTL_BASE = {
    "govuk": ("https://www.gov.uk/government/news/a", "GB", "Europe"),
    "nasa": ("https://www.nasa.gov/news/a", "US", "North America"),
    "state_dept": ("https://www.state.gov/press/a", "US", "North America"),
    "beehive": ("https://www.beehive.govt.nz/releases/a", "NZ", "Oceania"),
    "noaa": ("https://www.noaa.gov/news/a", "US", "North America"),
    "dol": ("https://www.dol.gov/news/a", "US", "North America"),
    "global_voices": ("https://globalvoices.org/2026/12/26/a", "GLOBAL", "Global"),
}


def ed_story(zone, sid, cat, seq):
    """validate_editorial_set 用：真實來源 id 與對應網域。"""
    if zone == "taiwan":
        url = f"{TW_BASE[sid]}{seq}"
        region, continent = "TW", "Asia"
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        base, region, continent = INTL_BASE[sid]
        url = f"{base}{seq}"
        impact = {"kind": "indirect", "relevant": True,
                  "zh": "透過進口價格傳導到台灣成本，影響誰何時做什麼。",
                  "en": "Transmitted to Taiwan via import prices."}
    return {
        "sourceId": sid, "region": region, "zone": zone, "url": url,
        "category": {"zh": cat, "en": "Category"},
        "continent": continent, "country": "",
        "title": {"zh": f"標題{seq}", "en": f"Title {seq}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact,
    }


def ed_zone(zone, spec):
    """spec: [(sourceId, category), ...]，回傳該區故事 list。"""
    return [ed_story(zone, sid, cat, i) for i, (sid, cat) in enumerate(spec)]


def gate_story(zone, sid, cat, seq):
    """publish_gate / validate_news / check_build 用（含 source 物件）。"""
    story = ed_story(zone, sid, cat, seq)
    story.update({
        "id": f"s{zone}-{seq}",
        "source": {
            "id": sid, "name": f"Source {sid}",
            "url": story["url"],
            "publishedAt": "2026-12-26T06:00:00+08:00",
            "accessedAt": "2026-12-26T06:30:00+08:00",
            "status": "verified", "license": "Test licence",
            "licenseUrl": "https://www.nasa.gov/", "attribution": "Source",
        },
        "editorial": {"verified": True},
    })
    return story


def gate_zone(zone, spec):
    return [gate_story(zone, sid, cat, i) for i, (sid, cat) in enumerate(spec)]


def payload(tw_spec, intl_spec):
    return {
        "editionDate": "2026-12-26",
        "updatedAt": "2026-12-26T07:00:00+08:00",
        "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "hook": "本版重點",
        "newsList": gate_zone("taiwan", tw_spec) + gate_zone("international", intl_spec),
        "taiwanImpact": {k: "【間接影響】測試" for k in
                         ("security", "energy", "finance", "tech", "conclusion")},
        "fallbackCount": 0,
    }


# 合規基準：每區 7 則，來源與分類分布都是 2,2,2,1
TW_OK = [("tw_ey", CATS[0]), ("tw_ey", CATS[0]),
         ("moea", CATS[1]), ("moea", CATS[1]),
         ("mohw", CATS[2]), ("mohw", CATS[2]),
         ("moe", CATS[3])]
INTL_OK = [("govuk", CATS[4]), ("govuk", CATS[4]),
           ("nasa", CATS[5]), ("nasa", CATS[5]),
           ("state_dept", CATS[6]), ("state_dept", CATS[6]),
           ("beehive", CATS[0])]


def check_build_errors(tw_spec, intl_spec):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dist = root / "dist"
        dist.mkdir()
        for name in check_build.REQUIRED_FILES:
            if name.endswith(".html"):
                (dist / name).write_text(
                    "<title>t</title><div class='watermark'></div>"
                    "<a href=\"yesterday.html\">昨日短片</a>"
                    + "".join(f'<a href="https://{m}">x</a>'
                              for m in check_build.SOCIAL_MARKERS),
                    encoding="utf-8")
            elif name != "news.json":
                (dist / name).write_text("x", encoding="utf-8")
        data = payload(tw_spec, intl_spec)
        (dist / "news.json").write_text(json.dumps(data), encoding="utf-8")
        (root / "news.json").write_text(json.dumps(data), encoding="utf-8")
        errors, _warnings = check_build.check(dist, root / "news.json")
        return errors


class SourceCapTests(unittest.TestCase):
    def test_three_same_source_in_one_zone_blocked_everywhere(self):
        tw = [("tw_ey", CATS[0]), ("tw_ey", CATS[1]), ("tw_ey", CATS[2]),
              ("moea", CATS[3]), ("mohw", CATS[4]), ("moe", CATS[5]),
              ("mol", CATS[6])]
        stories = ed_zone("taiwan", tw) + ed_zone("international", INTL_OK)
        with self.assertRaises(RuntimeError) as ctx:
            un.validate_editorial_set(stories)
        self.assertIn("來源集中度", str(ctx.exception))

        gate = gate_zone("taiwan", tw) + gate_zone("international", INTL_OK)
        errors = redesign_rules.publish_gate(gate)
        self.assertTrue(any("來源集中度" in e and "台灣區" in e for e in errors), errors)
        errors = validate_news.validate(payload(tw, INTL_OK))
        self.assertTrue(any("來源集中度" in e for e in errors), errors)
        errors = check_build_errors(tw, INTL_OK)
        self.assertTrue(any("來源集中度" in e for e in errors), errors)

    def test_source_cap_is_per_zone_not_per_edition(self):
        # 同一來源台灣 2 則 + 國際 2 則（整版 4 則）不算超標：
        # 上限是每區分別算，不是整版合計。
        tw = [("tw_ey", CATS[0]), ("tw_ey", CATS[1]),
              ("moea", CATS[2]), ("mohw", CATS[3]),
              ("moe", CATS[4]), ("mol", CATS[5]), ("nstc", CATS[6])]
        intl = [("nasa", CATS[0]), ("nasa", CATS[1]),
                ("govuk", CATS[2]), ("noaa", CATS[3]),
                ("dol", CATS[4]), ("beehive", CATS[5]),
                ("state_dept", CATS[6])]
        stories = ed_zone("taiwan", tw) + ed_zone("international", intl)
        un.validate_editorial_set(stories)
        gate = gate_zone("taiwan", tw) + gate_zone("international", intl)
        self.assertEqual(redesign_rules.publish_gate(gate), [])


class CategoryCapTests(unittest.TestCase):
    def test_three_same_category_in_one_zone_blocked_everywhere(self):
        intl = [("govuk", CATS[0]), ("nasa", CATS[0]), ("noaa", CATS[0]),
                ("state_dept", CATS[1]), ("beehive", CATS[2]),
                ("dol", CATS[3]), ("global_voices", CATS[4])]
        stories = ed_zone("taiwan", TW_OK) + ed_zone("international", intl)
        with self.assertRaises(RuntimeError) as ctx:
            un.validate_editorial_set(stories)
        self.assertIn("分類集中度", str(ctx.exception))

        gate = gate_zone("taiwan", TW_OK) + gate_zone("international", intl)
        errors = redesign_rules.publish_gate(gate)
        self.assertTrue(any("分類集中度" in e and "國際區" in e for e in errors), errors)
        errors = validate_news.validate(payload(TW_OK, intl))
        self.assertTrue(any("分類集中度" in e for e in errors), errors)
        errors = check_build_errors(TW_OK, intl)
        self.assertTrue(any("分類集中度" in e for e in errors), errors)


class DistributionPassTests(unittest.TestCase):
    def test_2221_distribution_passes_everywhere(self):
        stories = ed_zone("taiwan", TW_OK) + ed_zone("international", INTL_OK)
        un.validate_editorial_set(stories)
        gate = gate_zone("taiwan", TW_OK) + gate_zone("international", INTL_OK)
        self.assertEqual(redesign_rules.publish_gate(gate), [])
        self.assertEqual(validate_news.validate(payload(TW_OK, INTL_OK)), [])
        errors = check_build_errors(TW_OK, INTL_OK)
        self.assertFalse(any("集中度" in e for e in errors), errors)

    def test_focused_four_with_two_same_source_passes(self):
        # 重點版每區 4 則，其中同來源 2 則、同分類 2 則：可過，不必放寬。
        tw = [("tw_ey", CATS[0]), ("tw_ey", CATS[0]),
              ("moea", CATS[1]), ("mohw", CATS[2])]
        intl = [("govuk", CATS[4]), ("govuk", CATS[4]),
                ("nasa", CATS[5]), ("beehive", CATS[6])]
        stories = ed_zone("taiwan", tw) + ed_zone("international", intl)
        un.validate_editorial_set(stories)
        gate = gate_zone("taiwan", tw) + gate_zone("international", intl)
        self.assertEqual(redesign_rules.publish_gate(gate), [])
        self.assertEqual(validate_news.validate(payload(tw, intl)), [])


if __name__ == "__main__":
    unittest.main()
