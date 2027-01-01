"""常青庫存入庫搬到池子層（2026-12-31 定案 Phase 1）。

驗：入庫只收 fresh＋來源健康 ok＋有 publishedAt 的合格候選；分類
實算；去重三層（自身／總帳只讀／archive 全量）；壞檔停＋留證、
絕不寫空檔覆蓋；每輪落盤（0 新增也建 [] 檔）；時效詞補漏。
三方審查修正（2027-01-01）：F1 解碼壞檔、F2 入庫例外隔離、
F4 出刊結算不寫空檔、F5 去重來源分級、F6 過期計數與入庫順序、
F7 IO 錯誤分級、F9 live 誤殺收緊。
全部離線、臨時目錄，不碰真實檔案。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pool_fetch
import stockpile
import update_news

TODAY = "2026-12-31"


def cand(source_id="noaa", title="新型晶片製程解說", url=None,
         published="2026-12-30T08:00:00+08:00", zone="international",
         carried=False, description="科學家解說新製程原理與應用。"):
    c = {
        "sourceId": source_id, "sourceName": source_id.upper(),
        "title": title, "description": description,
        "url": url or f"https://example.gov/{source_id}/{abs(hash(title)) % 99999}",
        "publishedAt": published, "region": "US", "continentHint": "",
        "category": "tech", "author": "", "zone": zone,
        "fingerprint": "",
    }
    c["fingerprint"] = pool_fetch._candidate_key(c)
    if carried:
        c["carried_over"] = True
    return c


def snapshot(candidates, health=None):
    if health is None:
        health = [{"source_id": s, "status": "ok"}
                  for s in {c["sourceId"] for c in candidates}]
    return {"date": TODAY, "slot": "1200", "accepted": True,
            "candidates": candidates, "health": {"sources": health}}


class DepositPassTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.sp = root / "stockpile.json"
        self.ledger = root / "pool" / "ledger.json"
        self.archive = root / "news_archive.json"
        self.archive.write_text("[]", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def run_pass(self, snap):
        return pool_fetch.deposit_pass(
            snap, stockpile_path=self.sp, ledger_path=self.ledger,
            archive_path=self.archive)

    def load_stock(self):
        return json.loads(self.sp.read_text(encoding="utf-8"))

    def test_fresh_evergreen_candidate_deposited(self):
        stats = self.run_pass(snapshot([cand()]))
        self.assertEqual(stats["new"], 1)
        self.assertEqual(stats["eligible"], 1)
        entries = self.load_stock()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["categoryKey"], "tech")
        self.assertEqual(entries[0]["zone"], "international")

    def test_carried_over_skipped(self):
        stats = self.run_pass(snapshot([cand(carried=True)]))
        self.assertEqual(stats["new"], 0)
        self.assertEqual(stats["eligible"], 0)
        self.assertEqual(self.load_stock(), [])  # 0 新增也落盤建檔

    def test_unhealthy_source_skipped(self):
        c = cand(source_id="noaa")
        snap = snapshot([c], health=[{"source_id": "noaa", "status": "error"}])
        stats = self.run_pass(snap)
        self.assertEqual(stats["new"], 0)
        self.assertEqual(stats["eligible"], 0)

    def test_missing_published_at_skipped(self):
        stats = self.run_pass(snapshot([cand(published="")]))
        self.assertEqual(stats["new"], 0)

    def test_old_published_at_not_kept(self):
        # 入庫當下就超過 7 天（錨 publishedAt）：intake 就跳過，
        # 不計 eligible、另記 expired_skipped（審查 F6）
        stats = self.run_pass(snapshot([cand(published="2026-12-20T08:00:00+08:00")]))
        self.assertEqual(stats["inventory_total"], 0)
        self.assertEqual(stats["eligible"], 0)
        self.assertEqual(stats["new"], 0)
        self.assertEqual(stats["expired_skipped"], 1)
        self.assertEqual(self.load_stock(), [])

    def test_expired_stock_does_not_crowd_out_new(self):
        # 庫存塞滿 60 則（30 過期＋30 新鮮）：先清過期再入庫，
        # 新稿要能進、過期稿全清（審查 F6 情境）
        existing = []
        for i in range(30):
            c = cand(title=f"過期解說{i}",
                     url=f"https://example.gov/noaa/old{i}",
                     published="2026-12-20T08:00:00+08:00")
            existing.append(stockpile.make_entry(
                c, "tech", "international", TODAY))
        for i in range(30):
            c = cand(title=f"新鮮解說{i}",
                     url=f"https://example.gov/noaa/fresh{i}",
                     published="2026-12-30T08:00:00+08:00")
            existing.append(stockpile.make_entry(
                c, "tech", "international", TODAY))
        self.sp.write_text(json.dumps(existing), encoding="utf-8")
        stats = self.run_pass(snapshot([cand(
            title="全新解說", url="https://example.gov/noaa/brandnew")]))
        self.assertEqual(stats["new"], 1)
        entries = self.load_stock()
        self.assertEqual(len(entries), 31)
        urls = {e["url"] for e in entries}
        self.assertIn("https://example.gov/noaa/brandnew", urls)
        self.assertFalse(any("/old" in u for u in urls))

    def test_broken_ledger_aborts_round(self):
        # 去重來源「存在但讀不到」＝異常：中止本輪、不落盤（F5）
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("{broken", encoding="utf-8")
        stats = self.run_pass(snapshot([cand()]))
        self.assertEqual(stats["new"], 0)
        self.assertIn("blocked_source_error", stats["note"])
        self.assertFalse(self.sp.exists())

    def test_broken_archive_aborts_round(self):
        self.archive.write_text("{broken", encoding="utf-8")
        stats = self.run_pass(snapshot([cand()]))
        self.assertEqual(stats["new"], 0)
        self.assertIn("blocked_source_error", stats["note"])
        self.assertFalse(self.sp.exists())

    def test_blocked_source_status_levels(self):
        # 不存在＝missing（照常）、壞檔＝error（F5 分級）
        _, _, st_missing = pool_fetch._ledger_blocked_sets(self.ledger)
        self.assertEqual(st_missing, "missing")
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("{broken", encoding="utf-8")
        _, _, st_error = pool_fetch._ledger_blocked_sets(self.ledger)
        self.assertEqual(st_error, "error")
        _, st_arch_missing = pool_fetch._archive_url_set(
            self.archive.parent / "nope.json")
        self.assertEqual(st_arch_missing, "missing")

    def test_live_as_plain_verb_not_rejected(self):
        # "people live longer" 的 live 是一般動詞，不擋（審查 F9）
        c = cand(title="How do people live longer and healthier lives")
        stats = self.run_pass(snapshot([c]))
        self.assertEqual(stats["eligible"], 1)
        self.assertEqual(stats["new"], 1)

    def test_second_round_dedupes(self):
        snap = snapshot([cand()])
        self.run_pass(snap)
        stats = self.run_pass(snap)
        self.assertEqual(stats["new"], 0)
        self.assertEqual(stats["dup_blocked"], 1)
        self.assertEqual(len(self.load_stock()), 1)

    def test_ledger_published_blocks(self):
        c = cand()
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(json.dumps({"entries": {
            c["fingerprint"]: {"status": "published", "url": c["url"]},
            "other": {"status": "released", "url": "https://x.gov/1"},
        }}), encoding="utf-8")
        stats = self.run_pass(snapshot([c]))
        self.assertEqual(stats["ledger_blocked"], 1)
        self.assertEqual(stats["new"], 0)
        # 只讀保證：帳本檔內容原封不動（沒被 claim/is_available 寫過）
        after = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(after["entries"]["other"]["status"], "released")

    def test_ledger_reserved_blocks_by_url(self):
        c = cand()
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(json.dumps({"entries": {
            "some-other-fp": {"status": "reserved", "url": c["url"]},
        }}), encoding="utf-8")
        stats = self.run_pass(snapshot([c]))
        self.assertEqual(stats["ledger_blocked"], 1)

    def test_archive_url_blocks(self):
        c = cand()
        self.archive.write_text(json.dumps(
            [{"newsList": [{"url": c["url"], "title": {"zh": "x"}}]}]),
            encoding="utf-8")
        stats = self.run_pass(snapshot([c]))
        self.assertEqual(stats["archive_blocked"], 1)
        self.assertEqual(stats["new"], 0)

    def test_time_word_warns_and_live_rejected(self):
        c1 = cand(title="Agency warns about chip supply risks explained")
        c2 = cand(title="Live coverage: how chip plants work",
                  url="https://example.gov/nasa/live1")
        stats = self.run_pass(snapshot([c1, c2]))
        self.assertEqual(stats["eligible"], 0)
        self.assertEqual(stats["new"], 0)


class CorruptStockpileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.sp = root / "stockpile.json"
        self.ledger = root / "pool" / "ledger.json"
        self.archive = root / "news_archive.json"
        self.archive.write_text("[]", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_corrupt_aborts_and_preserves_backup(self):
        self.sp.write_text("{not json", encoding="utf-8")
        stats = pool_fetch.deposit_pass(
            snapshot([cand()]), stockpile_path=self.sp,
            ledger_path=self.ledger, archive_path=self.archive)
        self.assertTrue(stats["corrupt"])
        self.assertEqual(stats["new"], 0)
        # 原檔已改名備份、沒有被空檔覆蓋
        self.assertFalse(self.sp.exists())
        backups = list(self.sp.parent.glob("stockpile.corrupt-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{not json")

    def test_load_entries_missing_file_ok(self):
        entries, status = stockpile.load_entries(self.sp, stamp="t")
        self.assertEqual(entries, [])
        self.assertFalse(status["corrupt"])
        self.assertFalse(status["io_error"])

    def test_truncated_multibyte_counts_as_corrupt(self):
        # 檔案被截斷在多位元組字元中間：UnicodeDecodeError 要走
        # 壞檔流程（改名備份），不能直接崩潰逃出（審查 F1）
        payload = '[{"title": "中'.encode("utf-8") \
            + "文".encode("utf-8")[:1]
        self.sp.write_bytes(payload)
        entries, status = stockpile.load_entries(self.sp, stamp="t1")
        self.assertEqual(entries, [])
        self.assertTrue(status["corrupt"])
        backups = list(self.sp.parent.glob("stockpile.corrupt-*.json"))
        self.assertEqual(len(backups), 1)

    def test_directory_path_is_io_error_not_missing(self):
        # 路徑是目錄：IsADirectoryError 屬 OSError 非遺失 → io_error
        entries, status = stockpile.load_entries(self.sp.parent, stamp="t")
        self.assertEqual(entries, [])
        self.assertTrue(status["io_error"])
        self.assertFalse(status["corrupt"])

    def test_deposit_pass_io_error_aborts(self):
        stats = pool_fetch.deposit_pass(
            snapshot([cand()]), stockpile_path=self.sp.parent,
            ledger_path=self.ledger, archive_path=self.archive)
        self.assertEqual(stats["new"], 0)
        self.assertTrue(stats["note"].startswith("io_error"))


class DepositIsolationTest(unittest.TestCase):
    def test_deposit_exception_isolated(self):
        # 入庫附屬功能崩潰不能拖垮整輪快照（審查 F2）
        with mock.patch.object(pool_fetch, "deposit_pass",
                               side_effect=RuntimeError("boom")):
            stats = pool_fetch._run_deposit_isolated({"date": TODAY})
        self.assertEqual(stats["note"], "error:RuntimeError")
        self.assertEqual(stats["new"], 0)
        self.assertFalse(stats["corrupt"])


class SettlementGuardTest(unittest.TestCase):
    """出刊端：讀庫存失敗後，結算不得把 [] 寫回原檔（審查 F4）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sp = Path(self._tmp.name) / "stockpile.json"
        self._orig_flag = update_news.STOCKPILE_LOAD_FAILED

    def tearDown(self):
        update_news.STOCKPILE_LOAD_FAILED = self._orig_flag
        self._tmp.cleanup()

    def test_load_stockpile_sets_failure_flag_on_corrupt(self):
        self.sp.write_text("{broken", encoding="utf-8")
        with mock.patch.object(update_news, "STOCKPILE_JSON_PATH", self.sp):
            entries = update_news._load_stockpile()
        self.assertEqual(entries, [])
        self.assertTrue(update_news.STOCKPILE_LOAD_FAILED)

    def test_settlement_skips_write_when_load_failed(self):
        update_news.STOCKPILE_LOAD_FAILED = True
        with mock.patch.object(update_news, "STOCKPILE_JSON_PATH", self.sp):
            ok = update_news._settle_stockpile(
                [], [], "ed-1", "2026-12-31T00:00:00", TODAY)
        self.assertFalse(ok)
        self.assertFalse(self.sp.exists())  # 沒有被空檔覆蓋

    def test_settlement_writes_when_load_ok(self):
        update_news.STOCKPILE_LOAD_FAILED = False
        with mock.patch.object(update_news, "STOCKPILE_JSON_PATH", self.sp):
            ok = update_news._settle_stockpile(
                [], [], "ed-1", "2026-12-31T00:00:00", TODAY)
        self.assertTrue(ok)
        self.assertEqual(json.loads(self.sp.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
