"""精簡模式步驟 4 測試（規格 5.D／5.G）：prepare 取代矩陣、
slimMode 旗標通道（news.json 頂層／manifest／出刊紀錄）。

fixture 沿用 test_staged_publish 的 make_payload／fake_runner
（importlib 以檔案路徑載入，不受 sys.path 影響）。
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import prepare_edition as prep  # noqa: E402


def _load_sibling(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tsp = _load_sibling("test_staged_publish")
ter = _load_sibling("test_edition_records")

DATE = tsp.DATE
SLOT = tsp.SLOT
OLD_UPDATED = "2026-12-27T05:20:00+08:00"
NEW_UPDATED = "2026-12-27T05:50:00+08:00"


def shaped_payload(tw_n, intl_n, *, degraded=0, slim=False,
                   updated=OLD_UPDATED):
    """以 staged fixture 的 4+4 成品為底，裁成指定分區則數，
    並設定 degradedCount／slimMode。"""
    payload = tsp.make_payload(DATE, updated)
    stories = payload["stories"]
    tw = [s for s in stories if s["zone"] == "taiwan"][:tw_n]
    intl = [s for s in stories if s["zone"] == "international"][:intl_n]
    kept = tw + intl
    for story in kept[:degraded]:
        story["degraded"] = True
    payload["stories"] = kept
    payload["newsList"] = kept
    payload["degradedUsed"] = degraded > 0
    payload["degradedCount"] = degraded
    payload["slimMode"] = slim
    return payload


def write_json(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


class ReplacementDecisionTests(unittest.TestCase):
    def test_matrix_all_branches(self):
        old = {"slim": True, "taiwan": 5, "international": 4,
               "degraded": 1}
        # 新非精簡：兩區不減＋模板不增 → 取代
        ok, _ = prep.replacement_decision(
            old, {"slim": False, "taiwan": 5, "international": 5,
                  "degraded": 1})
        self.assertTrue(ok)
        # 新非精簡但一區減少 → 不取代
        ok, _ = prep.replacement_decision(
            old, {"slim": False, "taiwan": 4, "international": 6,
                  "degraded": 0})
        self.assertFalse(ok)
        # 新非精簡但模板增加 → 不取代
        ok, _ = prep.replacement_decision(
            old, {"slim": False, "taiwan": 6, "international": 6,
                  "degraded": 2})
        self.assertFalse(ok)
        # 雙精簡：總數不減＋模板不增 → 取代（分區可不同）
        ok, _ = prep.replacement_decision(
            old, {"slim": True, "taiwan": 4, "international": 5,
                  "degraded": 1})
        self.assertTrue(ok)
        # 雙精簡但總數減少 → 不取代
        ok, _ = prep.replacement_decision(
            old, {"slim": True, "taiwan": 4, "international": 4,
                  "degraded": 0})
        self.assertFalse(ok)
        # 舊非精簡 → 永不取代
        ok, _ = prep.replacement_decision(
            {"slim": False, "taiwan": 4, "international": 4,
             "degraded": 0},
            {"slim": False, "taiwan": 7, "international": 7,
             "degraded": 0})
        self.assertFalse(ok)


class PrepareReplacementFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        formal = tsp.make_payload(DATE, tsp.FORMAL_UPDATED)
        write_json(self.root / "news.json", formal)
        write_json(self.root / "news_archive.json", [formal])
        write_json(self.root / "stockpile.json", [])
        self.addCleanup(self._tmp.cleanup)
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop("TRANSBRIEF_SLIM_MODE", None)

    def prepare(self, payload, **kwargs):
        runner, calls = tsp.fake_runner(payload)
        rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner,
                              **kwargs)
        return rc, calls

    def seed_old_slim(self):
        old = shaped_payload(5 - 1, 4, degraded=1, slim=True)
        # shaped_payload 的台灣來源只有 4 個 fixture；用 4+4 起手
        rc, _ = self.prepare(old)
        self.assertEqual(rc, 0)
        return old

    def pending_news(self):
        return json.loads(
            (self.root / "pending" / "news.json").read_text(
                encoding="utf-8"))

    def pending_manifest(self):
        return json.loads(
            (self.root / "pending" / "manifest.json").read_text(
                encoding="utf-8"))

    def test_manifest_carries_slim_flag(self):
        rc, _ = self.prepare(shaped_payload(4, 4, slim=True))
        self.assertEqual(rc, 0)
        self.assertTrue(self.pending_manifest()["slimMode"])
        rc, _ = self.prepare(
            shaped_payload(4, 4, slim=False, updated=NEW_UPDATED),
            force=True)
        self.assertEqual(rc, 0)
        self.assertFalse(self.pending_manifest()["slimMode"])

    def test_better_nonslim_replaces_old_slim(self):
        self.seed_old_slim()  # TW4 INTL4 deg1 slim
        new = shaped_payload(4, 4, degraded=1, slim=False,
                             updated=NEW_UPDATED)
        rc, calls = self.prepare(new)
        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 1)  # 有重新準備
        pending = self.pending_news()
        self.assertEqual(pending["updatedAt"], NEW_UPDATED)
        self.assertFalse(pending["slimMode"])
        manifest = self.pending_manifest()
        self.assertFalse(manifest["slimMode"])
        self.assertTrue(manifest["replacement"]["replaced"])

    def test_worse_nonslim_does_not_replace(self):
        self.seed_old_slim()
        before = (self.root / "pending" / "news.json").read_bytes()
        # 新版非精簡但模板變多（2 > 1）→ 矩陣擋下
        new = shaped_payload(4, 4, degraded=2, slim=False,
                             updated=NEW_UPDATED)
        rc, calls = self.prepare(new)
        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(
            (self.root / "pending" / "news.json").read_bytes(), before)
        manifest = self.pending_manifest()
        decision = manifest["lastReplacementDecision"]
        self.assertFalse(decision["replaced"])
        self.assertIn("模板", decision["reason"])

    def test_slim_vs_slim_total_rule(self):
        self.seed_old_slim()  # 總 8 則
        # 雙精簡、總數相同、模板不增 → 取代
        new = shaped_payload(4, 4, degraded=1, slim=True,
                             updated=NEW_UPDATED)
        rc, _ = self.prepare(new)
        self.assertEqual(rc, 0)
        self.assertEqual(self.pending_news()["updatedAt"], NEW_UPDATED)
        self.assertTrue(self.pending_manifest()["slimMode"])

    def test_old_nonslim_never_replaced(self):
        rc, _ = self.prepare(shaped_payload(4, 4, slim=False))
        self.assertEqual(rc, 0)
        better = shaped_payload(4, 4, slim=False, updated=NEW_UPDATED)
        rc, calls = self.prepare(better)
        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 0)  # 直接略過、沒重跑
        self.assertEqual(self.pending_news()["updatedAt"], OLD_UPDATED)

    def test_switch_off_skips_replacement_path(self):
        self.seed_old_slim()
        os.environ["TRANSBRIEF_SLIM_MODE"] = "off"
        new = shaped_payload(4, 4, slim=False, updated=NEW_UPDATED)
        rc, calls = self.prepare(new)
        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(self.pending_news()["updatedAt"], OLD_UPDATED)

    def test_mid_commit_failure_restores_old_pending(self):
        self.seed_old_slim()
        before_news = (self.root / "pending" / "news.json").read_bytes()
        before_manifest = (
            self.root / "pending" / "manifest.json").read_bytes()
        new = shaped_payload(4, 4, degraded=0, slim=False,
                             updated=NEW_UPDATED)
        runner, _calls = tsp.fake_runner(new)
        # 寫入段中途失敗：檔案已逐一覆寫後，build_manifest 拋錯
        # → 備份還原、例外照常外傳（不吞）。
        with mock.patch.object(prep, "build_manifest",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                prep.run_prepare(self.root, DATE, SLOT, runner=runner)
        self.assertEqual(
            (self.root / "pending" / "news.json").read_bytes(),
            before_news)
        self.assertEqual(
            (self.root / "pending" / "manifest.json").read_bytes(),
            before_manifest)
        ok, _why = prep.pending_product_ok(self.root, DATE, SLOT)
        self.assertTrue(ok)
        self.assertFalse((self.root / "pending" / ".backup").exists())

    def test_already_switched_guard_function(self):
        self.seed_old_slim()
        manifest = self.pending_manifest()
        self.assertFalse(
            prep._pending_already_switched(self.root, manifest))
        # 模擬 switch 已取用：正式檔全部換成 pending 成品
        for name in ("news.json", "news_archive.json",
                     "stockpile.json"):
            (self.root / name).write_bytes(
                (self.root / "pending" / name).read_bytes())
        self.assertTrue(
            prep._pending_already_switched(self.root, manifest))


class PendingSlimManifestOnlyTests(unittest.TestCase):
    """F7：_pending_slim 以 manifest 為準——manifest 缺
    slimMode 欄位 → 非精簡，不退讀 news.json 內文旗標。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        pending = self.root / "pending"
        pending.mkdir(parents=True)
        # 內文旗標是 True，但 manifest 沒有 slimMode 欄位。
        write_json(pending / "news.json", {"slimMode": True})

    def test_manifest_missing_field_means_not_slim(self):
        self.assertFalse(prep._pending_slim(self.root, {}))
        self.assertFalse(prep._pending_slim(self.root, None))
        self.assertFalse(prep._pending_slim(
            self.root, {"editionDate": DATE}))

    def test_manifest_field_decides(self):
        self.assertTrue(prep._pending_slim(
            self.root, {"slimMode": True}))
        self.assertFalse(prep._pending_slim(
            self.root, {"slimMode": False}))


