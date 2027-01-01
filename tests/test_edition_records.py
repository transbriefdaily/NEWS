"""出刊紀錄與持久化包（2026-12-31 設計書 v2）離線測試。

覆蓋：holding 48 小時 savedAt 實算邊界（47:59 留／48:00 留／
48:01 淘汰＋EXPIRED 事件）、reasonCode 記錄與 reasonClass 對映、
紀錄檔名格式、故意失敗開關雙重條件（main 拒絕啟用）、main 收尾
寫獨立紀錄檔、反向測試（紀錄寫入失敗→出刊照常）、故意失敗注入
後紀錄答得出倒在哪一關、撈回開關關閉時選稿零改變（不讀撈回）、
切換紀錄寫入。全部離線：抓取／寫稿／補稿皆 mock，不連網。
"""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import safeguards  # noqa: E402
import stockpile  # noqa: E402
import switch_edition as sw  # noqa: E402
import update_news as un  # noqa: E402

TODAY = dt.datetime.now(un.TZ_TPE).strftime("%Y-%m-%d")
NOW = dt.datetime.now(un.TZ_TPE)

TW_SOURCES = [
    ("tw_ey", "https://www.ey.gov.tw/Page/"),
    ("moea", "https://www.moea.gov.tw/Mns/news/"),
    ("mohw", "https://www.mohw.gov.tw/cp-"),
    ("moe", "https://www.moe.gov.tw/News/"),
    ("moa", "https://www.moa.gov.tw/news/"),
    ("mol", "https://www.mol.gov.tw/news/"),
    ("nstc", "https://www.nstc.gov.tw/news/"),
]
INTL_SOURCE_INFO = {
    "govuk": ("https://www.gov.uk/government/news/", "GB", "Europe"),
    "eu_commission": ("https://ec.europa.eu/commission/presscorner/", "EU", "Europe"),
    "nasa": ("https://www.nasa.gov/news/", "US", "North America"),
    "state_dept": ("https://www.state.gov/press/", "US", "North America"),
    "beehive": ("https://www.beehive.govt.nz/releases/", "NZ", "Oceania"),
    "noaa": ("https://www.noaa.gov/news/", "US", "North America"),
    "dol": ("https://www.dol.gov/news/", "US", "North America"),
    "global_voices": ("https://globalvoices.org/2026/12/29/", "GLOBAL", "Global"),
}
TOPICS = list(un.TOPIC_LABELS)
CONCRETE_IMPACT = {
    "zh": "透過供應鏈傳導到台灣市場",
    "en": "Transmitted to Taiwan through supply chains and markets",
}
NONE_IMPACT = {
    "zh": "與台灣無直接傳導路徑",
    "en": "No direct path to Taiwan",
}


def cand(index, sid, category, continent=None):
    if sid in INTL_SOURCE_INFO:
        base, region, hint = INTL_SOURCE_INFO[sid]
    else:
        base = dict(TW_SOURCES)[sid]
        region, hint = "TW", "Asia"
    return {
        "sourceIndex": index,
        "sourceId": sid,
        "sourceName": f"Name {sid}",
        "category": category,
        "region": region,
        "continentHint": continent or hint,
        "title": f"Candidate {index}",
        "url": f"{base}{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-29T06:00:00+08:00",
    }


def model_item(article, *, score, kind, importance=3):
    zone = un._derived_zone(article)
    if kind == "local":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    elif kind == "none":
        impact = {"kind": "none", "relevant": False, **NONE_IMPACT}
    else:
        impact = {"kind": kind, "relevant": True, **CONCRETE_IMPACT}
    return {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": importance,
        "taiwanScore": score,
        "impact": impact,
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": article["category"],
        "title": f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }


