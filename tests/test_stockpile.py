"""常備庫存＋連假模式（2026-12-26 站主批准）。

庫存只存選稿後沒用上的不易過期新稿（不是已出刊舊聞）；某區新稿
不足每區最低 4 則時自動補到 4 則。庫存稿照常過全部把關：跨版
去重、每區來源/分類 ≤2、假連結（注入時驗活）、分類、授權。
用過即標記、永不再出；超過 7 天自動淘汰。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import stockpile
import update_news as un
from redesign_rules import zone_concentration_errors

TODAY = "2026-12-26"


def candidate(title="新型晶片製程解說", url="https://www.nasa.gov/science/chip-explainer",
              source_id="nasa", description="科學家解說新製程原理與應用。",
              published="2026-12-26T08:00:00+08:00"):
    return {
        "sourceIndex": 0, "sourceId": source_id, "sourceName": "NASA",
        "title": title, "description": description, "url": url,
        "publishedAt": published, "region": "US",
        "continentHint": "", "category": "tech", "author": "",
    }


def entry(**kw):
    c = candidate(**{k: v for k, v in kw.items()
                     if k in ("title", "url", "source_id", "description", "published")})
    e = stockpile.make_entry(c, kw.get("category_key", "tech"),
                             kw.get("zone", "international"),
                             kw.get("fetched", TODAY))
    if kw.get("used"):
        e["usedAt"] = "2026-12-26T12:00:00+08:00"
        e["usedEdition"] = "2026-12-26-12:00"
    return e


def story(source_id, cat_zh, stock=False, stock_id="", zone="international"):
    return {
        "sourceId": source_id,
        "category": {"zh": cat_zh, "en": ""},
        "zone": zone,
        "region": "TW" if zone == "taiwan" else "US",
        "fromStockpile": stock,
        "stockId": stock_id,
    }


class EvergreenCriteriaTest(unittest.TestCase):
    def test_green_tech_explainer_is_evergreen(self):
        self.assertTrue(stockpile.is_evergreen(candidate(), "tech", "green"))

    def test_yellow_source_never_stocked(self):
        # 黃燈來源只能自寫摘要，庫存稿照來源資料整理，不入庫。
        self.assertFalse(stockpile.is_evergreen(candidate(), "tech", "yellow"))

    def test_time_sensitive_categories_never_stocked(self):
        self.assertFalse(stockpile.is_evergreen(candidate(), "security", "green"))
        self.assertFalse(stockpile.is_evergreen(candidate(), "climate", "green"))

    def test_time_words_rejected(self):
        c = candidate(title="今天宣布新晶片補助辦法")
        self.assertFalse(stockpile.is_evergreen(c, "finance", "green"))
        c2 = candidate(title="颱風警報發布 科學家解說成因")
        self.assertFalse(stockpile.is_evergreen(c2, "tech", "green"))
        c3 = candidate(title="股市收盤創新高解說")
        self.assertFalse(stockpile.is_evergreen(c3, "finance", "green"))

    def test_policy_explainer_without_time_words_ok(self):
        c = candidate(title="碳費制度解說：費率與申報方式",
                      url="https://www.ey.gov.tw/Page/carbon-fee-guide",
                      source_id="tw_ey")
        self.assertTrue(stockpile.is_evergreen(c, "energy", "green"))


class DepositTest(unittest.TestCase):
    def test_deposit_adds_and_dedupes(self):
        entries, added = stockpile.deposit([], [entry()])
        self.assertEqual(added, 1)
        entries2, added2 = stockpile.deposit(entries, [entry()])
        self.assertEqual(added2, 0)
        self.assertEqual(len(entries2), 1)

    def test_entry_keeps_license_and_provenance(self):
        e = entry()
        self.assertEqual(e["licenseTier"], "green")
        self.assertEqual(e["sourceId"], "nasa")
        self.assertEqual(e["fetchedAt"], TODAY)
        self.assertTrue(e["stockId"].startswith("stk-"))
        self.assertEqual(e["usedAt"], "")


class ExpiryTest(unittest.TestCase):
    # 保存期錨點 2026-12-31 定案改為 publishedAt（原文發布日）；
    # fetchedAt 再新也洗不白。
    def test_expired_entries_purged(self):
        old = entry(published="2026-12-18T08:00:00+08:00")   # 發布 8 天前 -> 淘汰
        edge = entry(title="另一則解說", url="https://www.nasa.gov/science/other",
                     published="2026-12-19T08:00:00+08:00")  # 發布 7 天 -> 保留
        kept = stockpile.purge_expired([old, edge], TODAY)
        self.assertEqual([e["stockId"] for e in kept], [edge["stockId"]])

    def test_recent_fetch_does_not_launder_old_story(self):
        # 今天才抓到、但原文 10 天前發布：照樣淘汰（反洗白）
        old = entry(published="2026-12-16T08:00:00+08:00", fetched=TODAY)
        self.assertEqual(stockpile.purge_expired([old], TODAY), [])

    def test_missing_published_at_purged(self):
        e = entry()
        e["publishedAt"] = ""
        self.assertEqual(stockpile.purge_expired([e], TODAY), [])

    def test_expired_not_eligible(self):
        old = entry(published="2026-12-10T08:00:00+08:00")
        self.assertEqual(stockpile.eligible_entries([old], "international", [], TODAY), [])

    def test_eligible_fifo_oldest_published_first(self):
        newer = entry(title="較新的解說", url="https://www.nasa.gov/science/newer",
                      published="2026-12-25T08:00:00+08:00")
        older = entry(title="較舊的解說", url="https://www.nasa.gov/science/older",
                      published="2026-12-20T08:00:00+08:00")
        picked = stockpile.eligible_entries([newer, older], "international", [], TODAY)
        self.assertEqual([e["stockId"] for e in picked],
                         [older["stockId"], newer["stockId"]])

    def test_eligible_fifo_uses_real_time_across_timezones(self):
        # A: 2026-12-25T00:30+08:00 ＝ 12-24T16:30Z；B: 2026-12-24T20:00Z。
        # 字串排序會把 B 排前面，實際時刻 A 較早——FIFO 要照解析後
        # 的時刻排（審查 F10），A 先。
        a = entry(title="甲解說", url="https://www.nasa.gov/science/fifo-a",
                  published="2026-12-25T00:30:00+08:00")
        b = entry(title="乙解說", url="https://www.nasa.gov/science/fifo-b",
                  published="2026-12-24T20:00:00Z")
        picked = stockpile.eligible_entries([b, a], "international", [], TODAY)
        self.assertEqual([e["stockId"] for e in picked],
                         [a["stockId"], b["stockId"]])


class FillSelectionTest(unittest.TestCase):
    def test_used_entry_never_reselected(self):
        used = entry(used=True)
        self.assertEqual(stockpile.eligible_entries([used], "international", [], TODAY), [])
        # 標記用過後，第二次選稿也選不到（不得重複出刊）
        fresh = entry()
        entries = stockpile.mark_used([fresh], [fresh["stockId"]],
                                      "2026-12-26-12:00", "2026-12-26T12:05:00+08:00")
        self.assertEqual(stockpile.eligible_entries(entries, "international", [], TODAY), [])

    def test_duplicate_of_published_history_blocked(self):
        e = entry()
        history = [{"title": {"zh": e["title"], "en": ""}, "url": e["url"],
                    "summary": {"zh": "", "en": ""}}]
        self.assertEqual(stockpile.eligible_entries([e], "international", history, TODAY), [])

    def test_zone_filter(self):
        tw = entry(zone="taiwan", title="台灣政策解說",
                   url="https://www.ey.gov.tw/Page/x", source_id="tw_ey")
        self.assertEqual(stockpile.eligible_entries([tw], "international", [], TODAY), [])
        self.assertEqual(len(stockpile.eligible_entries([tw], "taiwan", [], TODAY)), 1)


class TrimTest(unittest.TestCase):
    def test_no_fill_when_fresh_enough(self):
        stories = [story(f"s{i}", "科技與供應鏈") for i in range(5)]
        stories.append(story("nasa", "科技與供應鏈", stock=True, stock_id="stk-a"))
        kept, used = stockpile.trim_stock_stories(stories, un.zone_of_story, 4)
        self.assertEqual(used, [])
        self.assertEqual(len(kept), 5)

    def test_fill_up_to_minimum_only(self):
        stories = [story(f"s{i}", "科技與供應鏈") for i in range(3)]
        stories += [story("nasa", "健康與社會", stock=True, stock_id="stk-a"),
                    story("noaa", "文化與生活", stock=True, stock_id="stk-b")]
        kept, used = stockpile.trim_stock_stories(stories, un.zone_of_story, 4)
        self.assertEqual(used, ["stk-a"])  # 只補到 4 則，第二則退回
        self.assertEqual(len(kept), 4)

    def test_stock_counts_toward_source_cap(self):
        # 新稿已有同來源 2 則，庫存同來源不得再補（每區來源 ≤2）
        stories = [story("nasa", "科技與供應鏈"), story("nasa", "健康與社會"),
                   story("govuk", "文化與生活")]
        stories += [story("nasa", "文化與生活", stock=True, stock_id="stk-a"),
                    story("noaa", "文化與生活", stock=True, stock_id="stk-b")]
        kept, used = stockpile.trim_stock_stories(stories, un.zone_of_story, 4)
        self.assertEqual(used, ["stk-b"])
        self.assertEqual(zone_concentration_errors(kept), [])

    def test_stock_counts_toward_category_cap(self):
        stories = [story("s1", "科技與供應鏈"), story("s2", "科技與供應鏈"),
                   story("s3", "健康與社會")]
        stories += [story("nasa", "科技與供應鏈", stock=True, stock_id="stk-a"),
                    story("noaa", "文化與生活", stock=True, stock_id="stk-b")]
        kept, used = stockpile.trim_stock_stories(stories, un.zone_of_story, 4)
        self.assertEqual(used, ["stk-b"])
        self.assertEqual(zone_concentration_errors(kept), [])

    def test_filled_edition_passes_concentration_gate(self):
        # 庫存補版後整區仍須通過 publish_gate 共用的集中度檢查
        stories = [story(f"s{i}", cat) for i, cat in enumerate(
            ["科技與供應鏈", "健康與社會", "文化與生活"])]
        stories.append(story("nasa", "金融與貿易", stock=True, stock_id="stk-a"))
        kept, used = stockpile.trim_stock_stories(stories, un.zone_of_story, 4)
        self.assertEqual(len(kept), 4)
        self.assertEqual(zone_concentration_errors(kept), [])


class TemplatePathTest(unittest.TestCase):
    def test_stock_candidate_becomes_template_item(self):
        c = candidate()
        c["sourceIndex"] = 99
        item = un.template_story_item(c)
        item["_stockpile"] = True
        item["stockId"] = "stk-x"
        self.assertTrue(item["_degraded"])
        self.assertEqual(item["sourceId"], "nasa")
        self.assertEqual(item["zone"], "international")


if __name__ == "__main__":
    unittest.main()