class AlreadySwitchedDigestGuardTests(PrepareReplacementFlowTests):
    """F8：manifest 條目 sha256 全部缺失 → 不得回 True。"""

    def test_all_digests_missing_returns_false(self):
        self.seed_old_slim()
        manifest = self.pending_manifest()
        for entry in manifest["files"].values():
            entry["sha256"] = None
        self.assertFalse(
            prep._pending_already_switched(self.root, manifest))


class BackupSafetyTests(PrepareReplacementFlowTests):
    """F2：備份安全——BaseException 也還原、還原失敗保留
    備份、備份經 .tmp 中轉、啟動殘留備份恢復。"""

    def test_keyboard_interrupt_restores_and_propagates(self):
        self.seed_old_slim()
        before_news = (self.root / "pending" / "news.json").read_bytes()
        new = shaped_payload(4, 4, degraded=0, slim=False,
                             updated=NEW_UPDATED)
        runner, _calls = tsp.fake_runner(new)
        with mock.patch.object(prep, "build_manifest",
                               side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                prep.run_prepare(self.root, DATE, SLOT, runner=runner)
        self.assertEqual(
            (self.root / "pending" / "news.json").read_bytes(),
            before_news)
        ok, _why = prep.pending_product_ok(self.root, DATE, SLOT)
        self.assertTrue(ok)
        # 還原成功 → 備份照常刪除。
        self.assertFalse((self.root / "pending" / ".backup").exists())

    def test_restore_failure_keeps_backup(self):
        self.seed_old_slim()
        new = shaped_payload(4, 4, degraded=0, slim=False,
                             updated=NEW_UPDATED)
        runner, _calls = tsp.fake_runner(new)
        with mock.patch.object(
                prep, "build_manifest",
                side_effect=prep._PrepareCommitFail("commit boom")), \
                mock.patch.object(prep, "_restore_pending",
                                  return_value=False):
            rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner)
        self.assertEqual(rc, 1)
        backup = self.root / "pending" / ".backup"
        self.assertTrue(backup.is_dir())
        self.assertTrue((backup / "news.json").exists())

    def test_snapshot_goes_through_tmp_dir(self):
        self.seed_old_slim()
        pending = self.root / "pending"
        # 預置半成品 .tmp 與舊 .backup：snapshot 後 .tmp 消失、
        # .backup 是當下成品的完整複本。
        junk_tmp = pending / ".backup.tmp"
        junk_tmp.mkdir()
        (junk_tmp / "junk").write_text("x", encoding="utf-8")
        backup = prep._snapshot_pending(pending)
        self.assertEqual(backup, pending / ".backup")
        self.assertFalse(junk_tmp.exists())
        self.assertEqual(
            (backup / "news.json").read_bytes(),
            (pending / "news.json").read_bytes())
        self.assertTrue((backup / "manifest.json").exists())

    def test_residual_backup_restores_corrupt_pending(self):
        self.seed_old_slim()
        pending = self.root / "pending"
        original = (pending / "news.json").read_bytes()
        # 先把好成品複製成殘留備份，再弄壞 pending 本體。
        backup = pending / ".backup"
        backup.mkdir()
        for name in ("news.json", "news_archive.json",
                     "stockpile.json", "manifest.json"):
            (backup / name).write_bytes((pending / name).read_bytes())
        (pending / "news.json").write_bytes(b"corrupted")
        # 本輪產出更差（模板變多）：若恢復成功，矩陣會擋下、
        # pending 留在還原後的舊版；若沒恢復，會被直接重寫。
        worse = shaped_payload(4, 4, degraded=2, slim=False,
                               updated=NEW_UPDATED)
        rc, _calls = self.prepare(worse)
        self.assertEqual(rc, 0)
        self.assertEqual(
            (pending / "news.json").read_bytes(), original)
        self.assertFalse(backup.exists())
        ok, _why = prep.pending_product_ok(self.root, DATE, SLOT)
        self.assertTrue(ok)

    def test_residual_backup_cleaned_when_pending_intact(self):
        rc, _ = self.prepare(shaped_payload(4, 4, slim=False))
        self.assertEqual(rc, 0)
        backup = self.root / "pending" / ".backup"
        backup.mkdir()
        (backup / "junk").write_text("x", encoding="utf-8")
        rc, calls = self.prepare(
            shaped_payload(4, 4, slim=False, updated=NEW_UPDATED))
        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 0)  # 完整成品照常略過
        self.assertFalse(backup.exists())


