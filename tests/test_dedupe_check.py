"""dedupe_check.py 防重複檢查（冪等擴充）離線單元測試。

覆蓋工單要求：主時段已出刊→skip、主時段未出刊→run、補跑行為
與舊版 heredoc 等價（以舊邏輯參考實作逐項對照，含歷史條目）、
手動觸發已出刊→skip／未出刊→run、手動觸發在當日首時段前→以
前一日最後時段判定、force=true→run、news.json 讀不到→run
（fail-open）、updatedAt 恰等於 cutoff→skip（≥ 語意）。
Phase B 外評修復另覆蓋：force 程式層隔離（schedule+force 仍查、
--force "" 判 false）、GITHUB_OUTPUT 寫入 fail-open（不可寫路徑
exit 0、環境變數路徑）、主時段跨日遲到 cutoff（隔天凌晨啟動仍
以昨日抓取時刻判定、含跨年邊界）、updatedAt 格式邊界（Z 字尾、
不同 offset 同一時刻、無效字串／缺欄位／null 一律 fail-open）、
未知事件照常執行、不帶 --now 的預設路徑（注入固定日期）。
全部離線、只用暫存目錄與固定時間。
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dedupe_check as dc  # noqa: E402

TZ = timezone(timedelta(hours=8))


def tpe(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=TZ)


def old_retry_decision(cron, now, updated):
    """舊版 heredoc 的補跑邏輯（參考實作，逐字對照舊 workflow）。

    updated 為 None 代表舊版讀 news.json 丟例外（except→照常執行）。
    """
    retry_cutoff_hour = {
        "17 23 * * *": 6, "47 23 * * *": 6,
        "17 4 * * *": 11, "47 4 * * *": 11,
        "17 10 * * *": 17, "47 10 * * *": 17,
    }
    cutoff_hour = retry_cutoff_hour.get(cron, None)
    if cutoff_hour is None:
        return False
    cutoff = now.replace(hour=cutoff_hour, minute=13, second=0,
                         microsecond=0)
    if updated is None:
        return False
    return updated >= cutoff


class ScheduleMainCronTests(unittest.TestCase):
    def test_main_noon_already_published_skips(self):
        skip, msg = dc.decide_skip(
            event_name="schedule", schedule_cron="13 3 * * *",
            force=False, now=tpe(2026, 12, 31, 11, 20),
            updated_at=tpe(2026, 12, 31, 11, 18, 54))
        self.assertTrue(skip)
        self.assertIn("主時段排程", msg)

    def test_main_evening_already_published_skips(self):
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 9 * * *",
            force=False, now=tpe(2026, 12, 31, 17, 25),
            updated_at=tpe(2026, 12, 31, 17, 18, 54))
        self.assertTrue(skip)

    def test_main_noon_not_yet_published_runs(self):
        # 上次更新是晨版（07:0x），早於本時段抓取時刻 11:13 → 照常執行
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 3 * * *",
            force=False, now=tpe(2026, 12, 31, 11, 20),
            updated_at=tpe(2026, 12, 31, 7, 2, 10))
        self.assertFalse(skip)

    def test_main_evening_not_yet_published_runs(self):
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 9 * * *",
            force=False, now=tpe(2026, 12, 31, 17, 20),
            updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertFalse(skip)

    def test_main_updated_exactly_at_cutoff_skips(self):
        # ≥ 語意：恰等於抓取時刻也算已出刊
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 3 * * *",
            force=False, now=tpe(2026, 12, 31, 11, 13),
            updated_at=tpe(2026, 12, 31, 11, 13, 0))
        self.assertTrue(skip)


class ScheduleRetryEquivalenceTests(unittest.TestCase):
    """補跑路徑與舊版 heredoc 逐項等價（含未知 cron 與讀取失敗）。"""

    CRONS = ["17 4 * * *", "47 4 * * *", "17 10 * * *", "47 10 * * *",
             "17 23 * * *", "47 23 * * *", "13 3 * * *", "0 0 * * *"]
    NOWS = [tpe(2026, 12, 31, 7, 17), tpe(2026, 12, 31, 12, 17),
            tpe(2026, 12, 31, 12, 47), tpe(2026, 12, 31, 18, 47),
            tpe(2026, 12, 31, 23, 59)]
    UPDATEDS = [None,
                tpe(2026, 12, 30, 18, 2, 0),
                tpe(2026, 12, 31, 6, 13, 0),
                tpe(2026, 12, 31, 11, 12, 59),
                tpe(2026, 12, 31, 11, 13, 0),
                tpe(2026, 12, 31, 11, 58, 0),
                tpe(2026, 12, 31, 17, 13, 0),
                tpe(2026, 12, 31, 17, 18, 54)]

    def test_retry_crons_match_old_logic(self):
        # 只對舊表內/表外的補跑型 cron 對照：主時段 cron 在舊版
        # 永遠 run、新版改為會 skip，是本工單的刻意擴充，不在此列。
        for cron in self.CRONS:
            if cron in dc.MAIN_CRON_FETCH_HOUR:
                continue
            for now in self.NOWS:
                for updated in self.UPDATEDS:
                    expected = old_retry_decision(cron, now, updated)
                    skip, _ = dc.decide_skip(
                        event_name="schedule", schedule_cron=cron,
                        force=False, now=now, updated_at=updated)
                    self.assertEqual(
                        skip, expected,
                        f"cron={cron} now={now} updated={updated}")

    def test_retry_updated_exactly_at_cutoff_skips(self):
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="17 4 * * *",
            force=False, now=tpe(2026, 12, 31, 12, 17),
            updated_at=tpe(2026, 12, 31, 11, 13, 0))
        self.assertTrue(skip)

    def test_unknown_schedule_cron_runs(self):
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="0 0 * * *",
            force=False, now=tpe(2026, 12, 31, 12, 17),
            updated_at=tpe(2026, 12, 31, 11, 58, 0))
        self.assertFalse(skip)


class DispatchTests(unittest.TestCase):
    def test_dispatch_after_noon_published_skips(self):
        skip, msg = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=False, now=tpe(2026, 12, 31, 12, 18),
            updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertTrue(skip)
        self.assertIn("手動觸發", msg)

    def test_dispatch_after_evening_published_skips(self):
        skip, _ = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=False, now=tpe(2026, 12, 31, 21, 5),
            updated_at=tpe(2026, 12, 31, 17, 18, 54))
        self.assertTrue(skip)

    def test_dispatch_not_yet_published_runs(self):
        skip, _ = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=False, now=tpe(2026, 12, 31, 12, 18),
            updated_at=tpe(2026, 12, 31, 7, 2, 10))
        self.assertFalse(skip)

    def test_dispatch_before_first_slot_uses_yesterday_last(self):
        # 08:00 觸發：當日尚無時段屆期 → 目標為前一日 17:13；
        # 前一日晚版已出刊（17:20）→ skip
        skip, _ = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=False, now=tpe(2026, 12, 31, 8, 0),
            updated_at=tpe(2026, 12, 30, 17, 20, 0))
        self.assertTrue(skip)
        # 前一日晚版未出刊（上次是前一日午版）→ run
        skip, _ = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=False, now=tpe(2026, 12, 31, 8, 0),
            updated_at=tpe(2026, 12, 30, 12, 5, 0))
        self.assertFalse(skip)

    def test_dispatch_target_cutoff_values(self):
        cases = [
            (tpe(2026, 12, 31, 0, 30), tpe(2026, 12, 30, 17, 13)),
            (tpe(2026, 12, 31, 11, 12), tpe(2026, 12, 30, 17, 13)),
            (tpe(2026, 12, 31, 11, 13), tpe(2026, 12, 31, 11, 13)),
            (tpe(2026, 12, 31, 15, 0), tpe(2026, 12, 31, 11, 13)),
            (tpe(2026, 12, 31, 17, 13), tpe(2026, 12, 31, 17, 13)),
            (tpe(2026, 12, 31, 23, 59), tpe(2026, 12, 31, 17, 13)),
        ]
        for now, expected in cases:
            self.assertEqual(dc.dispatch_target_cutoff(now), expected,
                             f"now={now}")

    def test_force_bypasses_check(self):
        skip, msg = dc.decide_skip(
            event_name="workflow_dispatch", schedule_cron="",
            force=True, now=tpe(2026, 12, 31, 12, 18),
            updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertFalse(skip)
        self.assertIn("force", msg)


class FailOpenAndIoTests(unittest.TestCase):
    def test_unreadable_news_json_runs(self):
        skip, msg = dc.decide_skip(
            event_name="schedule", schedule_cron="13 3 * * *",
            force=False, now=tpe(2026, 12, 31, 11, 20), updated_at=None)
        self.assertFalse(skip)
        self.assertIn("無法讀取", msg)

    def test_read_updated_at_naive_assumed_taipei(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "news.json"
            path.write_text(json.dumps({"updatedAt": "2026-12-31T11:18:54"}),
                            encoding="utf-8")
            updated = dc.read_updated_at(path)
        self.assertEqual(updated, tpe(2026, 12, 31, 11, 18, 54))

    def test_read_updated_at_missing_file_raises(self):
        with self.assertRaises(Exception):
            dc.read_updated_at(Path("/nonexistent/news.json"))


class CliTests(unittest.TestCase):
    """main() 端到端：GITHUB_OUTPUT 介面與舊步驟相同（skip=…）。"""

    def run_cli(self, tmp, *, event, cron="", force="false", now,
                updated_text=None):
        news = Path(tmp) / "news.json"
        if updated_text is not None:
            news.write_text(json.dumps({"updatedAt": updated_text}),
                            encoding="utf-8")
        output = Path(tmp) / "github_output.txt"
        rc = dc.main([
            "--event", event, "--schedule", cron, "--force", force,
            "--now", now.isoformat(), "--news-json", str(news),
            "--github-output", str(output),
        ])
        self.assertEqual(rc, 0)
        return output.read_text(encoding="utf-8")

    def test_cli_main_cron_skip_writes_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_cli(tmp, event="schedule", cron="13 3 * * *",
                               now=tpe(2026, 12, 31, 11, 20),
                               updated_text="2026-12-31T11:18:54+08:00")
        self.assertIn("skip=true", out)

    def test_cli_dispatch_force_writes_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_cli(tmp, event="workflow_dispatch", force="true",
                               now=tpe(2026, 12, 31, 12, 18),
                               updated_text="2026-12-31T11:57:44+08:00")
        self.assertIn("skip=false", out)

    def test_cli_missing_news_json_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_cli(tmp, event="schedule", cron="17 4 * * *",
                               now=tpe(2026, 12, 31, 12, 17),
                               updated_text=None)
        self.assertIn("skip=false", out)


class ForceIsolationTests(unittest.TestCase):
    """F1：force 後門程式層隔離——僅 workflow_dispatch 有效，
    schedule 誤帶 force 時印警告並照常執行防重檢查。"""

    def test_schedule_force_still_checks_and_skips(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            skip, _ = dc.decide_skip(
                event_name="schedule", schedule_cron="13 3 * * *",
                force=True, now=tpe(2026, 12, 31, 11, 20),
                updated_at=tpe(2026, 12, 31, 11, 18, 54))
        self.assertTrue(skip)
        self.assertIn("警告", buf.getvalue())
        self.assertIn("force", buf.getvalue())

    def test_schedule_force_not_published_runs(self):
        with contextlib.redirect_stdout(io.StringIO()):
            skip, _ = dc.decide_skip(
                event_name="schedule", schedule_cron="13 9 * * *",
                force=True, now=tpe(2026, 12, 31, 17, 20),
                updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertFalse(skip)


class CrossDayMainCutoffTests(unittest.TestCase):
    """F3：主時段 run 跨日遲到啟動（排程大延遲拖過午夜）時，
    cutoff 取最近一次已屆的抓取時刻，不把昨日已出刊誤判未出刊。"""

    def test_evening_cron_next_day_0010_skips(self):
        # 17:13 班隔天 00:10 啟動＋昨日晚版已出刊（17:18）→ skip
        cutoff, _ = dc.schedule_cutoff("13 9 * * *", tpe(2027, 1, 1, 0, 10))
        self.assertEqual(cutoff, tpe(2026, 12, 31, 17, 13))
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 9 * * *",
            force=False, now=tpe(2027, 1, 1, 0, 10),
            updated_at=tpe(2026, 12, 31, 17, 18, 54))
        self.assertTrue(skip)

    def test_noon_cron_next_day_0030_skips(self):
        # 11:13 班隔天 00:30 啟動＋昨日午版已出刊（11:57）→ skip
        cutoff, _ = dc.schedule_cutoff("13 3 * * *", tpe(2027, 1, 1, 0, 30))
        self.assertEqual(cutoff, tpe(2026, 12, 31, 11, 13))
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 3 * * *",
            force=False, now=tpe(2027, 1, 1, 0, 30),
            updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertTrue(skip)

    def test_new_year_boundary_exact_cutoff_skips(self):
        # 跨年邊界：updatedAt 恰等於昨日抓取時刻（≥ 語意）→ skip
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 9 * * *",
            force=False, now=tpe(2027, 1, 1, 0, 5),
            updated_at=tpe(2026, 12, 31, 17, 13, 0))
        self.assertTrue(skip)

    def test_new_year_boundary_evening_not_published_runs(self):
        # 跨年邊界反向：昨日晚版未出刊（上次是昨日午版）→ 照常執行，
        # 不被跨日 cutoff 誤略。
        skip, _ = dc.decide_skip(
            event_name="schedule", schedule_cron="13 9 * * *",
            force=False, now=tpe(2027, 1, 1, 0, 10),
            updated_at=tpe(2026, 12, 31, 11, 57, 44))
        self.assertFalse(skip)

    def test_same_day_cutoff_unchanged(self):
        # 正常準時情境與舊行為完全一致：cutoff 即當日抓取時刻，
        # now 恰等於抓取時刻也不減一天。
        cutoff, _ = dc.schedule_cutoff("13 3 * * *",
                                       tpe(2026, 12, 31, 11, 20))
        self.assertEqual(cutoff, tpe(2026, 12, 31, 11, 13))
        cutoff, _ = dc.schedule_cutoff("13 9 * * *",
                                       tpe(2026, 12, 31, 17, 13))
        self.assertEqual(cutoff, tpe(2026, 12, 31, 17, 13))


class UpdatedAtFormatTests(unittest.TestCase):
    """F4：updatedAt 格式邊界——Z 字尾與不同 offset 表示同一時刻
    時判定一致；本站實際格式（+08:00）行為不變。"""

    def _read(self, tmp, text):
        path = Path(tmp) / "news.json"
        path.write_text(json.dumps({"updatedAt": text}), encoding="utf-8")
        return dc.read_updated_at(path)

    def test_z_suffix_parsed_as_utc(self):
        with tempfile.TemporaryDirectory() as tmp:
            updated = self._read(tmp, "2026-12-31T09:13:00Z")
        self.assertEqual(updated, tpe(2026, 12, 31, 17, 13, 0))

    def test_offsets_same_instant_same_decision(self):
        texts = ["2026-12-31T11:18:54+00:00",
                 "2026-12-31T19:18:54+08:00",
                 "2026-12-31T11:18:54Z"]
        parsed, decisions = [], []
        for text in texts:
            with tempfile.TemporaryDirectory() as tmp:
                updated = self._read(tmp, text)
            parsed.append(updated)
            skip, _ = dc.decide_skip(
                event_name="schedule", schedule_cron="13 9 * * *",
                force=False, now=tpe(2026, 12, 31, 20, 0),
                updated_at=updated)
            decisions.append(skip)
        self.assertEqual(parsed, [tpe(2026, 12, 31, 19, 18, 54)] * 3)
        self.assertEqual(decisions, [True, True, True])


class CliFailOpenEdgeTests(unittest.TestCase):
    """F4：CLI 層 fail-open 邊界（壞 updatedAt／缺欄位／null／
    未知事件／--force 空字串）。"""

    def run_cli_raw(self, tmp, payload_text, *, event="schedule",
                    cron="13 3 * * *", extra_args=()):
        news = Path(tmp) / "news.json"
        if payload_text is not None:
            news.write_text(payload_text, encoding="utf-8")
        output = Path(tmp) / "github_output.txt"
        rc = dc.main([
            "--event", event, "--schedule", cron,
            "--now", tpe(2026, 12, 31, 11, 20).isoformat(),
            "--news-json", str(news),
            "--github-output", str(output), *extra_args,
        ])
        return rc, (output.read_text(encoding="utf-8")
                    if output.exists() else "")

    def test_cli_invalid_updated_at_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self.run_cli_raw(
                tmp, json.dumps({"updatedAt": "not-a-date"}))
        self.assertEqual(rc, 0)
        self.assertIn("skip=false", out)

    def test_cli_missing_updated_at_field_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self.run_cli_raw(tmp, json.dumps({"foo": 1}))
        self.assertEqual(rc, 0)
        self.assertIn("skip=false", out)

    def test_cli_null_updated_at_fail_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self.run_cli_raw(
                tmp, json.dumps({"updatedAt": None}))
        self.assertEqual(rc, 0)
        self.assertIn("skip=false", out)

    def test_cli_unknown_event_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self.run_cli_raw(
                tmp, json.dumps({"updatedAt": "2026-12-31T11:18:54+08:00"}),
                event="push", cron="")
        self.assertEqual(rc, 0)
        self.assertIn("skip=false", out)

    def test_cli_force_empty_string_is_false(self):
        # 排程觸發時 workflow 傳入的 --force 是空字串，須判為 false：
        # 主時段已出刊 → 檢查照常執行、寫 skip=true。
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self.run_cli_raw(
                tmp, json.dumps({"updatedAt": "2026-12-31T11:18:54+08:00"}),
                extra_args=("--force", ""))
        self.assertEqual(rc, 0)
        self.assertIn("skip=true", out)


class OutputWriteFailOpenTests(unittest.TestCase):
    """F2：GITHUB_OUTPUT 寫入層 fail-open——寫入失敗永不擋出刊。"""

    def test_cli_unwritable_output_path_exit_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            news = Path(tmp) / "news.json"
            news.write_text(json.dumps(
                {"updatedAt": "2026-12-31T11:18:54+08:00"}),
                encoding="utf-8")
            bad_output = Path(tmp) / "no_such_dir" / "out.txt"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = dc.main([
                    "--event", "schedule", "--schedule", "13 3 * * *",
                    "--now", tpe(2026, 12, 31, 11, 20).isoformat(),
                    "--news-json", str(news),
                    "--github-output", str(bad_output),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("警告", buf.getvalue())
            self.assertIn("skip=true", buf.getvalue())

    def test_cli_github_output_from_env(self):
        # 不帶 --github-output、改以 GITHUB_OUTPUT 環境變數 → 正確寫入
        with tempfile.TemporaryDirectory() as tmp:
            news = Path(tmp) / "news.json"
            news.write_text(json.dumps(
                {"updatedAt": "2026-12-31T11:18:54+08:00"}),
                encoding="utf-8")
            output = Path(tmp) / "env_output.txt"
            with mock.patch.dict(os.environ,
                                 {"GITHUB_OUTPUT": str(output)}):
                rc = dc.main([
                    "--event", "schedule", "--schedule", "13 3 * * *",
                    "--now", tpe(2026, 12, 31, 11, 20).isoformat(),
                    "--news-json", str(news),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("skip=true",
                          output.read_text(encoding="utf-8"))


class _FixedDatetime(datetime):
    """固定「現在」的 datetime 子類，供不帶 --now 的預設路徑測試
    注入（取代 dedupe_check 模組內的 datetime 參照）。"""
    FIXED = None

    @classmethod
    def now(cls, tz=None):
        fixed = cls.FIXED
        if tz is not None:
            return fixed.astimezone(tz)
        return fixed.replace(tzinfo=None)


class DefaultNowPathTests(unittest.TestCase):
    """F4：不帶 --now 時 main() 以當下台北時間判定（注入固定日期
    驗證不爆炸且判定合理）。"""

    def test_main_without_now_uses_today(self):
        _FixedDatetime.FIXED = tpe(2026, 12, 31, 12, 18)
        with tempfile.TemporaryDirectory() as tmp:
            news = Path(tmp) / "news.json"
            news.write_text(json.dumps(
                {"updatedAt": "2026-12-31T11:57:44+08:00"}),
                encoding="utf-8")
            output = Path(tmp) / "github_output.txt"
            with mock.patch.object(dc, "datetime", _FixedDatetime):
                rc = dc.main([
                    "--event", "workflow_dispatch",
                    "--news-json", str(news),
                    "--github-output", str(output),
                ])
            self.assertEqual(rc, 0)
            # 固定「今天」為 12/31 12:18：手動觸發目標為當日 11:13，
            # 午版已出刊（11:57）→ skip=true
            self.assertIn("skip=true",
                          output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