def clean_edition():
    """一組乾淨的 7+7 候選＋寫稿結果（比照 test_early_check 的
    clean batch）：照常出刊、return 0。"""
    tw = [cand(i, sid, TOPICS[i % len(TOPICS)])
          for i, (sid, _b) in enumerate(TW_SOURCES)]
    intl_selected = [
        cand(100, "govuk", "security"),
        cand(101, "eu_commission", "energy"),
        cand(102, "beehive", "finance"),
        cand(103, "global_voices", "tech"),
        cand(104, "nasa", "health"),
        cand(105, "state_dept", "climate"),
        cand(106, "dol", "culture"),
    ]
    spare_articles = [cand(107, "noaa", "security")]
    articles = tw + intl_selected + spare_articles
    stories = [model_item(a, score=0, kind="local") for a in tw]
    specs = [(2, "indirect"), (2, "indirect"), (3, "direct"),
             (0, "none"), (2, "indirect"), (2, "indirect"),
             (3, "direct")]
    for article, (score, kind) in zip(intl_selected, specs):
        stories.append(model_item(article, score=score, kind=kind))
    spares = [model_item(spare_articles[0], score=2, kind="indirect")]
    generated = {
        "stories": stories,
        "spares": spares,
        "hook": "本版重點",
        "taiwanImpact": {k: "【間接影響】測試文字，透過供應鏈傳導到台灣，後續持續觀察發展。"
                         for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test text transmitted to Taiwan through supply chains."
                           for k in ("security", "energy", "finance", "tech", "conclusion")},
    }
    return articles, generated


def holding_story(index, sid="govuk"):
    return {
        "id": f"story-{index}",
        "sourceId": sid,
        "url": f"https://www.gov.uk/government/news/h{index}",
        "title": {"zh": f"暫存標題{index}", "en": f"Held {index}"},
        "zone": "international",
    }


# ---------------------------------------------------------- 48 小時邊界
class HoldingRetention48hTests(unittest.TestCase):
    BASE_NOW = dt.datetime(2026, 12, 31, 12, 0, tzinfo=un.TZ_TPE)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.holding_path = root / "holding" / "holding.json"
        self.news_path = root / "news.json"
        self.archive_path = root / "news_archive.json"
        self.news_path.write_text(json.dumps({"newsList": []}),
                                  encoding="utf-8")
        self.archive_path.write_text(json.dumps([]), encoding="utf-8")
        for patcher in (
            mock.patch.object(un, "HOLDING_JSON_PATH", self.holding_path),
            mock.patch.object(un, "NEWS_JSON_PATH", self.news_path),
            mock.patch.object(un, "ARCHIVE_JSON_PATH", self.archive_path),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        un.HOLDING_LIFECYCLE_EVENTS.clear()
        self.addCleanup(un.HOLDING_LIFECYCLE_EVENTS.clear)

    def _entry(self, index, age):
        saved = self.BASE_NOW - age
        return {
            "savedAt": saved.isoformat(timespec="seconds"),
            "editionDate": saved.strftime("%Y-%m-%d"),
            "slot": "07:00",
            "reason": "邊界測試",
            "reasonClass": "composition_overflow",
            "story": holding_story(index),
        }

    def _seed_boundary_entries(self):
        entries = [
            self._entry(1, dt.timedelta(hours=47, minutes=59)),
            self._entry(2, dt.timedelta(hours=48)),
            self._entry(3, dt.timedelta(hours=48, minutes=1)),
        ]
        self.holding_path.parent.mkdir(parents=True, exist_ok=True)
        self.holding_path.write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        return entries

    def test_save_prunes_only_beyond_48h_and_notes_expired(self):
        self._seed_boundary_entries()
        fresh = holding_story(9, sid="nasa")
        added = un.save_to_holding(
            [fresh], reason="新擋下", today_str="2026-12-31",
            slot="12:00", now=self.BASE_NOW)
        self.assertEqual(added, 1)
        kept = json.loads(self.holding_path.read_text(encoding="utf-8"))
        kept_ids = [e["story"]["id"] for e in kept]
        self.assertIn("story-1", kept_ids)   # 47:59 留
        self.assertIn("story-2", kept_ids)   # 恰 48:00 留（界線內）
        self.assertNotIn("story-3", kept_ids)  # 48:01 淘汰
        self.assertIn("story-9", kept_ids)
        expired = [e for e in un.HOLDING_LIFECYCLE_EVENTS
                   if e["event"] == "EXPIRED"]
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["storyId"], "story-3")

    def test_candidates_exclude_beyond_48h(self):
        self._seed_boundary_entries()
        candidates = un.load_holding_candidates(
            "2026-12-31", now=self.BASE_NOW)
        ids = [s["id"] for s in candidates]
        self.assertEqual(sorted(ids), ["story-1", "story-2"])

    def test_reason_code_recorded_and_class_mapped(self):
        story = holding_story(1)
        un.save_to_holding(
            [story], reason="證據空洞", today_str="2026-12-31",
            slot="12:00", now=self.BASE_NOW, reason_code="EVIDENCE")
        entry = un.load_holding()[0]
        self.assertEqual(entry["reasonCode"], "EVIDENCE")
        self.assertEqual(entry["reasonClass"], "evidence_hollow")

        story2 = holding_story(2, sid="nasa")
        un.save_to_holding(
            [story2], reason="類別超額", today_str="2026-12-31",
            slot="12:00", now=self.BASE_NOW, reason_code="CAT_OVER")
        entry2 = [e for e in un.load_holding()
                  if e["story"]["id"] == "story-2"][0]
        self.assertEqual(entry2["reasonCode"], "CAT_OVER")
        self.assertEqual(entry2["reasonClass"], "composition_overflow")

    def test_no_code_keeps_legacy_shape(self):
        un.save_to_holding(
            [holding_story(1)], reason="舊式存入", today_str="2026-12-31",
            slot="12:00", now=self.BASE_NOW)
        entry = un.load_holding()[0]
        self.assertNotIn("reasonCode", entry)
        self.assertIn("reasonClass", entry)


