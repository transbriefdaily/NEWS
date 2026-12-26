"""彈性出刊門檻（2026-12-26 站主批准）：每區目標 7 則、最低 4 則。

完整版 7+7 與重點版（每區 4–7）都可出刊；任一區低於 4 或超過 7 擋下。
品質門檻不因縮版放寬：去重、假連結、紅燈授權、分類在新制下照常生效。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import check_build
import edition_ops
import redesign_rules
import update_news as un
import validate_news

CATEGORIES = redesign_rules.CATEGORIES
CONTINENTS = ["Asia", "Europe", "North America", "Oceania", "Global"]


# ------------------------------------------------- publish_gate / validate 用
def gate_story(index, zone):
    taiwan = zone == "taiwan"
    return {
        "id": f"s{index}",
        "sourceId": f"src{index}",
        "zone": zone,
        "region": "TW" if taiwan else "US",
        "url": f"https://www.nasa.gov/news/{index}",
        "category": {"zh": CATEGORIES[index % 7], "en": "Category"},
        "continent": "Asia" if taiwan else CONTINENTS[index % 5],
        "country": "Taiwan" if taiwan else "United States",
        "impact": {
            "kind": "local" if taiwan else "indirect",
            "zh": "在地影響完整說明" if taiwan else "透過供應鏈傳導到台灣",
            "en": "Complete local impact" if taiwan else "Transmitted to Taiwan through supply chains",
            "relevant": True,
        },
        "title": {"zh": f"標題{index}", "en": f"Title {index}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "source": {
            "id": f"src{index}", "name": f"Source {index}",
            "url": f"https://www.nasa.gov/news/{index}",
            "publishedAt": "2026-12-26T06:00:00+08:00",
            "accessedAt": "2026-12-26T06:30:00+08:00",
            "status": "verified", "license": "Test licence",
            "licenseUrl": "https://www.nasa.gov/", "attribution": "Source",
        },
        "editorial": {"verified": True},
    }


def gate_stories(tw, intl):
    return ([gate_story(i, "taiwan") for i in range(tw)]
            + [gate_story(100 + i, "international") for i in range(intl)])


def payload(tw, intl):
    return {
        "editionDate": "2026-12-26",
        "updatedAt": "2026-12-26T07:00:00+08:00",
        "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "hook": "本版重點",
        "newsList": gate_stories(tw, intl),
        "taiwanImpact": {k: "【間接影響】測試" for k in
                         ("security", "energy", "finance", "tech", "conclusion")},
        "fallbackCount": 0,
    }


# ------------------------------------------------- validate_editorial_set 用
TW_SOURCES = [
    ("tw_ey", "https://www.ey.gov.tw/Page/a"),
    ("moea", "https://www.moea.gov.tw/Mns/news/b"),
    ("mohw", "https://www.mohw.gov.tw/cp-c"),
    ("moe", "https://www.moe.gov.tw/News/d"),
    ("moa", "https://www.moa.gov.tw/news/e"),
    ("mol", "https://www.mol.gov.tw/news/f"),
    ("nstc", "https://www.nstc.gov.tw/news/g"),
]
INTL_SOURCES = [
    ("govuk", "https://www.gov.uk/government/news/a", "GB", "Europe"),
    ("nasa", "https://www.nasa.gov/news/a", "US", "North America"),
    ("state_dept", "https://www.state.gov/press/a", "US", "North America"),
    ("beehive", "https://www.beehive.govt.nz/releases/a", "NZ", "Oceania"),
    ("noaa", "https://www.noaa.gov/news/a", "US", "North America"),
    ("dol", "https://www.dol.gov/news/a", "US", "North America"),
    ("global_voices", "https://globalvoices.org/2026/12/26/a", "GLOBAL", "Global"),
]


def editorial_story(index, zone):
    if zone == "taiwan":
        sid, base = TW_SOURCES[index % len(TW_SOURCES)]
        region, continent = "TW", "Asia"
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        sid, base, region, continent = INTL_SOURCES[index % len(INTL_SOURCES)]
        impact = {"kind": "indirect", "relevant": True,
                  "zh": "透過進口價格傳導到台灣成本，影響誰何時做什麼。",
                  "en": "Transmitted to Taiwan via import prices."}
    url = f"{base}{index}"
    return {
        "sourceId": sid, "region": region, "zone": zone, "url": url,
        "category": {"zh": CATEGORIES[index % 7], "en": "Category"},
        "continent": continent, "country": "",
        "title": {"zh": f"標題{index}", "en": f"Title {index}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact,
    }


def editorial_stories(tw, intl):
    return ([editorial_story(i, "taiwan") for i in range(tw)]
            + [editorial_story(100 + i, "international") for i in range(intl)])


class PublishGateFlexibleTests(unittest.TestCase):
    def test_full_and_focused_pass(self):
        for tw, intl in ((7, 7), (5, 6), (4, 4), (7, 4), (4, 7)):
            self.assertEqual(redesign_rules.publish_gate(gate_stories(tw, intl)), [],
                             f"{tw}+{intl} 應可出刊")

    def test_below_min_and_over_cap_rejected(self):
        for tw, intl, needle in ((3, 7, "台灣區"), (7, 3, "國際區"), (8, 4, "台灣區")):
            errors = redesign_rules.publish_gate(gate_stories(tw, intl))
            self.assertTrue(any(needle in e for e in errors),
                            f"{tw}+{intl} 應被擋下：{errors}")


class ValidateNewsFlexibleTests(unittest.TestCase):
    def test_full_and_focused_pass(self):
        for tw, intl in ((7, 7), (5, 6), (4, 4)):
            self.assertEqual(validate_news.validate(payload(tw, intl)), [],
                             f"{tw}+{intl} 應通過驗證")

    def test_below_min_and_over_cap_rejected(self):
        for tw, intl in ((3, 7), (7, 3), (8, 4)):
            errors = validate_news.validate(payload(tw, intl))
            self.assertTrue(errors, f"{tw}+{intl} 應被驗證擋下")


class EditorialSetFlexibleTests(unittest.TestCase):
    def test_full_and_focused_pass(self):
        for tw, intl in ((7, 7), (5, 6), (4, 4)):
            un.validate_editorial_set(editorial_stories(tw, intl))

    def test_below_min_and_over_cap_rejected(self):
        for tw, intl in ((3, 7), (7, 3), (8, 6)):
            with self.assertRaises(RuntimeError, msg=f"{tw}+{intl} 應被擋下"):
                un.validate_editorial_set(editorial_stories(tw, intl))


class CheckBuildFlexibleTests(unittest.TestCase):
    def _run_check(self, tw, intl):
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
            data = payload(tw, intl)
            (dist / "news.json").write_text(json.dumps(data), encoding="utf-8")
            (root / "news.json").write_text(json.dumps(data), encoding="utf-8")
            return check_build.check(dist, root / "news.json")

    def test_focused_edition_has_no_zone_error(self):
        errors, _ = self._run_check(5, 6)
        self.assertFalse(any("必須台灣7+國際7" in e for e in errors), errors)

    def test_below_min_and_over_cap_have_zone_error(self):
        for tw, intl in ((3, 7), (8, 4)):
            errors, _ = self._run_check(tw, intl)
            self.assertTrue(any("必須台灣7+國際7" in e for e in errors),
                            f"{tw}+{intl} 應被擋下：{errors}")


class EditionRecordSizeTests(unittest.TestCase):
    def _record(self, tw, intl):
        return edition_ops.edition_record(
            date="2026-12-26", slot="07:00", updated_at="x",
            source_ok=1, source_total=1, pool_taiwan=9, pool_international=9,
            selected_taiwan=tw, selected_international=intl,
            degraded_count=0, fallback_count=0, gemini_calls=0, gemini_429=0,
            gemini_503=0, duration_seconds=1.0, duplicates_blocked=0,
            event_updates=0, links_ok=tw + intl, links_total=tw + intl,
            published=True, kept_previous=False)

    def test_full_marked_full(self):
        r = self._record(7, 7)
        self.assertEqual(r["editionSize"], "full")
        self.assertTrue(r["sevenPlusSeven"])

    def test_focused_marked_focused(self):
        for tw, intl in ((5, 6), (4, 4)):
            r = self._record(tw, intl)
            self.assertEqual(r["editionSize"], "focused")
            self.assertFalse(r["sevenPlusSeven"])


class QualityNotRelaxedTests(unittest.TestCase):
    """縮版不放寬品質：去重、假連結、紅燈授權在重點版照常擋下。"""

    def test_duplicate_url_blocked_in_focused(self):
        stories = gate_stories(4, 4)
        stories[5]["url"] = stories[0]["url"]
        stories[5]["source"]["url"] = stories[0]["url"]
        errors = redesign_rules.publish_gate(stories)
        self.assertTrue(any("原文網址重複" in e for e in errors), errors)

    def test_red_source_blocked_in_focused(self):
        stories = gate_stories(4, 4)
        stories[6]["sourceId"] = "voa"
        stories[6]["source"]["id"] = "voa"
        stories[6]["url"] = "https://www.voanews.com/a/1"
        stories[6]["source"]["url"] = "https://www.voanews.com/a/1"
        errors = redesign_rules.publish_gate(stories)
        self.assertTrue(any("紅燈" in e for e in errors), errors)

    def test_fake_link_host_mismatch_blocked_in_focused(self):
        stories = editorial_stories(4, 4)
        stories[5]["url"] = "https://www.nasa.gov/news/mismatch"  # govuk 卻連 nasa
        with self.assertRaises(RuntimeError):
            un.validate_editorial_set(stories)

    def test_cross_edition_dedupe_still_blocks(self):
        history = [{"url": "https://www.ey.gov.tw/Page/old",
                    "title": {"zh": "舊標題示範", "en": "Old"}}]
        verdict = edition_ops.duplicate_verdict(
            {"url": "https://www.ey.gov.tw/Page/old", "title": "新標題"}, history)
        self.assertTrue(verdict["duplicate"])


if __name__ == "__main__":
    unittest.main()