class SwitchDuringGenerationTests(PrepareReplacementFlowTests):
    """F9：產稿期間 pending 被 switch 取用 → 寫入前複查擋下
    取代，pending 原封不動、原因補記 manifest。"""

    def test_switch_consumption_during_generation_aborts(self):
        self.seed_old_slim()
        before_news = (self.root / "pending" / "news.json").read_bytes()
        new = shaped_payload(4, 4, degraded=0, slim=False,
                             updated=NEW_UPDATED)

        def consuming_runner(root, staging):
            # 模擬產稿期間 switch 已把 pending 搬上正式區。
            for name in ("news.json", "news_archive.json",
                         "stockpile.json"):
                (Path(root) / name).write_bytes(
                    (Path(root) / "pending" / name).read_bytes())
            write_json(Path(staging) / "news.json", new)
            write_json(Path(staging) / "news_archive.json", [new])
            write_json(Path(staging) / "stockpile.json", [])
            return 0

        rc = prep.run_prepare(self.root, DATE, SLOT,
                              runner=consuming_runner)
        self.assertEqual(rc, 0)
        self.assertEqual(
            (self.root / "pending" / "news.json").read_bytes(),
            before_news)
        manifest = self.pending_manifest()
        decision = manifest["lastReplacementDecision"]
        self.assertFalse(decision["replaced"])
        self.assertIn("取用", decision["reason"])


