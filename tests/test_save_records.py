"""save_records.py 共用保存腳本離線單元測試（Phase B）。

覆蓋：發布結果回填只動本 run 的紀錄、holding union 移除已刊鍵、
union 重套 48 小時保留與 60 則上限、空鍵條目不塌陷（不參與
去重、原樣保留）、savedAt 跨時區格式以 datetime 比較（不用字串
比）、最小紀錄三分支（標記在→RECORD_WRITE_FAILED／標記不在→
PYTHON_NOT_STARTED／下載失敗→不代寫且報錯）、壞 JSON 紀錄檔
跳過並彙入告警。全部離線、只用暫存目錄。
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import save_records as sr  # noqa: E402

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 31, 12, 30, tzinfo=TZ)
RUN_ID = "424242"
ATTEMPT = "1"
TAG = f"-r{RUN_ID}-a{ATTEMPT}"


def holding_entry(sid, url, saved_at, title="標題"):
    return {
        "savedAt": saved_at,
        "editionDate": "2026-12-31",
        "slot": "12:00",
        "reason": "測試",
        "reasonClass": "composition_overflow",
        "story": {"id": f"{sid}-x", "sourceId": sid, "url": url,
                  "title": {"zh": title, "en": "T"}},
    }


class SaveRecordsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workdir = root / "work"
        self.incoming = root / "incoming"
        (self.workdir / "edition_records").mkdir(parents=True)
        (self.incoming / "edition_records").mkdir(parents=True)
        (self.workdir / "news.json").write_text(
            json.dumps({"newsList": []}), encoding="utf-8")
        (self.workdir / "news_archive.json").write_text(
            json.dumps([]), encoding="utf-8")
        self.addCleanup(self.tmp.cleanup)

    def write_incoming_record(self, name, payload):
        (self.incoming / "edition_records" / name).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def write_work_record(self, name, payload):
        (self.workdir / "edition_records" / name).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def write_marker(self, marker):
        (self.incoming / "run-marker.json").write_text(
            json.dumps(marker, ensure_ascii=False), encoding="utf-8")

    def write_incoming_holding(self, entries):
        path = self.incoming / "holding" / "holding.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries, ensure_ascii=False),
                        encoding="utf-8")

    def write_work_holding(self, entries):
        path = self.workdir / "holding" / "holding.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries, ensure_ascii=False),
                        encoding="utf-8")

    def read_work_holding(self):
        path = self.workdir / "holding" / "holding.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def merge(self, **kwargs):
        kwargs.setdefault("run_id", RUN_ID)
        kwargs.setdefault("attempt", ATTEMPT)
        kwargs.setdefault("now", NOW)
        return sr.merge_records(self.incoming, self.workdir, **kwargs)


class BackfillTests(SaveRecordsBase):
    def test_backfill_only_touches_this_run(self):
        mine = f"2026-12-31-1200{TAG}.json"
        other = "2026-12-31-0700-r999999-a1.json"
        self.write_incoming_record(mine, {"publishResult": "pending"})
        # 歷史紀錄（別的 run）留在乾淨工作區 checkout 裡，不在
        # 本次 artifact 內；就算同名 pending 也不得被回填。
        self.write_work_record(other, {"publishResult": "pending"})
        summary = self.merge(main_result="success", backfill=True)
        mine_after = json.loads(
            (self.workdir / "edition_records" / mine)
            .read_text(encoding="utf-8"))
        other_after = json.loads(
            (self.workdir / "edition_records" / other)
            .read_text(encoding="utf-8"))
        self.assertEqual(mine_after["publishResult"], "success")
        self.assertEqual(other_after["publishResult"], "pending")
        self.assertEqual(summary["backfilled"], [mine])

    def test_backfill_failure_result(self):
        mine = f"2026-12-31-1200{TAG}.json"
        self.write_incoming_record(mine, {"publishResult": "pending"})
        self.merge(main_result="failure", backfill=True)
        after = json.loads(
            (self.workdir / "edition_records" / mine)
            .read_text(encoding="utf-8"))
        self.assertEqual(after["publishResult"], "failed")

    def test_bad_record_skipped_and_alarmed(self):
        bad = self.incoming / "edition_records" / "broken.json"
        bad.write_text("{not json", encoding="utf-8")
        good = f"2026-12-31-1200{TAG}.json"
        self.write_incoming_record(good, {"publishResult": "pending"})
        summary = self.merge()
        self.assertIn(good, summary["copied"])
        self.assertFalse(
            (self.workdir / "edition_records" / "broken.json").exists())
        self.assertTrue(
            any("broken.json" in a for a in summary["alarms"]),
            summary["alarms"])


class HoldingUnionTests(SaveRecordsBase):
    def test_union_removes_published_keys(self):
        (self.workdir / "news.json").write_text(json.dumps({
            "newsList": [{
                "sourceId": "govuk",
                "source": {"url": "https://example.com/a"},
                "url": "https://example.com/a",
            }]}), encoding="utf-8")
        fresh = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        self.write_incoming_holding([
            holding_entry("govuk", "https://example.com/a", fresh),
            holding_entry("nasa", "https://example.com/b", fresh),
        ])
        self.merge()
        kept = self.read_work_holding()
        self.assertEqual([e["story"]["sourceId"] for e in kept], ["nasa"])

    def test_union_reapplies_48h_and_cap60(self):
        old = (NOW - timedelta(hours=49)).isoformat(timespec="seconds")
        fresh = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        entries = [holding_entry("old", "https://example.com/old", old)]
        entries += [
            holding_entry(f"s{i:02d}", f"https://example.com/{i}",
                          (NOW - timedelta(minutes=i)).isoformat(
                              timespec="seconds"))
            for i in range(65)
        ]
        self.write_incoming_holding(entries)
        self.merge()
        kept = self.read_work_holding()
        self.assertEqual(len(kept), 60)
        urls = [e["story"]["url"] for e in kept]
        self.assertNotIn("https://example.com/old", urls)  # 48h 淘汰
        # 上限淘汰最舊：65 則新稿裡最舊的 5 則（minutes 最大）出局
        self.assertNotIn("https://example.com/64", urls)
        self.assertIn("https://example.com/0", urls)

    def test_empty_key_entries_preserved_not_collapsed(self):
        fresh = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        ghost1 = {"savedAt": fresh, "reason": "缺鍵一",
                  "story": {"title": {"zh": "無鍵一"}}}
        ghost2 = {"savedAt": fresh, "reason": "缺鍵二", "story": {}}
        self.write_work_holding([ghost1])
        self.write_incoming_holding([
            ghost2,
            holding_entry("nasa", "https://example.com/b", fresh),
        ])
        summary = self.merge()
        kept = self.read_work_holding()
        self.assertEqual(len(kept), 3)
        reasons = [e.get("reason") for e in kept]
        self.assertIn("缺鍵一", reasons)
        self.assertIn("缺鍵二", reasons)
        self.assertTrue(
            any("不參與去重" in a for a in summary["alarms"]),
            summary["alarms"])

    def test_savedat_compared_as_datetime_not_string(self):
        # 同鍵兩側：本地 +08:00 字串看起來「比較大」，實際時刻
        # 較舊；incoming 用 Z 表示較新的時刻，必須以 datetime
        # 判定 incoming 勝出（字串比會判錯）。
        local = holding_entry(
            "govuk", "https://example.com/a",
            "2026-12-31T10:00:00+08:00", title="本地舊稿")
        incoming = holding_entry(
            "govuk", "https://example.com/a",
            "2026-12-31T03:30:00Z", title="incoming 新稿")
        self.write_work_holding([local])
        self.write_incoming_holding([incoming])
        self.merge()
        kept = self.read_work_holding()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["story"]["title"]["zh"], "incoming 新稿")

    def test_unparseable_savedat_keeps_first_and_alarms(self):
        local = holding_entry(
            "govuk", "https://example.com/a", "not-a-date", title="先出現")
        incoming = holding_entry(
            "govuk", "https://example.com/a",
            (NOW - timedelta(hours=1)).isoformat(timespec="seconds"),
            title="後出現")
        self.write_work_holding([local])
        self.write_incoming_holding([incoming])
        summary = self.merge()
        kept = self.read_work_holding()
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["story"]["title"]["zh"], "先出現")
        self.assertTrue(
            any("無法解析" in a for a in summary["alarms"]),
            summary["alarms"])


class MinimalRecordTests(SaveRecordsBase):
    def test_marker_present_record_missing_writes_record_write_failed(self):
        self.write_marker({
            "runId": RUN_ID, "runAttempt": ATTEMPT,
            "date": "2026-12-30", "slot": "18:00",
            "startedAt": "2026-12-30T17:13:00+08:00", "skipped": False})
        summary = self.merge(main_result="failure", write_minimal=True)
        name = summary["minimalWritten"]
        self.assertIsNotNone(name)
        # 日期與版次以標記為準（標記是前一天 18:00，不是保存當下）
        self.assertTrue(name.startswith("2026-12-30-1800"), name)
        record = json.loads(
            (self.workdir / "edition_records" / name)
            .read_text(encoding="utf-8"))
        self.assertEqual(record["editionFailureCode"],
                         "RECORD_WRITE_FAILED")
        self.assertEqual(record["slot"], "18:00")

    def test_marker_absent_record_missing_writes_python_not_started(self):
        summary = self.merge(main_result="success", write_minimal=True)
        name = summary["minimalWritten"]
        self.assertIsNotNone(name)
        record = json.loads(
            (self.workdir / "edition_records" / name)
            .read_text(encoding="utf-8"))
        self.assertEqual(record["editionFailureCode"],
                         "PYTHON_NOT_STARTED")

    def test_record_present_no_minimal(self):
        mine = f"2026-12-31-1200{TAG}.json"
        self.write_incoming_record(mine, {"publishResult": "pending"})
        self.write_marker({
            "runId": RUN_ID, "runAttempt": ATTEMPT,
            "date": "2026-12-31", "slot": "12:00", "skipped": False})
        summary = self.merge(write_minimal=True)
        self.assertIsNone(summary["minimalWritten"])

    def test_skipped_marker_no_minimal(self):
        self.write_marker({
            "runId": RUN_ID, "runAttempt": ATTEMPT,
            "date": "2026-12-31", "slot": "12:00", "skipped": True})
        summary = self.merge(write_minimal=True)
        self.assertIsNone(summary["minimalWritten"])

    def test_download_failure_writes_nothing(self):
        missing = self.workdir.parent / "no-such-incoming"
        with self.assertRaises(sr.SaveRecordsError):
            sr.merge_records(missing, self.workdir, run_id=RUN_ID,
                             attempt=ATTEMPT, write_minimal=True, now=NOW)
        leftovers = list(
            (self.workdir / "edition_records").glob("*.json"))
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