# ---------------------------------------------------------- 檔名與開關
class FilenameAndSwitchTests(unittest.TestCase):
    def test_edition_record_filename_with_ci_env(self):
        ctx = {"todayStr": "2026-12-31", "slot": "12:00"}
        with mock.patch.dict(os.environ, {
                "GITHUB_RUN_ID": "12345678901",
                "GITHUB_RUN_ATTEMPT": "2"}):
            name = un._edition_record_filename(ctx)
        self.assertEqual(name, "2026-12-31-1200-r12345678901-a2.json")

    def test_edition_record_filename_local_fallback(self):
        ctx = {"todayStr": "2026-12-31", "slot": "07:00"}
        env = {k: v for k, v in os.environ.items()
               if k not in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")}
        with mock.patch.dict(os.environ, env, clear=True):
            name = un._edition_record_filename(ctx)
        self.assertEqual(name, "2026-12-31-0700-rlocal-a1.json")

    def test_switch_record_filename(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")}
        with mock.patch.dict(os.environ, env, clear=True):
            name = sw.switch_record_filename("2026-12-31", "07:00")
        self.assertEqual(name, "2026-12-31-0700-rlocal-a1-switch.json")

    def test_fail_test_switch_double_condition(self):
        with mock.patch.dict(os.environ, {
                "TRANSBRIEF_RECORDS_FAIL_TEST": "1",
                "GITHUB_REF": "refs/heads/main"}):
            self.assertFalse(un.records_fail_test_active())
        with mock.patch.dict(os.environ, {
                "TRANSBRIEF_RECORDS_FAIL_TEST": "1",
                "GITHUB_REF": "refs/heads/feat/records"}):
            self.assertTrue(un.records_fail_test_active())
        with mock.patch.dict(os.environ, {
                "GITHUB_REF": "refs/heads/feat/records"}):
            os.environ.pop("TRANSBRIEF_RECORDS_FAIL_TEST", None)
            self.assertFalse(un.records_fail_test_active())

    def test_retrieve_switch_default_off(self):
        env = {k: v for k, v in os.environ.items()
               if k != "TRANSBRIEF_HOLDING_RETRIEVE"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertFalse(un.holding_retrieve_enabled())
        with mock.patch.dict(os.environ,
                             {"TRANSBRIEF_HOLDING_RETRIEVE": "1"}):
            self.assertTrue(un.holding_retrieve_enabled())

    def test_pick_reason_code_priority(self):
        self.assertEqual(
            un.pick_reason_code(["CAT_OVER", "ZH_FIELD", "OTHER"]),
            "ZH_FIELD")
        self.assertEqual(
            un.pick_reason_code(["OTHER", "DUPLICATE"]), "DUPLICATE")
        self.assertIsNone(un.pick_reason_code([]))


# ---------------------------------------------------------- main 紀錄接線
class MainRecordBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.records_dir = root / "edition_records"
        self.news_path = root / "news.json"
        self.archive_path = root / "news_archive.json"
        self.stockpile_path = root / "stockpile.json"
        self.holding_path = root / "holding" / "holding.json"
        self.archive_path.write_text(json.dumps([]), encoding="utf-8")
        self.stockpile_path.write_text(json.dumps([]), encoding="utf-8")
        patches = [
            mock.patch.object(un, "EDITION_RECORDS_DIR", self.records_dir),
            mock.patch.object(un, "NEWS_JSON_PATH", self.news_path),
            mock.patch.object(un, "ARCHIVE_JSON_PATH", self.archive_path),
            mock.patch.object(un, "STOCKPILE_JSON_PATH",
                              self.stockpile_path),
            mock.patch.object(un, "HOLDING_JSON_PATH", self.holding_path),
            mock.patch.object(un, "_DATA_DIR_OVERRIDE",
                              "/tmp/edition-records-test"),
            mock.patch.object(safeguards, "kill_switch_on",
                              return_value=False),
            mock.patch.object(un, "_pool_noon_supply", return_value=None),
            mock.patch.object(un, "template_fill_items", return_value=[]),
            mock.patch.object(un, "_load_stockpile", return_value=[]),
            mock.patch.object(un, "_load_history_stories", return_value=[]),
            mock.patch.object(un, "_stockpile_injection",
                              return_value=([], [])),
            mock.patch.object(
                stockpile, "mark_used",
                side_effect=lambda entries, *a, **k: entries),
            mock.patch.object(
                stockpile, "deposit",
                side_effect=lambda entries, dep, *a, **k: (entries, 0)),
            mock.patch.object(
                stockpile, "purge_expired",
                side_effect=lambda entries, *a, **k: entries),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, *, extra_patches=(), env=None, payload=None):
        # 預設把 GITHUB_RUN_ID／GITHUB_RUN_ATTEMPT 從環境清除
        # （外評 Claude P0-1）：測試在 GitHub Actions 上跑時，CI
        # 環境變數會漏進來污染檔名斷言（本機綠、CI 紅，2026-12-30
        # 同類事故）；要驗 CI 命名時由 env 明示傳入假值。
        articles, generated = payload if payload is not None \
            else clean_edition()
        base_env = {k: v for k, v in os.environ.items()
                    if k not in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")}
        if env:
            base_env.update(env)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(
            un, "collect_diverse_articles", return_value=articles))
        stack.enter_context(mock.patch.object(
            un, "call_model", return_value=copy.deepcopy(generated)))
        for patcher in extra_patches:
            stack.enter_context(patcher)
        stack.enter_context(
            mock.patch.dict(os.environ, base_env, clear=True))
        out = io.StringIO()
        with stack, contextlib.redirect_stdout(out):
            rc = un.main()
        return rc, out.getvalue()

    def record_files(self):
        if not self.records_dir.exists():
            return []
        return sorted(self.records_dir.glob("*.json"))


class MainRecordTests(MainRecordBase):

    def test_success_writes_edition_record(self):
        rc, _out = self.run_main()
        self.assertEqual(rc, 0)
        files = self.record_files()
        self.assertEqual(len(files), 1)
        self.assertRegex(
            files[0].name,
            r"^\d{4}-\d{2}-\d{2}-\d{4}-rlocal-a1\.json$")
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertTrue(record["published"])
        self.assertEqual(record["outcome"], "published")
        self.assertIsNone(record["editionFailureCode"])
        self.assertEqual(record["publishResult"], "pending")
        self.assertFalse(record["holdingRetrieveEnabled"])
        self.assertEqual(record["selectedTotal"], 14)
        timings = record["stageTimings"]
        # schema 固定六鍵：成功路徑六段全有實測值（可為 0.0）。
        self.assertEqual(set(timings), set(un.STAGE_TIMING_KEYS))
        for key in un.STAGE_TIMING_KEYS:
            self.assertIsNotNone(timings[key])

    def test_record_write_failure_does_not_block_edition(self):
        # 反向測試：紀錄目錄指向一個普通檔案底下，mkdir 必失敗；
        # 出刊流程必須照常完成、成品照常落盤。
        blocker = Path(self.tmp.name) / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        broken_dir = blocker / "edition_records"
        rc, out = self.run_main(extra_patches=(
            mock.patch.object(un, "EDITION_RECORDS_DIR", broken_dir),))
        self.assertEqual(rc, 0)
        self.assertIn("出刊紀錄寫入失敗", out)
        payload = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["newsList"]), 14)

    def test_fail_test_aborts_after_writing_and_records(self):
        articles, generated = clean_edition()
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(
            un, "collect_diverse_articles", return_value=articles))
        stack.enter_context(mock.patch.object(
            un, "call_model", return_value=copy.deepcopy(generated)))
        stack.enter_context(mock.patch.dict(os.environ, {
            "TRANSBRIEF_RECORDS_FAIL_TEST": "1",
            "GITHUB_REF": "refs/heads/feat/records-test"}))
        out = io.StringIO()
        with stack, contextlib.redirect_stdout(out):
            with self.assertRaises(RuntimeError):
                un.main()
        files = self.record_files()
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(record["editionFailureCode"], "EXCEPTION_ABORT")
        self.assertEqual(record["outcome"], "exception")
        self.assertFalse(record["published"])
        # 異常早退路徑 stageTimings 仍固定六鍵：已跑的 writing 有
        # 值、未跑到的 validation／build／publish 一律 None。
        timings = record["stageTimings"]
        self.assertEqual(set(timings), set(un.STAGE_TIMING_KEYS))
        self.assertIsNotNone(timings["writing"])
        self.assertIsNone(timings["validation"])
        self.assertIsNone(timings["build"])
        self.assertIsNone(timings["publish"])

    def test_fail_test_refused_on_main(self):
        rc, _out = self.run_main(env={
            "TRANSBRIEF_RECORDS_FAIL_TEST": "1",
            "GITHUB_REF": "refs/heads/main"})
        self.assertEqual(rc, 0)

    def test_retrieve_off_never_reads_holding_candidates(self):
        candidate = holding_story(77)
        loader = mock.Mock(return_value=[candidate])
        rc, _out = self.run_main(extra_patches=(
            mock.patch.object(un, "load_holding_candidates", loader),))
        self.assertEqual(rc, 0)
        self.assertEqual(loader.call_count, 0)
        payload = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["newsList"]), 14)
        self.assertNotIn("story-77",
                         [s.get("id") for s in payload["newsList"]])

    def test_retrieve_on_reads_holding_candidates(self):
        loader = mock.Mock(return_value=[])
        rc, _out = self.run_main(
            extra_patches=(
                mock.patch.object(un, "load_holding_candidates", loader),),
            env={"TRANSBRIEF_HOLDING_RETRIEVE": "1"})
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(loader.call_count, 1)


