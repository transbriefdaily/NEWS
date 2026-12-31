"""Offline tests: 預排發布第一階段（準備模式＋切換程式，2026-12-27）。

覆蓋：準備產出 pending＋manifest、補跑防重複、準備失敗不污染待發區、
切換冪等、舊 pending／舊 updatedAt 被拒、雜湊不符被拒、無 pending
安全略過、遲到切換可切、影子模式不動檔案、git 提交、以及
update_news.py 的 TRANSBRIEF_DATA_DIR 資料目錄覆寫。
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import prepare_edition as prep  # noqa: E402
import switch_edition as sw  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TZ = dt.timezone(dt.timedelta(hours=8))
DATE = "2026-12-27"
SLOT = "07:00"
FORMAL_UPDATED = "2026-12-27T04:00:00+08:00"
PENDING_UPDATED = "2026-12-27T05:20:00+08:00"

TW_SPECS = [
    ("tw_ey", "TW", "www.ey.gov.tw", "安全與外交"),
    ("moea", "TW", "www.moea.gov.tw", "能源與物價"),
    ("motc", "TW", "www.motc.gov.tw", "金融與貿易"),
    ("moi", "TW", "www.moi.gov.tw", "科技與供應鏈"),
]
INTL_SPECS = [
    ("govuk", "GB", "www.gov.uk", "安全與外交"),
    ("nasa", "US", "www.nasa.gov", "能源與物價"),
    ("state", "US", "www.state.gov", "金融與貿易"),
    ("noaa", "US", "www.noaa.gov", "科技與供應鏈"),
]
CAT_EN = {"安全與外交": "Security & Diplomacy", "能源與物價": "Energy & Prices",
          "金融與貿易": "Finance & Trade", "科技與供應鏈": "Technology & Supply Chain"}


def make_story(idx, zone, source_id, region, host, cat_zh):
    if zone == "taiwan":
        impact = {"kind": "local", "relevant": True,
                  "zh": "本則新聞直接影響台灣民眾的生活與相關政策執行情形。",
                  "en": "This story directly affects daily life in Taiwan."}
    else:
        impact = {"kind": "indirect", "relevant": True,
                  "zh": "透過供應鏈與市場傳導，可能影響台灣相關產業發展。",
                  "en": "Through supply chains and markets, this may affect industries in Taiwan."}
    url = f"https://{host}/news/item-{idx}"
    return {
        "id": f"{DATE}-t{idx}",
        "sourceId": source_id, "sourceIndex": idx,
        "region": region, "zone": zone, "url": url, "importance": 3,
        "impact": impact,
        "publishedAt": "2026-12-27T04:30:00+08:00",
        "category": {"zh": cat_zh, "en": CAT_EN[cat_zh]},
        "title": {"zh": f"測試新聞標題說明{cat_zh}最新發展",
                  "en": f"Test headline {idx} about new developments"},
        "summary": {"zh": "這是測試新聞的中文摘要，說明事件的來龍去脈與重點。",
                    "en": f"This is the English summary of test story {idx}."},
        "content": {"zh": "這是測試新聞的中文內文，詳細說明事件經過與相關背景資訊。",
                    "en": f"This is the English body of test story {idx} with details."},
        "source": {
            "id": source_id, "name": f"Test Source {idx}", "url": url,
            "publishedAt": "2026-12-27T04:30:00+08:00",
            "accessedAt": "2026-12-27T05:20:00+08:00",
            "status": "verified",
            "license": "CC BY 4.0",
            "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "Test Source",
        },
        "editorial": {"verified": True, "note": "編輯分析：測試資料。"},
        "degraded": False,
    }


def make_payload(date_str, updated_at):
    stories = []
    idx = 0
    for source_id, region, host, cat in TW_SPECS:
        idx += 1
        stories.append(make_story(idx, "taiwan", source_id, region, host, cat))
    for source_id, region, host, cat in INTL_SPECS:
        idx += 1
        stories.append(make_story(idx, "international", source_id, region, host, cat))
    return {
        "editionDate": date_str, "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "updatedAt": updated_at, "date": date_str,
        "hook": "本版重點：測試新聞彙整。",
        "newsList": stories, "stories": stories,
        "taiwanImpact": {key: "測試影響說明文字，內容僅供測試使用。"
                         for key in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {key: "Test impact text for testing only."
                           for key in ("security", "energy", "finance", "tech", "conclusion")},
        "degradedUsed": False, "degradedCount": 0, "degradedNote": "",
        "editionSize": "focused",
        "editionRecord": {"generationMode": "normal", "editionSize": "focused"},
    }


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")


def fake_runner(payload, rc=0, with_stockpile=True):
    calls = {"n": 0}

    def runner(root, staging):
        calls["n"] += 1
        if rc == 0:
            write_json(Path(staging) / "news.json", payload)
            write_json(Path(staging) / "news_archive.json", [payload])
            if with_stockpile:
                write_json(Path(staging) / "stockpile.json", [])
        return rc

    return runner, calls


class StagedPublishTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.formal = make_payload(DATE, FORMAL_UPDATED)
        write_json(self.root / "news.json", self.formal)
        write_json(self.root / "news_archive.json", [self.formal])
        write_json(self.root / "stockpile.json", [])
        self.new_payload = make_payload(DATE, PENDING_UPDATED)

    def tearDown(self):
        self._tmp.cleanup()

    def prepare(self, payload=None, **kwargs):
        runner, calls = fake_runner(payload or self.new_payload)
        rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner, **kwargs)
        return rc, calls

    # ---------------------------------------------------------- 準備模式

    def test_prepare_creates_pending_with_manifest(self):
        rc, _ = self.prepare()
        self.assertEqual(rc, 0)
        pending = self.root / "pending"
        for name in prep.DATA_FILES:
            self.assertTrue((pending / name).exists(), name)
        manifest = json.loads((pending / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["editionDate"], DATE)
        self.assertEqual(manifest["slot"], SLOT)
        self.assertEqual(manifest["scheduledPublishAt"], f"{DATE}T07:00:00+08:00")
        self.assertEqual(manifest["newsUpdatedAt"], PENDING_UPDATED)
        self.assertEqual(manifest["previousFormalUpdatedAt"], FORMAL_UPDATED)
        self.assertEqual(manifest["selectedTaiwan"], 4)
        self.assertEqual(manifest["selectedInternational"], 4)
        self.assertFalse(manifest["degradedUsed"])
        for name, entry in manifest["files"].items():
            self.assertEqual(entry["sha256"], prep.sha256_file(pending / name))
        # 正式版完全沒被碰
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)

    def test_prepare_skips_when_pending_current(self):
        rc1, calls1 = self.prepare()
        self.assertEqual(rc1, 0)
        runner2, calls2 = fake_runner(self.new_payload)
        rc2 = prep.run_prepare(self.root, DATE, SLOT, runner=runner2)
        self.assertEqual(rc2, 0)
        self.assertEqual(calls1["n"], 1)
        self.assertEqual(calls2["n"], 0)  # 補跑沒有重跑出刊程式

    def test_prepare_failure_writes_nothing(self):
        runner, _ = fake_runner(self.new_payload, rc=1)
        rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner)
        self.assertEqual(rc, 1)
        self.assertFalse((self.root / "pending").exists())

    def test_prepare_rejects_wrong_date_output(self):
        wrong = make_payload("2026-12-26", PENDING_UPDATED)
        rc, _ = self.prepare(payload=wrong)
        self.assertEqual(rc, 1)
        self.assertFalse((self.root / "pending" / "manifest.json").exists())

    # ---------------------------------------------------------- 切換程式

    def test_switch_happy_path_and_pending_cleared(self):
        self.assertEqual(self.prepare()[0], 0)
        rc = sw.run_switch(self.root, DATE, SLOT)
        self.assertEqual(rc, 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], PENDING_UPDATED)
        self.assertFalse((self.root / "pending").exists())

    def test_switch_rerun_without_pending_is_skip(self):
        self.assertEqual(self.prepare()[0], 0)
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        # 備援切換：pending 已清除 → 冪等略過、exit 0
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)

    def test_switch_already_switched_hashes_equal(self):
        self.assertEqual(self.prepare()[0], 0)
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        # 同一成品被重新準備進待發區（例如主切換後又跑了一次準備）
        rc, _ = self.prepare(force=True)
        self.assertEqual(rc, 0)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)

    def test_switch_no_pending_is_skip(self):
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)

    def test_switch_stale_pending_skipped(self):
        stale = make_payload("2026-12-26", "2026-12-26T05:20:00+08:00")
        runner, _ = fake_runner(stale)
        rc = prep.run_prepare(self.root, "2026-12-26", SLOT, runner=runner)
        self.assertEqual(rc, 0)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)

    def test_switch_older_than_formal_skipped(self):
        self.assertEqual(self.prepare()[0], 0)
        # 正式版已被更新的版取代（updatedAt 比待發成品新）
        newer = make_payload(DATE, "2026-12-27T06:30:00+08:00")
        write_json(self.root / "news.json", newer)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], "2026-12-27T06:30:00+08:00")

    def test_switch_formal_changed_since_prepare_skipped(self):
        self.assertEqual(self.prepare()[0], 0)
        # 準備後有人以人工方式動過正式版（updatedAt 介於上一版與待發成品之間）
        manual = make_payload(DATE, "2026-12-27T05:00:00+08:00")
        write_json(self.root / "news.json", manual)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], "2026-12-27T05:00:00+08:00")

    def test_switch_hash_mismatch_rejected(self):
        self.assertEqual(self.prepare()[0], 0)
        target = self.root / "pending" / "news.json"
        target.write_text(target.read_text(encoding="utf-8") + " ", encoding="utf-8")
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 1)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)

    def test_switch_late_is_allowed(self):
        # 成品 05:20 就備妥、預定 07:00 切換；就算排程大幅遲到（同一天
        # 稍晚才跑），版次只認日期＋版次，照切不作廢。
        early = dt.datetime(2026, 12, 27, 5, 20, tzinfo=TZ)
        runner, _ = fake_runner(self.new_payload)
        rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner, now=early)
        self.assertEqual(rc, 0)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "switch")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)

    def test_switch_dry_run_keeps_everything(self):
        self.assertEqual(self.prepare()[0], 0)
        rc = sw.run_switch(self.root, DATE, SLOT, dry_run=True)
        self.assertEqual(rc, 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)
        self.assertTrue((self.root / "pending" / "manifest.json").exists())

    def test_switch_git_commit(self):
        def git(*argv):
            subprocess.run(["git", *argv], cwd=self.root, check=True,
                           capture_output=True, text=True)

        git("init", "-q")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("add", "news.json", "news_archive.json", "stockpile.json")
        git("commit", "-q", "-m", "init")
        self.assertEqual(self.prepare()[0], 0)
        # 比照生產流程：準備 workflow 先把 pending 提交進版控
        git("add", "pending")
        git("commit", "-q", "-m", "prepare")
        rc = sw.run_switch(self.root, DATE, SLOT, commit=True)
        self.assertEqual(rc, 0)
        log = subprocess.run(["git", "log", "--oneline"], cwd=self.root,
                             capture_output=True, text=True).stdout
        self.assertIn("預排發布切換", log)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.root,
                                capture_output=True, text=True).stdout
        # 切換 commit 之外只剩切換紀錄未進版控（設計書 v2：紀錄由
        # workflow 保存步驟獨立提交，不混進切換 commit 本身）。
        self.assertEqual(status.strip(), "?? edition_records/")
        records = list((self.root / "edition_records").glob("*-switch.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text(encoding="utf-8"))
        self.assertEqual(record["kind"], "switch")
        self.assertTrue(record["switched"])
        self.assertFalse(record["dryRun"])

    # ---------------------------------------------------------- 資料目錄覆寫

    def test_update_news_data_dir_override(self):
        env = dict(os.environ)
        env["TRANSBRIEF_DATA_DIR"] = "/tmp/transbrief_override_check"
        code = ("import update_news as u;"
                "print(u.NEWS_JSON_PATH); print(u.ARCHIVE_JSON_PATH);"
                "print(u.STOCKPILE_JSON_PATH)")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("/tmp/transbrief_override_check/news.json", out)
        self.assertIn("/tmp/transbrief_override_check/news_archive.json", out)
        self.assertIn("/tmp/transbrief_override_check/stockpile.json", out)


class Review2ManifestTests(StagedPublishTests):
    """第二輪技術審查必改 1、5、6、7 的回歸測試。"""

    def test_manifest_schema_fields(self):
        rc, _ = self.prepare(prepare_run="https://example.invalid/runs/42")
        self.assertEqual(rc, 0)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(manifest["schemaVersion"], 1)
        self.assertEqual(manifest["editionSlot"], SLOT)
        self.assertEqual(manifest["scheduledSwitchAt"], f"{DATE}T07:00:00+08:00")
        self.assertEqual(manifest["baseUpdatedAt"], FORMAL_UPDATED)
        self.assertEqual(manifest["prepareRun"], "https://example.invalid/runs/42")
        # 基底雜湊＝準備當下根目錄各資料檔的雜湊
        for name in prep.DATA_FILES:
            self.assertEqual(manifest["baseHashes"][name],
                             prep.sha256_file(self.root / name), name)
        # files 逐檔標 required／optional，news.json 附則數
        self.assertTrue(manifest["files"]["news.json"]["required"])
        self.assertTrue(manifest["files"]["news_archive.json"]["required"])
        self.assertFalse(manifest["files"]["stockpile.json"]["required"])
        self.assertEqual(manifest["files"]["news.json"]["storyCount"], 8)

    def test_prepare_stockpile_first_appearance(self):
        # 根目錄尚無 stockpile.json（repo 現況），管線首次產出
        (self.root / "stockpile.json").unlink()
        rc, _ = self.prepare()
        self.assertEqual(rc, 0)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertIsNone(manifest["baseHashes"]["stockpile.json"])
        self.assertIsNotNone(manifest["files"]["stockpile.json"]["sha256"])
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        self.assertTrue((self.root / "stockpile.json").exists())

    def test_prepare_stockpile_optional_absent(self):
        # 案例 4d：可選檔未產出 → manifest 標 null、切換視為正常
        (self.root / "stockpile.json").unlink()
        runner, _ = fake_runner(self.new_payload, with_stockpile=False)
        rc = prep.run_prepare(self.root, DATE, SLOT, runner=runner)
        self.assertEqual(rc, 0)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertIsNone(manifest["files"]["stockpile.json"]["sha256"])
        self.assertFalse((self.root / "pending" / "stockpile.json").exists())
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        self.assertFalse((self.root / "stockpile.json").exists())

    def test_switch_manifest_hash_but_file_missing_rejected(self):
        # 案例 4e：manifest 列了雜湊、檔案不見 → 損壞拒切
        self.assertEqual(self.prepare()[0], 0)
        (self.root / "pending" / "stockpile.json").unlink()
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 1)

    def test_switch_story_count_mismatch_rejected(self):
        # 案例 4c：manifest 則數與本體不符 → 拒切
        self.assertEqual(self.prepare()[0], 0)
        mpath = self.root / "pending" / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        manifest["files"]["news.json"]["storyCount"] = 999
        write_json(mpath, manifest)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")

    def test_switch_recorded_hash_tampered_rejected(self):
        # 案例 4f：manifest 記載的雜湊與本體脫鉤 → 拒切
        self.assertEqual(self.prepare()[0], 0)
        mpath = self.root / "pending" / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        manifest["files"]["news.json"]["sha256"] = "0" * 64
        write_json(mpath, manifest)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")

    def test_switch_validate_catches_tampered_content(self):
        # 案例 3d：pending 內容被改成不合法（雜湊連同 manifest 一起改）
        # → 切換端重跑 validate 仍須拒切，不信任準備時的標記
        self.assertEqual(self.prepare()[0], 0)
        npath = self.root / "pending" / "news.json"
        payload = json.loads(npath.read_text(encoding="utf-8"))
        del payload["hook"]  # validate_news 的必要欄位
        write_json(npath, payload)
        mpath = self.root / "pending" / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        manifest["files"]["news.json"]["sha256"] = prep.sha256_file(npath)
        write_json(mpath, manifest)
        action, msg = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")
        self.assertIn("複驗", msg)

    def test_switch_base_hash_mismatch_archive_skipped(self):
        # 案例 2c（必改 1 回歸）：news.json 未動、只有 archive 被改過
        # → 基底雜湊不符、中止；舊設計只比 updatedAt 會誤放行
        self.assertEqual(self.prepare()[0], 0)
        archive = json.loads((self.root / "news_archive.json")
                             .read_text(encoding="utf-8"))
        archive.append(make_payload(DATE, "2026-12-27T05:30:00+08:00"))
        write_json(self.root / "news_archive.json", archive)
        action, msg = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertIn("news_archive.json", msg)
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)

    def test_switch_base_hash_mismatch_stockpile_skipped(self):
        # 案例 2g 的 evaluate 層：stockpile 基底被動過 → 中止
        self.assertEqual(self.prepare()[0], 0)
        write_json(self.root / "stockpile.json", [{"id": "manual-edit"}])
        action, msg = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertIn("stockpile.json", msg)

    def _craft_legacy_pending(self, formal_updated):
        """手工組一個無 baseHashes 的舊版 manifest pending（第二層防呆測試用）。"""
        pending = self.root / "pending"
        pending.mkdir(exist_ok=True)
        write_json(pending / "news.json", self.new_payload)
        write_json(pending / "news_archive.json", [self.new_payload])
        write_json(pending / "stockpile.json", [])
        files = {name: {"sha256": prep.sha256_file(pending / name),
                        "bytes": (pending / name).stat().st_size,
                        "required": name != "stockpile.json"}
                 for name in prep.DATA_FILES}
        write_json(pending / "manifest.json", {
            "editionDate": DATE, "slot": SLOT,
            "newsUpdatedAt": PENDING_UPDATED,
            "previousFormalUpdatedAt": formal_updated,
            "files": files,
        })

    def test_switch_updatedat_parsed_not_string_compared(self):
        # 案例 2d：根目錄 updatedAt 用 Z 寫法、其實較新；字串比會誤判
        formal = make_payload(DATE, "2026-12-26T22:30:00Z")  # = 台北 06:30
        write_json(self.root / "news.json", formal)
        self._craft_legacy_pending("2026-12-26T22:30:00Z")
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)

    def test_switch_updatedat_naive_treated_as_taipei(self):
        # 案例 2e：無時區標記視為台北時間解析，不 crash、結果正確
        formal = make_payload(DATE, "2026-12-27T06:30:00")
        write_json(self.root / "news.json", formal)
        self._craft_legacy_pending("2026-12-27T06:30:00")
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")

    def test_switch_missing_slot_rejected(self):
        # 案例 1e：manifest 缺版次欄位 → 不完整、拒切
        self.assertEqual(self.prepare()[0], 0)
        mpath = self.root / "pending" / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        del manifest["editionSlot"]
        del manifest["slot"]
        write_json(mpath, manifest)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "reject")

    def test_switch_wrong_slot_pending_untouched(self):
        # 案例 1c：錯版次略過，且不許刪他版成品
        runner, _ = fake_runner(self.new_payload)
        rc = prep.run_prepare(self.root, DATE, "12:00", runner=runner)
        self.assertEqual(rc, 0)
        action, _ = sw.evaluate(self.root, DATE, SLOT)
        self.assertEqual(action, "skip")
        self.assertTrue((self.root / "pending" / "manifest.json").exists())

    def test_prepare_blocked_by_other_slot_pending(self):
        # 必改 6：同日他版次未切換的 pending 堵槽 → 準備中止不覆蓋
        runner, _ = fake_runner(self.new_payload)
        self.assertEqual(prep.run_prepare(self.root, DATE, "12:00",
                                          runner=runner), 0)
        rc, _ = self.prepare()
        self.assertEqual(rc, 1)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(manifest["editionSlot"], "12:00")

    def test_prepare_overwrites_expired_pending(self):
        # 必改 6：昨日過期殘留由準備清除後重產
        stale = make_payload("2026-12-26", "2026-12-26T05:20:00+08:00")
        runner, _ = fake_runner(stale)
        self.assertEqual(prep.run_prepare(self.root, "2026-12-26", SLOT,
                                          runner=runner), 0)
        rc, _ = self.prepare()
        self.assertEqual(rc, 0)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(manifest["editionDate"], DATE)

    def test_prepare_overwrites_switched_undeleted_pending(self):
        # 必改 6：他版次已切換完成未清（根目錄與成品全等）→ 准許覆蓋
        runner, _ = fake_runner(self.new_payload)
        self.assertEqual(prep.run_prepare(self.root, DATE, "12:00",
                                          runner=runner), 0)
        for name in prep.DATA_FILES:
            (self.root / name).write_bytes(
                (self.root / "pending" / name).read_bytes())
        rc, _ = self.prepare()
        self.assertEqual(rc, 0)
        manifest = json.loads((self.root / "pending" / "manifest.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(manifest["editionSlot"], SLOT)

    def test_switch_revert_restores_previous(self):
        # 案例 5e：切換 commit 可 revert 回上一版，退路可用
        def git(*argv):
            subprocess.run(["git", *argv], cwd=self.root, check=True,
                           capture_output=True, text=True)

        git("init", "-q")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("add", "news.json", "news_archive.json", "stockpile.json")
        git("commit", "-q", "-m", "init")
        self.assertEqual(self.prepare()[0], 0)
        git("add", "pending")
        git("commit", "-q", "-m", "prepare")
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT, commit=True), 0)
        git("revert", "--no-edit", "HEAD")
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)
        self.assertTrue((self.root / "pending" / "manifest.json").exists())


class PushRaceTests(unittest.TestCase):
    """必改 2：切換 push 競態的兩分支（其他檔→rebase 照推；資料檔→已被取代）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.remote = base / "remote.git"
        self.work = base / "work"
        self.other = base / "other"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main",
                        str(self.remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.work)],
                       check=True)
        self._config(self.work)
        formal = make_payload(DATE, FORMAL_UPDATED)
        write_json(self.work / "news.json", formal)
        write_json(self.work / "news_archive.json", [formal])
        write_json(self.work / "stockpile.json", [])
        (self.work / "other.txt").write_text("v1\n", encoding="utf-8")
        self._git(self.work, "add", "-A")
        self._git(self.work, "commit", "-q", "-m", "init")
        self._git(self.work, "push", "-q", "origin", "main")
        # 準備成品並比照 prepare workflow 把 pending 提交、推送
        runner, _ = fake_runner(make_payload(DATE, PENDING_UPDATED))
        rc = prep.run_prepare(self.work, DATE, SLOT, runner=runner)
        assert rc == 0
        self._git(self.work, "add", "pending")
        self._git(self.work, "commit", "-q", "-m", "prepare")
        self._git(self.work, "push", "-q", "origin", "main")
        # 另一支 clone 模擬切換期間插進來的 commit
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.other)],
                       check=True)
        self._config(self.other)

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _config(repo):
        subprocess.run(["git", "config", "user.email", "test@example.com"],
                       cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"],
                       cwd=repo, check=True)

    @staticmethod
    def _git(repo, *argv):
        subprocess.run(["git", *argv], cwd=repo, check=True,
                       capture_output=True, text=True)

    def _remote_show(self, name):
        proc = subprocess.run(["git", "--git-dir", str(self.remote), "show",
                               f"main:{name}"], capture_output=True, text=True)
        return proc.stdout

    def test_push_race_other_file_rebases_and_pushes(self):
        # 案例 2f：遠端只動其他檔 → rebase 後照常推送切換
        (self.other / "other.txt").write_text("v2\n", encoding="utf-8")
        self._git(self.other, "add", "other.txt")
        self._git(self.other, "commit", "-q", "-m", "other change")
        self._git(self.other, "push", "-q", "origin", "main")
        rc = sw.run_switch(self.work, DATE, SLOT, commit=True, push=True,
                           branch="main")
        self.assertEqual(rc, 0)
        remote_news = json.loads(self._remote_show("news.json"))
        self.assertEqual(remote_news["updatedAt"], PENDING_UPDATED)
        self.assertEqual(self._remote_show("other.txt"), "v2\n")

    def test_push_race_data_file_superseded(self):
        # 案例 2g：遠端動到資料檔（人工補版）→ 已被取代、正常結束不推送
        manual = make_payload(DATE, "2026-12-27T06:30:00+08:00")
        write_json(self.other / "news.json", manual)
        self._git(self.other, "add", "news.json")
        self._git(self.other, "commit", "-q", "-m", "manual edition")
        self._git(self.other, "push", "-q", "origin", "main")
        rc = sw.run_switch(self.work, DATE, SLOT, commit=True, push=True,
                           branch="main")
        self.assertEqual(rc, 0)
        remote_news = json.loads(self._remote_show("news.json"))
        self.assertEqual(remote_news["updatedAt"], "2026-12-27T06:30:00+08:00")
        log = subprocess.run(["git", "--git-dir", str(self.remote), "log",
                              "--oneline", "main"], capture_output=True,
                             text=True).stdout
        self.assertNotIn("預排發布切換", log)


