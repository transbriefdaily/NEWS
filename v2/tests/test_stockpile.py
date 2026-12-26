"""常備庫存＋連假模式（v2 同步正式系統，2026-12-26 站主批准）。

全部使用假 provider，不呼叫網路、不呼叫 Gemini、不產生費用。
判準與正式系統一致：綠燈才存、不易過期分類、無時效詞、保存 7 天、
用過即標記永不再出、補版只補到每區最低 4 則且照常過全部把關。
"""
import unittest
from datetime import datetime, timezone

from transbrief_v2 import stockpile
from transbrief_v2.ai_content import AIError, ModelPolicy, generate_zone, zone_cap_errors

NOW = datetime(2026, 12, 26, 0, 30, tzinfo=timezone.utc)
EDITION = "2026-12-26-0700"
TODAY = "2026-12-26"


def make_source(source_id, *, level="green", zone="international", name_zh="測試來源"):
    host = f"{source_id}.example.gov"
    return {
        "schemaVersion": "2.0", "sourceId": source_id,
        "name": {"zh": name_zh, "en": f"Source {source_id}"}, "zone": zone,
        "feedUrl": f"https://{host}/feed", "allowedHosts": [host],
        "license": {"level": level, "usage": "summary" if level == "green" else "facts_only",
                    "url": f"https://{host}/license", "attribution": f"資料來源：{name_zh}",
                    "verifiedAt": "2026-12-01T00:00:00+08:00", "expiresAt": None},
        "enabled": True,
    }


def make_candidate(source_id, idx, *, zone="international", level="green", title,
                   summary=None, published="2026-12-26T06:00:00+08:00"):
    host = f"{source_id}.example.gov"
    cand = {
        "schemaVersion": "2.0", "candidateId": f"{source_id}-{idx}", "sourceId": source_id,
        "sourceIndex": idx, "zone": zone, "originalTitle": title,
        "originalUrl": f"https://{host}/news/{idx}",
        "publishedAt": published, "fetchedAt": "2026-12-26T06:15:00+08:00",
        "licenseLevel": level, "dedupeKey": f"k-{source_id}-{idx}",
    }
    if summary is not None:
        cand["originalSummary"] = summary
    return cand


class DeadProvider:
    def generate(self, *, model, prompt, timeout):
        raise AIError("busy", status=503)


def policy():
    return ModelPolicy(models=["m1"], max_attempts_per_story=1,
                       backoff_seconds=(0,), sleep=lambda s: None)


TECH_TITLE = "晶片製程解說：先進封裝如何運作"
TECH_SUMMARY = "工程師解說先進封裝製程的原理與應用，內容為科學說明。"


class EvergreenTests(unittest.TestCase):
    def test_green_tech_explainer_ok(self):
        cand = make_candidate("src-a", 1, title=TECH_TITLE, summary=TECH_SUMMARY)
        self.assertTrue(stockpile.is_evergreen_candidate(cand))

    def test_yellow_never_stocked(self):
        cand = make_candidate("src-a", 1, level="yellow", title=TECH_TITLE,
                              summary=TECH_SUMMARY)
        self.assertFalse(stockpile.is_evergreen_candidate(cand))

    def test_disaster_category_not_stocked(self):
        cand = make_candidate("src-a", 1, title="氣候變遷下颱風路徑預測方法解說",
                              summary="氣象專家解說颱風路徑預測的科學方法與限制。")
        self.assertFalse(stockpile.is_evergreen_candidate(cand))

    def test_time_words_not_stocked(self):
        cand = make_candidate("src-a", 1, title="今天發布的晶片技術解說",
                              summary=TECH_SUMMARY)
        self.assertFalse(stockpile.is_evergreen_candidate(cand))


