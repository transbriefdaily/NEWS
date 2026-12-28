"""共用池子層測試（2026-12-28）：快照整理、健康報告（含假成功）、
驗收門檻、冷熱分流沿用、帳本租約。全部離線、mock 抓取。
"""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pool_fetch
import pool_ledger
import update_news as un

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 12, 28, 5, 13, tzinfo=TZ)


_TOPICS = ["颱風路徑", "電價審議", "健保給付", "出口統計"]


def _item(source, idx, *, hours_ago=1, title=None):
    published = (NOW - dt.timedelta(hours=hours_ago)).isoformat()
    return {
        "sourceId": source["id"],
        "sourceName": source["name"],
        "category": source["category"],
        "region": source["region"],
        "continentHint": source.get("continent", ""),
        "title": title or f"{source['id']} {_TOPICS[idx % len(_TOPICS)]}最新進展",
        "url": f"https://example-{source['id']}.gov.tw/news/{idx}",
        "description": "摘要",
        "author": "",
        "publishedAt": published,
    }


def _fake_fetch(mapping):
    def fetch(source):
        result = mapping.get(source["id"], [])
        if isinstance(result, Exception):
            raise result
        return result
    return fetch


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(pool_fetch, "POOL_DIR", root / "pool"),
            mock.patch.object(pool_fetch, "SNAPSHOT_DIR", root / "pool" / "snapshots"),
            mock.patch.object(pool_fetch, "LATEST_PATH", root / "pool" / "latest.json"),
            mock.patch.object(un, "_load_history_stories", return_value=[]),
            mock.patch.object(un, "_load_stockpile", return_value=[]),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in self._patches:
            patcher.stop()
        self._tmp.cleanup()

    def test_failure_isolation_and_fake_success(self):
        catalog = un.SOURCE_CATALOG[:4]
        mapping = {
            catalog[0]["id"]: [_item(catalog[0], i) for i in range(3)],
            catalog[1]["id"]: RuntimeError("403 blocked"),
            catalog[2]["id"]: [],  # 假成功：零候選
            catalog[3]["id"]: [_item(catalog[3], 0, hours_ago=200)],  # 停滯
        }
        with mock.patch.object(un, "SOURCE_CATALOG", catalog), \
                mock.patch.object(un, "fetch_source_articles",
                                  side_effect=_fake_fetch(mapping)):
            snap = pool_fetch.build_snapshot("0700", now=NOW)
        rows = {h["source_id"]: h for h in snap["health"]["sources"]}
        self.assertEqual(rows[catalog[0]["id"]]["status"], "ok")
        self.assertEqual(rows[catalog[1]["id"]]["status"], "error")
        self.assertEqual(rows[catalog[2]["id"]]["status"], "empty")
        # 停滯：抓取成功但內容舊——status 仍 ok，stale 旗標為真
        self.assertEqual(rows[catalog[3]["id"]]["status"], "ok")
        self.assertTrue(rows[catalog[3]["id"]]["stale"])
        self.assertEqual(snap["summary"]["total"], 4)  # 壞來源不拖垮整輪

    def test_acceptance_gate_and_latest_pointer(self):
        catalog = un.SOURCE_CATALOG[:2]
        mapping = {s["id"]: [_item(s, i) for i in range(3)] for s in catalog}
        with mock.patch.object(un, "SOURCE_CATALOG", catalog), \
                mock.patch.object(un, "fetch_source_articles",
                                  side_effect=_fake_fetch(mapping)):
            snap = pool_fetch.build_snapshot("0700", now=NOW)
        self.assertFalse(snap["accepted"])  # 總數 6 < 門檻 40
        pool_fetch.publish_snapshot(snap)
        self.assertFalse(pool_fetch.LATEST_PATH.exists())  # 不合格不推進

    def test_overflow_premark_and_dedupe(self):
        catalog = un.SOURCE_CATALOG[:1]
        items = [_item(catalog[0], i) for i in range(4)]
        items.append(dict(items[0]))  # 同網址重複
        with mock.patch.object(un, "SOURCE_CATALOG", catalog), \
                mock.patch.object(un, "fetch_source_articles",
                                  side_effect=_fake_fetch({catalog[0]["id"]: items})):
            snap = pool_fetch.build_snapshot("0700", now=NOW)
        self.assertEqual(snap["summary"]["total"], 4)
        self.assertEqual(snap["health"]["duplicates_blocked"], 1)
        flags = [c["overflow"] for c in snap["candidates"]]
        self.assertEqual(flags, [False, False, True, True])


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(pool_ledger, "LEDGER_PATH", root / "pool" / "ledger.json"),
            mock.patch.object(pool_ledger, "LOCK_PATH", root / "pool" / "ledger.lock"),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in self._patches:
            patcher.stop()
        self._tmp.cleanup()

    def test_claim_publish_blocks_reuse(self):
        self.assertTrue(pool_ledger.claim("fp1", "2026-12-29-0700"))
        self.assertFalse(pool_ledger.claim("fp1", "2026-12-29-1200"))
        self.assertTrue(pool_ledger.mark_published("fp1", "2026-12-29-0700"))
        self.assertFalse(pool_ledger.claim("fp1", "2026-12-29-1800"))
        self.assertFalse(pool_ledger.is_available("fp1"))

    def test_expired_lease_releases(self):
        self.assertTrue(pool_ledger.claim("fp2", "2026-12-29-0700"))
        data = pool_ledger._load()
        old = (dt.datetime.now(TZ) - dt.timedelta(hours=3)).isoformat()
        data["entries"]["fp2"]["leased_at"] = old
        pool_ledger._save(data)
        self.assertTrue(pool_ledger.is_available("fp2"))


if __name__ == "__main__":
    unittest.main()