class SlimFlagChannelRecordTests(ter.MainRecordBase):
    """news.json 頂層 slimMode＋出刊紀錄 slimMode／slimConvergence
    （call_model 被 mock、generated 帶 slim 彙總）。"""

    SLIM_SUMMARY = {
        "slimMode": True, "enabled": True, "budgetSeconds": 720,
        "converged": True,
        "convergedZones": ["international"],
        "reason": "write_deadline", "phase": "write",
        "zone": "international",
        "triggeredElapsedSeconds": 731.5, "overshootSeconds": 11.5,
        "zoneCountsAtTrigger": {"taiwan": 7, "international": 3},
        "zoneCountsFinal": {"taiwan": 7, "international": 7},
        "suppressedCalls": 1, "suppressedRewrites": 2,
        "rewriteOutcomeStates": {
            "accepted": 0, "failed": 0, "skippedSlim": 1,
            "exhausted": 0},
        "noProgress": {}, "fallback": False, "fallbackError": None,
        "zoneTriggers": [],
    }

    def test_slim_fields_reach_news_and_record(self):
        articles, generated = ter.clean_edition()
        generated = dict(generated)
        generated["slim"] = dict(self.SLIM_SUMMARY)
        rc, _out = self.run_main(payload=(articles, generated))
        self.assertEqual(rc, 0)
        news = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertTrue(news["slimMode"])
        files = self.record_files()
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertTrue(record["slimMode"])
        convergence = record["slimConvergence"]
        self.assertEqual(convergence["reason"], "write_deadline")
        self.assertEqual(convergence["suppressedRewrites"], 2)
        self.assertEqual(
            convergence["rewriteOutcomeStates"]["skippedSlim"], 1)

    def test_no_slim_summary_means_false_and_none(self):
        rc, _out = self.run_main()
        self.assertEqual(rc, 0)
        news = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertFalse(news["slimMode"])
        record = json.loads(
            self.record_files()[0].read_text(encoding="utf-8"))
        self.assertFalse(record["slimMode"])
        self.assertIsNone(record["slimConvergence"])


if __name__ == "__main__":
    unittest.main()
