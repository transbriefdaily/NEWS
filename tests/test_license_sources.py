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
        # 2026-12-27：NASA、Beehive 照複查結論改回黃燈（強制自撰摘要），
        # 與驗證版 sources.json 登錄一致，一併納入本測試。
        for sid in ("mol", "moa", "nstc", "nasa", "beehive"):
            self.assertEqual(un.license_tier(sid), "yellow")
            self.assertEqual(un.license_metadata(sid)["action"], "facts_only")

    def test_catalog_tiers_match_v2_registry(self):
        # 2026-12-27 目錄燈號與驗證版逐一對齊：22 來源、綠 17／黃 5。
        # 2026-12-27 遷移：氣象署（cwa）先行收錄於初手版（綠燈，OGDL
        # 第 1 版；驗證版同步不在該批），目錄改為 23 來源、綠 18／黃 5；
        # 黃燈集合與其餘燈號仍與驗證版登錄一致。
        # 2026-12-28 擴池第三批：領事局（boca，OGDL 第 1 版）與日本
        # 氣象廳（jma，Public Data License 1.0）收錄於新手版（驗證版
        # 同步不在該批，比照 cwa 先例），目錄改為 25 來源、綠 20／黃 5。
        tiers = {s["id"]: un.license_tier(s["id"]) for s in un.SOURCE_CATALOG}
        self.assertEqual(len(tiers), 42)
        yellow = {sid for sid, t in tiers.items() if t == "yellow"}
        self.assertEqual(yellow, {"moa", "mol", "nstc", "nasa", "beehive", "ecb", "bpa"})
        self.assertEqual(sum(1 for t in tiers.values() if t == "green"), 35)
        self.assertEqual(tiers["cwa"], "green")
        self.assertEqual(tiers["boca"], "green")
        self.assertEqual(tiers["jma"], "green")

    def test_attribution_texts(self):
        tw, tw_url = un.source_license({
            "sourceId": "tw_ey", "sourceName": "行政院",
            "title": "測試標題", "publishedAt": "2026-12-24T00:00:00+08:00",
        })
        self.assertIn("資料來源：行政院（2026）〈測試標題〉", tw)
        self.assertIn("政府資料開放授權條款－第1版", tw)
        self.assertEqual(tw_url, "https://data.gov.tw/license")
        # 2026-12-27 遷移：Wikinews 已移除（站台關閉），CC BY 署名案例
        # 改用同日收錄的 EU 執委會（CC BY 4.0），測試標的不變。
        eu, eu_url = un.source_license({
            "sourceId": "eu_commission", "sourceName": "European Commission",
            "title": "標題",
        })
        self.assertIn("CC BY", eu)
        self.assertIn("經摘要改寫", eu)
        self.assertIn("commission.europa.eu", eu_url)
        nasa, _ = un.source_license({
            "sourceId": "nasa", "sourceName": "NASA", "title": "Launch",
        })
        self.assertIn("Source: NASA", nasa)
        self.assertIn("not endorsed", nasa)

    def test_publish_gate_blocks_red(self):
        data = json.loads((ROOT / "tests/fixtures/news14.json").read_text(encoding="utf-8"))
        # news14.json 是 2026-12-26「每區每來源≤2、每分類≤2」新規則之前
        # 的歷史版次；紅燈斷言改用依新規則裁切的合規子集，基準先全清，
        # 再驗證換上紅燈來源會被擋（本測試標的：授權紅燈，不是集中度）。
        from redesign_rules import zone_of
        kept = []
        counts = {}
        for s in copy.deepcopy(data["newsList"]):
            z = zone_of(s)
            sid = str(s.get("sourceId") or (s.get("source") or {}).get("id") or "")
            cat = str((s.get("category") or {}).get("zh") or "")
            c = counts.setdefault(z, {"s": {}, "c": {}})
            if c["s"].get(sid, 0) >= 2 or c["c"].get(cat, 0) >= 2:
                continue
            c["s"][sid] = c["s"].get(sid, 0) + 1
            c["c"][cat] = c["c"].get(cat, 0) + 1
            kept.append(s)
        stories = kept
        self.assertEqual(publish_gate(stories), [])
        intl_idx = next(i for i, s in enumerate(stories)
                        if zone_of(s) == "international")
        voa_stories = copy.deepcopy(stories)
        voa_stories[intl_idx]["sourceId"] = "voa"
        voa_stories[intl_idx]["url"] = "https://www.voanews.com/a/example"
        self.assertTrue(any("紅燈" in e for e in publish_gate(voa_stories)))
        stories[intl_idx]["sourceId"] = "rnz_oceania"
        stories[intl_idx]["url"] = "https://www.rnz.co.nz/news/example"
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
