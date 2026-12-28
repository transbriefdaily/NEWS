import gzip
import unittest
from datetime import datetime, timezone
from pathlib import Path

from transbrief_v2.candidate_pool import (
    FetchError, build_candidate_pool, check_url_allowed, fetch_feed,
    load_sources, parse_feed, read_limited, yellow_summary_ok,
)

NOW = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)
SOURCES = load_sources(Path(__file__).parents[1] / "data" / "sources.json")


def feed(items):
    body = "".join(
        f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate>"
        f"<description>{s}</description></item>" for t, u, d, s in items)
    return f'<?xml version="1.0"?><rss><channel>{body}</channel></rss>'.encode()


class CandidatePoolTests(unittest.TestCase):
    def test_registry_counts_and_tiers(self):
        # 2026-12-26 擴池第一批：+6 全綠燈（台灣 +5、國際 +1 日本防衛省），
        # 總數 15→21、台灣 7→12、國際 8→9、綠燈 10→16、黃燈不變。
        # 2026-12-26 擴池第二批：+1 財政部（台灣、綠燈），
        # 總數 21→22、台灣 12→13、綠燈 16→17、國際與黃燈不變。
        # 2026-12-28 同步新手版 PR #40：+1 中央氣象署（台灣、綠燈），
        # 總數 22→23、台灣 13→14、綠燈 17→18、國際與黃燈不變。
        self.assertEqual(len(SOURCES), 23)
        self.assertEqual(sum(s["zone"] == "taiwan" for s in SOURCES.values()), 14)
        self.assertEqual(sum(s["zone"] == "international" for s in SOURCES.values()), 9)
        self.assertEqual(sum(s["license"]["level"] == "green" for s in SOURCES.values()), 18)
        self.assertEqual(sum(s["license"]["level"] == "yellow" for s in SOURCES.values()), 5)

    def test_wikinews_removed_eu_commission_added(self):
        self.assertFalse(any(k.startswith("wikinews") for k in SOURCES))
        eu = SOURCES["eu_commission"]
        self.assertEqual(eu["zone"], "international")
        self.assertEqual(eu["license"]["level"], "green")
        self.assertIn("ec.europa.eu", eu["allowedHosts"])

    def test_fake_feed_pool_dedupe_and_untrusted(self):
        subset = {k: SOURCES[k] for k in ("tw_ey", "govuk")}
        data = {
            "tw_ey": feed([("台灣消息", "https://www.ey.gov.tw/a?utm_source=x", "Thu, 25 Dec 2026 08:00:00 +0800", "摘要")]),
            "govuk": feed([("UK news", "https://www.gov.uk/b", "Thu, 25 Dec 2026 00:30:00 +0000", "Summary"),
                           ("UK news", "https://www.gov.uk/b", "Thu, 25 Dec 2026 00:30:00 +0000", "Summary")]),
        }
        result = build_candidate_pool(subset, lambda s: data[s["sourceId"]], now=NOW)
        self.assertEqual(result["counts"], {"taiwan": 1, "international": 1})
        self.assertTrue(all(p["trust"] == "untrusted_external" for p in result["candidates"]))

    def test_redirect_lookalike_host_blocked(self):
        with self.assertRaises(FetchError):
            check_url_allowed("https://www.gov.uk.evil.example/x", SOURCES["govuk"])

    def test_oversize_and_gzip_bomb_blocked(self):
        with self.assertRaises(FetchError):
            read_limited(b"x" * 2_000_001)
        with self.assertRaises(FetchError):
            read_limited(gzip.compress(b"x" * 5_000_001), "gzip")

    def test_bad_future_and_old_dates_rejected(self):
        subset = {"tw_ey": SOURCES["tw_ey"]}
        data = feed([
            ("壞日期", "https://www.ey.gov.tw/bad", "not-a-date", "x"),
            ("未來", "https://www.ey.gov.tw/future", "Fri, 26 Dec 2026 08:00:00 +0800", "x"),
            ("過期", "https://www.ey.gov.tw/old", "Mon, 22 Dec 2026 08:00:00 +0800", "x"),
        ])
        result = build_candidate_pool(subset, lambda s: data, now=NOW)
        self.assertEqual(result["counts"]["taiwan"], 0)
        self.assertEqual(len(result["health"][0]["rejected"]), 3)

    def test_red_source_hard_blocked(self):
        red = dict(SOURCES["govuk"])
        red = {**red, "license": {**red["license"], "level": "red", "usage": "forbidden"}, "enabled": False}
        with self.assertRaises(FetchError):
            fetch_feed(red)

    def test_yellow_summary_stripped_and_similarity(self):
        candidates = parse_feed(
            feed([("農業消息", "https://www.moa.gov.tw/a", "Thu, 25 Dec 2026 08:00:00 +0800", "原文摘要不可保留")]),
            SOURCES["moa"], fetched_at=NOW)
        self.assertNotIn("originalSummary", candidates[0])
        self.assertFalse(yellow_summary_ok("政府宣布新的農業補助方案即日起受理申請", "政府宣布新的農業補助方案即日起受理申請"))
        self.assertTrue(yellow_summary_ok("農民可留意申請期限與資格", "政府宣布新的農業補助方案即日起受理申請"))

    def test_doctype_rejected(self):
        with self.assertRaises(FetchError):
            parse_feed(b'<!DOCTYPE rss [<!ENTITY x "y">]><rss/>', SOURCES["govuk"], fetched_at=NOW)


if __name__ == "__main__":
    unittest.main()