class DepositExpiryTests(unittest.TestCase):
    def test_deposit_dedupes_by_url(self):
        e = stockpile.make_entry(
            make_candidate("src-a", 1, title=TECH_TITLE, summary=TECH_SUMMARY), TODAY)
        entries, added = stockpile.deposit([], [e])
        self.assertEqual(added, 1)
        entries2, added2 = stockpile.deposit(entries, [e])
        self.assertEqual(added2, 0)
        self.assertEqual(len(entries2), 1)

    def test_expired_purged(self):
        old = stockpile.make_entry(
            make_candidate("src-a", 1, title=TECH_TITLE, summary=TECH_SUMMARY),
            "2026-12-18")
        fresh = stockpile.make_entry(
            make_candidate("src-b", 2, title="健康飲食指南解說",
                           summary="營養師解說均衡飲食的原則與日常實踐方法。"),
            "2026-12-20")
        kept = stockpile.purge_expired([old, fresh], TODAY)
        self.assertEqual([e["stockId"] for e in kept], [fresh["stockId"]])
        self.assertEqual(
            stockpile.eligible_entries([old], "international", [], TODAY), [])


class FillIntegrationTests(unittest.TestCase):
    def _stock_entry(self, source_id="src-z", idx=9, stored=TODAY):
        cand = make_candidate(source_id, idx, title=TECH_TITLE, summary=TECH_SUMMARY)
        return stockpile.make_entry(cand, stored)

    def test_fill_reaches_minimum_and_marks_story(self):
        sources = {sid: make_source(sid) for sid in ("src-a", "src-b", "src-c", "src-z")}
        fresh = [
            make_candidate("src-a", 1, title="關稅制度解說",
                           summary="學者解說關稅制度的運作方式與歷史背景說明。"),
            make_candidate("src-b", 2, title="貿易協定解說",
                           summary="學者解說貿易協定的基本架構與常見條款內容。"),
            make_candidate("src-c", 3, title="匯率形成機制解說",
                           summary="學者解說匯率如何形成以及影響匯率的主要因素。"),
        ]
        entry = self._stock_entry()
        result = generate_zone(fresh, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="international", now=NOW,
                               stockpile_entries=[entry])
        self.assertEqual(len(result.stories), 4)
        self.assertTrue(result.publishable)
        self.assertEqual(result.stockpile_used, [entry["stockId"]])
        stock_story = [s for s in result.stories if s.get("fromStockpile")]
        self.assertEqual(len(stock_story), 1)
        self.assertEqual(stock_story[0]["generationMode"], "stockpile")

    def test_used_entry_never_reused(self):
        entry = self._stock_entry()
        used = stockpile.mark_used([entry], [entry["stockId"]], EDITION,
                                    "2026-12-26T07:05:00+00:00")
        self.assertEqual(
            stockpile.eligible_entries(used, "international", [], TODAY), [])

    def test_duplicate_of_history_blocked(self):
        entry = self._stock_entry()
        history = [{"title": {"zh": TECH_TITLE, "en": ""},
                    "source": {"url": entry["candidate"]["originalUrl"]}}]
        self.assertEqual(
            stockpile.eligible_entries([entry], "international", history, TODAY), [])

    def test_stock_respects_source_cap(self):
        # 本區已有同來源 2 則（降級出刊），庫存同來源不得再補
        sources = {sid: make_source(sid) for sid in ("src-z", "src-b", "src-c")}
        fresh = [
            make_candidate("src-z", 1, title="關稅制度解說",
                           summary="學者解說關稅制度的運作方式與歷史背景說明。"),
            make_candidate("src-z", 2, title="貿易協定解說",
                           summary="學者解說貿易協定的基本架構與常見條款內容。"),
            make_candidate("src-b", 3, title="匯率形成機制解說",
                           summary="學者解說匯率如何形成以及影響匯率的主要因素。"),
        ]
        entry = self._stock_entry(source_id="src-z", idx=9)
        other = stockpile.make_entry(
            make_candidate("src-c", 8, title="健康飲食指南解說",
                           summary="營養師解說均衡飲食的原則與日常實踐方法。"), TODAY)
        result = generate_zone(fresh, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="international", now=NOW,
                               stockpile_entries=[entry, other])
        self.assertEqual(result.stockpile_used, [other["stockId"]])
        self.assertEqual(zone_cap_errors(result.stories), [])
        self.assertTrue(result.publishable)


if __name__ == "__main__":
    unittest.main()