# ---------------------------------------------------------- 切換紀錄
class SwitchRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_skip_writes_switch_record(self):
        # 待發區沒有成品 → skip；仍要留一筆切換紀錄。
        rc = sw.run_switch(self.root, "2026-12-31", "07:00")
        self.assertEqual(rc, 0)
        records = list((self.root / "edition_records").glob("*-switch.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text(encoding="utf-8"))
        self.assertEqual(record["kind"], "switch")
        self.assertEqual(record["action"], "skip")
        self.assertFalse(record["hasProduct"])
        self.assertFalse(record["switched"])
        self.assertFalse(record["dryRun"])
        self.assertIsNone(record["backupLocation"])


# -------------------------------------- Phase B 回歸：CI 環境與六鍵 schema
class RunIdRegressionTests(MainRecordBase):
    def test_fake_ci_run_id_names_record_consistently(self):
        # 回歸（Claude P0-1）：env 帶假 run_id 時，成功流程的紀錄
        # 檔名與內容都以該 run_id 命名且一致——本機與 CI 同一斷言。
        rc, _out = self.run_main(env={
            "GITHUB_RUN_ID": "987654321",
            "GITHUB_RUN_ATTEMPT": "3"})
        self.assertEqual(rc, 0)
        files = self.record_files()
        self.assertEqual(len(files), 1)
        self.assertTrue(
            files[0].name.endswith("-r987654321-a3.json"),
            files[0].name)
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(record["runId"], "987654321")
        self.assertEqual(record["runAttempt"], "3")

    def test_kill_switch_record_has_all_six_timing_keys(self):
        # 異常早退（kill switch 在任何階段開始前就結束）：stageTimings
        # 仍固定六鍵、未執行段全為 None。
        rc, _out = self.run_main(extra_patches=(
            mock.patch.object(safeguards, "kill_switch_on",
                              return_value=True),))
        self.assertEqual(rc, 0)
        files = self.record_files()
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(record["outcome"], "kill_switch")
        timings = record["stageTimings"]
        self.assertEqual(set(timings), set(un.STAGE_TIMING_KEYS))
        for key in un.STAGE_TIMING_KEYS:
            self.assertIsNone(timings[key], key)

    def test_stage_timings_snapshot_empty_marks(self):
        ctx = {"stageMarks": {}, "startedMonotonic": 0.0}
        timings = un._stage_timings_snapshot(ctx)
        self.assertEqual(set(timings), set(un.STAGE_TIMING_KEYS))
        self.assertTrue(all(v is None for v in timings.values()))

    def test_filename_sanitizes_hostile_run_id(self):
        ctx = {"todayStr": "2026-12-31", "slot": "12:00"}
        with mock.patch.dict(os.environ, {
                "GITHUB_RUN_ID": "../evil/1",
                "GITHUB_RUN_ATTEMPT": "2"}):
            name = un._edition_record_filename(ctx)
        self.assertEqual(name, "2026-12-31-1200-rlocal-a2.json")


# -------------------------------------- Phase B 配比三碼決策點接線
class CompositionCodeWiringTests(MainRecordBase):
    def _holding_entries(self):
        if not self.holding_path.exists():
            return []
        return json.loads(self.holding_path.read_text(encoding="utf-8"))

    def _only_record(self):
        files = self.record_files()
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_zero_over_wired_at_rescue_swap(self):
        articles, generated = clean_edition()
        # 國際區 3 則 0 分（govuk／eu 原為有分數，改成無台灣影響）：
        # 早驗配比擋下 → 換選把超額 0 分稿換出、備選換入 → 出刊。
        generated["stories"][7] = model_item(
            articles[7], score=0, kind="none")
        generated["stories"][8] = model_item(
            articles[8], score=0, kind="none")
        rc, _out = self.run_main(payload=(articles, generated))
        self.assertEqual(rc, 0)
        held = [e for e in self._holding_entries()
                if e.get("reasonCode") == "ZERO_OVER"]
        self.assertTrue(held, "換出稿應以 ZERO_OVER 存入暫存")
        record = self._only_record()
        codes = [e["reasonCode"] for e in record["eliminations"]]
        self.assertIn("ZERO_OVER", codes)

    def test_cat_over_rescued_by_constrained_reselection(self):
        # 第 3 步行為變更（定案版設計二・二級）：國際區 tech 分類
        # 3 則（eu／nasa 改 tech，與 gv 湊滿）舊行為是救援無解 →
        # 整批存入保留上一版；新行為是受約束重新選稿以備選（noaa
        # security）換出超額稿 → 降量修復出刊，被換出稿以 CAT_OVER
        # 存入暫存、淘汰紀錄帶 CAT_OVER、紀錄標 degradedRepair。
        articles, generated = clean_edition()
        articles[8] = cand(101, "eu_commission", "tech")
        articles[11] = cand(104, "nasa", "tech")
        generated["stories"][8] = model_item(
            articles[8], score=2, kind="indirect")
        generated["stories"][11] = model_item(
            articles[11], score=2, kind="indirect")
        rc, _out = self.run_main(payload=(articles, generated))
        self.assertEqual(rc, 0)
        entries = self._holding_entries()
        self.assertTrue(entries)
        self.assertTrue(
            all(e.get("reasonCode") == "CAT_OVER" for e in entries),
            [e.get("reasonCode") for e in entries])
        record = self._only_record()
        self.assertIsNone(record["editionFailureCode"])
        self.assertTrue(record["degradedRepair"])
        self.assertTrue(record["constrainedReselection"]["removed"])
        self.assertEqual(record["constrainedReselection"]["added"],
                         ["noaa"])
        codes = [e["reasonCode"] for e in record["eliminations"]]
        self.assertIn("CAT_OVER", codes)
        self.assertEqual(record["unsolvableReasons"], [])
        # T5：救回後最終版面國際區該類別（科技與供應鏈）計數 ≤2
        payload = json.loads(self.news_path.read_text(encoding="utf-8"))
        tech_label = un.TOPIC_LABELS["tech"][0]
        intl_tech = [s for s in payload["newsList"]
                     if s.get("region") == "international"
                     and s.get("category") == tech_label]
        self.assertLessEqual(len(intl_tech), 2)

    def test_src_over_rescued_by_constrained_reselection(self):
        # 第 3 步行為變更（同上）：台灣區 moea 同一來源 3 則（類別
        # 互異）舊行為是整批存入保留上一版；新行為是受約束重新選
        # 稿——無同區備選可換 → 模擬確認剔除後仍可行（台灣 7→6
        # 則）才純剔除一則出刊，被剔除稿以 SRC_OVER 存入暫存。
        articles, generated = clean_edition()
        for pos, idx in ((0, 0), (1, 1), (2, 2)):
            articles[pos] = cand(idx, "moea", TOPICS[idx])
            generated["stories"][pos] = model_item(
                articles[pos], score=0, kind="local")
        rc, _out = self.run_main(payload=(articles, generated))
        self.assertEqual(rc, 0)
        entries = self._holding_entries()
        self.assertTrue(entries)
        self.assertTrue(
            all(e.get("reasonCode") == "SRC_OVER" for e in entries),
            [e.get("reasonCode") for e in entries])
        record = self._only_record()
        self.assertTrue(record["degradedRepair"])
        self.assertEqual(record["constrainedReselection"]["removed"],
                         ["moea"])
        self.assertEqual(record["constrainedReselection"]["added"], [])
        # T5：救回後最終版面台灣區 moea 來源計數 ≤2
        payload = json.loads(self.news_path.read_text(encoding="utf-8"))
        tw_moea = [s for s in payload["newsList"]
                   if s.get("region") == "taiwan"
                   and s.get("sourceId") == "moea"]
        self.assertLessEqual(len(tw_moea), 2)

    def _drop_noaa_on_deterministic_repair(self):
        # 包裝 repair_english_fields：確定性修補（allow_model_call
        # =False，只有受約束重新選稿路徑這樣呼叫）時，把換入的
        # noaa 稿模擬成修補丟棄，驗 S3 的帳實一致與原因留存。
        real_repair = un.repair_english_fields

        def fake_repair(stories, source_titles, *, today_str,
                        allow_model_call=True):
            kept, stats = real_repair(
                stories, source_titles, today_str=today_str,
                allow_model_call=allow_model_call)
            if not allow_model_call:
                trimmed = [s for s in kept
                           if s.get("sourceId") != "noaa"]
                if len(trimmed) != len(kept):
                    stats = dict(stats)
                    stats["dropped"] = int(stats.get("dropped") or 0) \
                        + (len(kept) - len(trimmed))
                    return trimmed, stats
            return kept, stats

        return mock.patch.object(
            un, "repair_english_fields", fake_repair)

    def test_constrained_added_filtered_after_repair_drop(self):
        # T3(a)：CAT_OVER 情境——受約束重新選稿換入 noaa，但修補
        # 丟掉它；丟掉後重驗仍過 → 照常出刊，但紀錄的 added 不得
        # 列被丟的稿（帳實一致），最終版面也不含 noaa。
        articles, generated = clean_edition()
        articles[8] = cand(101, "eu_commission", "tech")
        articles[11] = cand(104, "nasa", "tech")
        generated["stories"][8] = model_item(
            articles[8], score=2, kind="indirect")
        generated["stories"][11] = model_item(
            articles[11], score=2, kind="indirect")
        rc, _out = self.run_main(
            payload=(articles, generated),
            extra_patches=(self._drop_noaa_on_deterministic_repair(),))
        self.assertEqual(rc, 0)
        record = self._only_record()
        self.assertTrue(record["degradedRepair"])
        self.assertTrue(record["constrainedReselection"]["removed"])
        self.assertEqual(record["constrainedReselection"]["added"], [])
        codes = [e["reasonCode"] for e in record["eliminations"]]
        self.assertIn("EN_FIELD", codes)
        payload = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertNotIn(
            "noaa", [s.get("sourceId") for s in payload["newsList"]])

    def test_constrained_repair_drop_breaking_revalidation(self):
        # T3(b)：全版洲別恰為 Asia／Europe／North America；國際
        # 區 tech 超限組含北美唯一持有者 nasa。受約束重新選稿以
        # noaa 換出 nasa 後，北美改由 noaa 持有；修補丟掉 noaa →
        # 重驗因洲數不足未過 → 保留上一版，且 unsolvableReasons
        # 必須留下「修補後重驗未通過」的原因（S3，不得靜默）。
        articles, generated = clean_edition()
        articles[8] = cand(101, "eu_commission", "tech")
        articles[9] = cand(102, "beehive", "finance", continent="Europe")
        articles[10] = cand(103, "global_voices", "tech",
                           continent="Europe")
        articles[11] = cand(104, "nasa", "tech")
        articles[12] = cand(105, "state_dept", "climate",
                            continent="Europe")
        articles[13] = cand(106, "dol", "culture", continent="Europe")
        generated["stories"][8] = model_item(
            articles[8], score=2, kind="indirect")
        generated["stories"][9] = model_item(
            articles[9], score=3, kind="direct")
        generated["stories"][10] = model_item(
            articles[10], score=2, kind="indirect")
        generated["stories"][11] = model_item(
            articles[11], score=0, kind="none")
        generated["stories"][12] = model_item(
            articles[12], score=2, kind="indirect")
        generated["stories"][13] = model_item(
            articles[13], score=3, kind="direct")
        rc, _out = self.run_main(
            payload=(articles, generated),
            extra_patches=(self._drop_noaa_on_deterministic_repair(),))
        self.assertEqual(rc, 1)
        record = self._only_record()
        self.assertFalse(record["degradedRepair"])
        self.assertIsNone(record["constrainedReselection"])
        self.assertTrue(record["unsolvableReasons"])
        self.assertIn("修補後重驗未通過",
                      record["unsolvableReasons"][0])
        self.assertIsNotNone(record["reselectionSearch"])
        self.assertEqual(record["editionFailureCode"],
                         "VALIDATION_FAIL")

    def test_composition_block_code_mapping(self):
        self.assertEqual(
            un._composition_block_code(
                "台灣區分類集中度過高：科技與供應鏈 共 3 則"), "CAT_OVER")
        self.assertEqual(
            un._composition_block_code(
                "", ["國際區來源集中度過高：nasa 共 3 則"]), "SRC_OVER")
        self.assertEqual(
            un._composition_block_code(
                "國際區未證明與台灣有關 4 則過多"),
            "ZERO_OVER")
        # 多種並存依優先序（CAT_OVER 先於 SRC_OVER 先於 ZERO_OVER）
        self.assertEqual(
            un._composition_block_code(
                "來源集中度過高；分類集中度過高"), "CAT_OVER")
        # 無配比訊號不硬附碼
        self.assertIsNone(
            un._composition_block_code("來源地太集中：至少要來自 3 個洲"))
        self.assertIsNone(un._composition_block_code(""))


if __name__ == "__main__":
    unittest.main()