class BackupRestoreTests(StagedPublishTests):
    """全資料備份＋還原安全網（站主 2026-12-27 追加指示）。"""

    def test_backup_snapshot_equals_pre_switch_formal(self):
        self.assertEqual(self.prepare()[0], 0)
        rc = sw.run_backup(self.root, DATE, SLOT)
        self.assertEqual(rc, 0)
        snap = self.root / "backups" / "2026-12-27-0700"
        for name in prep.DATA_FILES:
            self.assertTrue((snap / name).exists(), name)
            self.assertEqual((snap / name).read_bytes(),
                             (self.root / name).read_bytes(), name)
        # 切換後：根目錄是新版、快照仍是切換前的正式版
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        snap_news = json.loads((snap / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(snap_news["updatedAt"], FORMAL_UPDATED)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], PENDING_UPDATED)

    def test_backup_skipped_when_nothing_to_switch(self):
        # 沒有 pending 就不會切換 → 不建立備份、不產生雜訊 commit
        rc = sw.run_backup(self.root, DATE, SLOT)
        self.assertEqual(rc, 0)
        self.assertFalse((self.root / "backups").exists())

    def test_backup_same_slot_not_overwritten(self):
        status1, dest = sw.make_backup(self.root, DATE, SLOT)
        self.assertEqual(status1, "created")
        # 根目錄之後被改動，同版次再備份也不覆蓋第一份（切換前狀態）
        write_json(self.root / "news.json",
                   make_payload(DATE, "2026-12-27T06:00:00+08:00"))
        status2, _ = sw.make_backup(self.root, DATE, SLOT)
        self.assertEqual(status2, "exists")
        snap_news = json.loads((dest / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(snap_news["updatedAt"], FORMAL_UPDATED)

    def test_backup_retention_pruning(self):
        backups = self.root / "backups"
        for day in range(10, 25):  # 15 份舊快照：2026-12-10 ~ 2026-12-24
            d = backups / f"2026-12-{day}-0700"
            d.mkdir(parents=True)
            write_json(d / "news.json", self.formal)
        self.assertEqual(self.prepare()[0], 0)
        rc = sw.run_backup(self.root, DATE, SLOT)
        self.assertEqual(rc, 0)
        remaining = sorted(p.name for p in backups.iterdir() if p.is_dir())
        self.assertEqual(len(remaining), 14)  # 15 舊 + 1 新 → 修剪到 14
        self.assertIn("2026-12-27-0700", remaining)
        self.assertNotIn("2026-12-10-0700", remaining)
        self.assertNotIn("2026-12-11-0700", remaining)
        self.assertIn("2026-12-12-0700", remaining)

    def test_restore_returns_to_snapshot_and_snapshots_current(self):
        self.assertEqual(self.prepare()[0], 0)
        self.assertEqual(sw.run_backup(self.root, DATE, SLOT), 0)
        self.assertEqual(sw.run_switch(self.root, DATE, SLOT), 0)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], PENDING_UPDATED)
        # 還原回快照（切換前狀態）
        moment = dt.datetime(2026, 12, 27, 9, 0, 0, tzinfo=TZ)
        rc = sw.run_restore(self.root, "backups/2026-12-27-0700", now=moment)
        self.assertEqual(rc, 0)
        restored = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(restored["updatedAt"], FORMAL_UPDATED)
        # 還原前現況（新版）已被拍成 pre-restore 快照，退路還在
        pre = self.root / "backups" / "2026-12-27-pre-restore-090000"
        self.assertTrue((pre / "news.json").exists())
        pre_news = json.loads((pre / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(pre_news["updatedAt"], PENDING_UPDATED)

    def test_restore_invalid_snapshot_refused(self):
        snap = self.root / "backups" / "2026-12-27-0700"
        snap.mkdir(parents=True)
        bad = make_payload(DATE, FORMAL_UPDATED)
        del bad["hook"]  # validate 必要欄位
        write_json(snap / "news.json", bad)
        rc = sw.run_restore(self.root, "backups/2026-12-27-0700")
        self.assertEqual(rc, 1)
        formal_now = json.loads((self.root / "news.json").read_text(encoding="utf-8"))
        self.assertEqual(formal_now["updatedAt"], FORMAL_UPDATED)
        # 驗不過就直接拒絕：不拍 pre-restore 快照、不動根目錄
        self.assertEqual([p.name for p in (self.root / "backups").iterdir()],
                         ["2026-12-27-0700"])

    def test_restore_outside_backups_refused(self):
        rc = sw.run_restore(self.root, "pending")
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
