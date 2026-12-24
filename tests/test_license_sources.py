import copy
import json
import unittest
from pathlib import Path

import update_news as un
from redesign_rules import publish_gate
from validate_news import validate

ROOT = Path(__file__).resolve().parent.parent


class LicenseCleanupTest(unittest.TestCase):
    def test_no_red_sources_in_catalog(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertTrue(ids.isdisjoint(un.RED_LICENSE_SOURCE_IDS))
        for host in un.ALLOWED_SOURCE_HOSTS:
            self.assertFalse(
                any(host == h or host.endswith("." + h) for h in un.RED_LICENSE_HOSTS),
                host,
            )

    def test_every_catalog_source_has_metadata(self):
        for source in un.SOURCE_CATALOG:
            meta = un.license_metadata(source["id"])
            self.assertIn(meta["tier"], ("green", "yellow"), source["id"])
            self.assertTrue(meta["license_url"].startswith("https://"), source["id"])

    def test_un_news_removed(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertTrue(ids.isdisjoint({"un_news", "un_europe", "un_africa"}))
        self.assertNotIn("news.un.org", un.ALLOWED_SOURCE_HOSTS)
        for sid in ("un_news", "un_europe", "un_africa"):
            self.assertEqual(un.license_tier(sid), "red")
            self.assertEqual(un.license_metadata(sid)["action"], "disabled")
        for group in un.SOURCE_FALLBACK_GROUPS.values():
            self.assertTrue(set(group).isdisjoint(
                {"un_news", "un_europe", "un_africa"}))

    def test_voa_removed(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertNotIn("voa", ids)
        self.assertNotIn("voanews.com", un.ALLOWED_SOURCE_HOSTS)
        self.assertIn("voa", un.RED_LICENSE_SOURCE_IDS)
        self.assertIn("voanews.com", un.RED_LICENSE_HOSTS)
        self.assertEqual(un.license_tier("voa"), "red")
        self.assertEqual(un.license_metadata("voa")["action"], "disabled")
        for group in un.SOURCE_FALLBACK_GROUPS.values():
            self.assertNotIn("voa", group)

    def test_moa_attribution_not_ogdl(self):
        text, url = un.source_license({
            "sourceId": "moa", "sourceName": "農業部",
            "title": "測試", "publishedAt": "2026-12-25T00:00:00+08:00",
        })
        self.assertIn("農業部網站資料開放宣告", text)
        self.assertNotIn("第1版", text)
        self.assertIn("moa.gov.tw", url)

    def test_new_sources_present(self):
        ids = {s["id"] for s in un.SOURCE_CATALOG}
        self.assertTrue({"govuk", "global_voices", "beehive"} <= ids)

    def test_yellow_sources_are_facts_only(self):
        for sid in ("mol", "moa", "nstc"):
            self.assertEqual(un.license_tier(sid), "yellow")
            self.assertEqual(un.license_metadata(sid)["action"], "facts_only")

    def test_attribution_texts(self):
        tw, tw_url = un.source_license({
            "sourceId": "tw_ey", "sourceName": "行政院",
            "title": "測試標題", "publishedAt": "2026-12-24T00:00:00+08:00",
        })
        self.assertIn("資料來源：行政院（2026）〈測試標題〉", tw)
        self.assertIn("政府資料開放授權條款－第1版", tw)
        self.assertEqual(tw_url, "https://data.gov.tw/license")
        wiki, wiki_url = un.source_license({
            "sourceId": "wikinews_zh", "sourceName": "中文維基新聞", "title": "標題",
        })
        self.assertIn("CC BY", wiki)
        self.assertIn("經摘要改寫", wiki)
        self.assertIn("creativecommons.org", wiki_url)
        nasa, _ = un.source_license({
            "sourceId": "nasa", "sourceName": "NASA", "title": "Launch",
        })
        self.assertIn("Source: NASA", nasa)
        self.assertIn("not endorsed", nasa)

    def test_publish_gate_blocks_red(self):
        data = json.loads((ROOT / "tests/fixtures/news14.json").read_text(encoding="utf-8"))
        stories = copy.deepcopy(data["newsList"])
        self.assertEqual(publish_gate(stories), [])
        voa_stories = copy.deepcopy(data["newsList"])
        voa_stories[7]["sourceId"] = "voa"
        voa_stories[7]["url"] = "https://www.voanews.com/a/example"
        self.assertTrue(any("紅燈" in e for e in publish_gate(voa_stories)))
        stories[7]["sourceId"] = "rnz_oceania"
        stories[7]["url"] = "https://www.rnz.co.nz/news/example"
        errors = publish_gate(stories)
        self.assertTrue(any("紅燈" in e for e in errors), errors)

    def test_validate_14_blocks_red_but_legacy7_displays(self):
        data = json.loads((ROOT / "tests/fixtures/news14.json").read_text(encoding="utf-8"))
        bad = copy.deepcopy(data)
        bad["newsList"][7]["source"]["url"] = "https://www.bbc.co.uk/news/articles/example"
        bad["newsList"][7]["url"] = "https://www.bbc.co.uk/news/articles/example"
        self.assertTrue(validate(bad))
        legacy = json.loads(
            (ROOT / "tests/fixtures/news7-legacy.json").read_text(encoding="utf-8")
        )
        self.assertEqual(validate(legacy), [])


if __name__ == "__main__":
    unittest.main()
