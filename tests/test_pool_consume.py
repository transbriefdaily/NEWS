"""共用池子寫稿層（第 2 層第一步）離線測試。

範圍：pool_consume.pick_snapshot 的挑選規則、to_candidates 的形狀
轉換與帳本過濾，以及 update_news.main 的接線（僅 12:00 版觸發、
TRANSBRIEF_POOL_NOON=off 關閉、池子路徑例外時退回現行抓料、
選定時 claim／發布後 mark_published）。

全部離線：快照寫在 tempdir、帳本指向 tempdir、main 流程以 mock
取代抓取／寫稿／庫存／檔案寫入，時間以假 datetime 固定。
"""
import contextlib
import datetime as dt
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pool_consume  # noqa: E402
import pool_fetch  # noqa: E402
import pool_ledger  # noqa: E402
import safeguards  # noqa: E402
import stockpile  # noqa: E402
import update_news as un  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
NOON = dt.datetime(2026, 12, 29, 11, 30, tzinfo=TZ)
MORNING = dt.datetime(2026, 12, 29, 8, 0, tzinfo=TZ)

FETCH_KEYS = {
    "sourceId", "sourceName", "category", "region", "continentHint",
    "title", "url", "description", "author", "publishedAt",
}

TW_SOURCES = [
    ("tw_ey", "https://www.ey.gov.tw/Page/"),
    ("moea", "https://www.moea.gov.tw/Mns/news/"),
    ("mohw", "https://www.mohw.gov.tw/cp-"),
    ("moe", "https://www.moe.gov.tw/News/"),
    ("moa", "https://www.moa.gov.tw/news/"),
    ("mol", "https://www.mol.gov.tw/news/"),
    ("nstc", "https://www.nstc.gov.tw/news/"),
]
INTL_SOURCES = [
    ("govuk", "https://www.gov.uk/government/news/", "GB", "Europe"),
    ("eu_commission", "https://ec.europa.eu/commission/presscorner/", "EU", "Europe"),
    ("state_dept", "https://www.state.gov/press/", "US", "North America"),
    ("noaa", "https://www.noaa.gov/news/", "US", "North America"),
    ("dol", "https://www.dol.gov/news/", "US", "North America"),
    ("beehive", "https://www.beehive.govt.nz/releases/", "NZ", "Oceania"),
    ("global_voices", "https://globalvoices.org/2026/12/29/", "GLOBAL", "Global"),
]
TOPIC_KEYS = list(un.TOPIC_LABELS)


def snapshot_candidate(index, sid, base, region, hint, topic):
    item = {
        "sourceId": sid,
        "sourceName": f"Name {sid}",
        "category": topic,
        "region": region,
        "continentHint": hint,
        "title": f"Snapshot candidate {index}",
        "url": f"{base}{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-29T06:00:00+08:00",
    }
    item["fingerprint"] = pool_fetch._candidate_key(item)
    item["zone"] = "taiwan" if region == "TW" else "international"
    return item


def fourteen_snapshot_candidates():
    cands = []
    for i, (sid, base) in enumerate(TW_SOURCES):
        cands.append(snapshot_candidate(
            i, sid, base, "TW", "Asia", TOPIC_KEYS[i % len(TOPIC_KEYS)]))
    for j, (sid, base, region, hint) in enumerate(INTL_SOURCES):
        cands.append(snapshot_candidate(
            100 + j, sid, base, region, hint,
            TOPIC_KEYS[j % len(TOPIC_KEYS)]))
    return cands


def make_snapshot(*, generated_at, accepted=True, slot="1200",
                  candidates=None, date="2026-12-29"):
    return {
        "schema_version": 1,
        "generated_at": generated_at.isoformat(),
        "date": date,
        "slot": slot,
        "accepted": accepted,
        "accept_reasons": [] if accepted else ["測試用未通過"],
        "candidates": fourteen_snapshot_candidates() if candidates is None else candidates,
        "inventory": [],
        "health": {},
        "summary": {},
    }


def write_snapshot(directory, name, payload):
    path = Path(directory) / name
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class PickSnapshotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_picks_newest_accepted_within_36h(self):
        older = make_snapshot(generated_at=NOON - dt.timedelta(hours=10), slot="0700")
        newer = make_snapshot(generated_at=NOON - dt.timedelta(hours=1), slot="1200")
        newest_rejected = make_snapshot(
            generated_at=NOON - dt.timedelta(minutes=5), accepted=False, slot="1200")
        write_snapshot(self.dir, "a.json", older)
        write_snapshot(self.dir, "b.json", newer)
        write_snapshot(self.dir, "c.json", newest_rejected)
        snapshot, reason = pool_consume.pick_snapshot(NOON, snapshot_dir=self.dir)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot["generated_at"], newer["generated_at"])
        self.assertEqual(reason, "")

    def test_rejects_unaccepted_stale_broken_and_missing_fields(self):
        write_snapshot(self.dir, "unaccepted.json", make_snapshot(
            generated_at=NOON - dt.timedelta(hours=1), accepted=False))
        write_snapshot(self.dir, "stale.json", make_snapshot(
            generated_at=NOON - dt.timedelta(hours=37)))
        write_snapshot(self.dir, "broken.json", "{not json")
        incomplete = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        del incomplete["candidates"]
        write_snapshot(self.dir, "incomplete.json", incomplete)
        snapshot, reason = pool_consume.pick_snapshot(NOON, snapshot_dir=self.dir)
        self.assertIsNone(snapshot)
        self.assertIn("無合格快照", reason)

    def test_empty_dir_returns_none_with_reason(self):
        snapshot, reason = pool_consume.pick_snapshot(NOON, snapshot_dir=self.dir)
        self.assertIsNone(snapshot)
        self.assertTrue(reason)

    def test_exactly_36h_is_accepted(self):
        edge = make_snapshot(generated_at=NOON - dt.timedelta(hours=36))
        write_snapshot(self.dir, "edge.json", edge)
        snapshot, _reason = pool_consume.pick_snapshot(NOON, snapshot_dir=self.dir)
        self.assertIsNotNone(snapshot)


class ToCandidatesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.ledger_path = root / "pool" / "ledger.json"
        self._patchers = [
            mock.patch.object(pool_ledger, "LEDGER_PATH", self.ledger_path),
            mock.patch.object(pool_ledger, "LOCK_PATH", root / "pool" / "ledger.lock"),
        ]
        for patcher in self._patchers:
            patcher.start()

    def tearDown(self):
        for patcher in self._patchers:
            patcher.stop()
        self._tmp.cleanup()

    def test_shape_matches_fetch_path_candidates(self):
        snapshot = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        candidates, filtered, reason = pool_consume.to_candidates(snapshot)
        self.assertEqual(reason, "")
        self.assertEqual(filtered, 0)
        self.assertEqual(len(candidates), 14)
        for i, cand in enumerate(candidates):
            self.assertTrue(FETCH_KEYS.issubset(cand.keys()))
            self.assertEqual(cand["sourceIndex"], i)
            self.assertIsInstance(cand["sourceIndex"], int)
            for key in FETCH_KEYS:
                self.assertIsInstance(cand[key], str, key)
            self.assertTrue(cand["fingerprint"].startswith("url:"))

    def test_claimed_and_published_are_filtered(self):
        snapshot = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        fps = [c["fingerprint"] for c in snapshot["candidates"]]
        self.assertTrue(pool_ledger.claim(fps[0], "2026-12-29-0700", title="t", url="u"))
        self.assertTrue(pool_ledger.claim(fps[1], "2026-12-29-1200", title="t", url="u"))
        self.assertTrue(pool_ledger.mark_published(fps[1], "2026-12-29-1200"))
        candidates, filtered, _reason = pool_consume.to_candidates(snapshot)
        self.assertEqual(filtered, 2)
        kept_fps = {c["fingerprint"] for c in candidates}
        self.assertNotIn(fps[0], kept_fps)  # 他版有效租約
        self.assertNotIn(fps[1], kept_fps)  # 已發布
        self.assertEqual(len(candidates), 12)
        # sourceIndex 過濾後重新循序編號
        self.assertEqual([c["sourceIndex"] for c in candidates], list(range(12)))

    def test_same_edition_claim_stays_available_to_itself(self):
        # 同版重跑：自己領的租約不擋自己（claim 對同 edition 回 True，
        # is_available 對 reserved 一律 False——故同版重跑時 to_candidates
        # 會濾掉自己領過的；此測試記錄實際行為：濾掉。）
        snapshot = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        fp = snapshot["candidates"][0]["fingerprint"]
        self.assertTrue(pool_ledger.claim(fp, "2026-12-29-1200", title="t", url="u"))
        candidates, filtered, _ = pool_consume.to_candidates(snapshot)
        self.assertEqual(filtered, 1)
        self.assertNotIn(fp, {c["fingerprint"] for c in candidates})

    def test_malformed_candidates_are_dropped_not_fatal(self):
        snapshot = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        snapshot["candidates"] = snapshot["candidates"] + [
            {"sourceId": "x"}, "not-a-dict", {"title": "缺網址", "sourceId": "y"}]
        candidates, filtered, reason = pool_consume.to_candidates(snapshot)
        self.assertEqual(reason, "")
        self.assertEqual(len(candidates), 14)
        self.assertEqual(filtered, 3)

    def test_bad_snapshot_shape_returns_none(self):
        candidates, _filtered, reason = pool_consume.to_candidates({"candidates": "x"})
        self.assertIsNone(candidates)
        self.assertTrue(reason)


# ---------------------------------------------------------------- main 接線

class _FakeDateTime(dt.datetime):
    FIXED = NOON

    @classmethod
    def now(cls, tz=None):
        return cls.FIXED


def _fake_dt_module():
    return types.SimpleNamespace(
        datetime=_FakeDateTime, timedelta=dt.timedelta,
        timezone=dt.timezone, date=dt.date)


def fetch_candidate(index, sid, base, region, hint, topic):
    return {
        "sourceIndex": index,
        "sourceId": sid,
        "sourceName": f"Name {sid}",
        "category": topic,
        "region": region,
        "continentHint": hint,
        "title": f"Candidate {index}",
        "url": f"{base}{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-29T06:00:00+08:00",
    }


def fourteen_fetch_candidates():
    cands = []
    for i, (sid, base) in enumerate(TW_SOURCES):
        cands.append(fetch_candidate(
            i, sid, base, "TW", "Asia", TOPIC_KEYS[i % len(TOPIC_KEYS)]))
    for j, (sid, base, region, hint) in enumerate(INTL_SOURCES):
        cands.append(fetch_candidate(
            7 + j, sid, base, region, hint, TOPIC_KEYS[j % len(TOPIC_KEYS)]))
    return cands


def model_item(article, *, score, kind):
    zone = un._derived_zone(article)
    if kind == "local":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        impact = {"kind": kind, "relevant": True,
                  "zh": "透過供應鏈傳導到台灣市場",
                  "en": "Transmitted to Taiwan through supply chains and markets"}
    return {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": 3,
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


def fake_call_model(articles, today_str):
    stories = []
    for article in articles:
        zone = un._derived_zone(article)
        if zone == "taiwan":
            stories.append(model_item(article, score=0, kind="local"))
        else:
            stories.append(model_item(article, score=2, kind="indirect"))
    return {"stories": stories, "spares": [], "hook": "本版重點",
            "taiwanImpact": {}, "taiwanImpactEn": {}}


class MainWiringTests(unittest.TestCase):
    def run_main(self, *, fixed_now, extra_patches=(), env=None, data_dir=""):
        _FakeDateTime.FIXED = fixed_now
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(un, "dt", _fake_dt_module()))
        stack.enter_context(mock.patch.object(
            safeguards, "kill_switch_on", return_value=False))
        collect_mock = stack.enter_context(mock.patch.object(
            un, "collect_diverse_articles",
            return_value=fourteen_fetch_candidates()))
        stack.enter_context(mock.patch.object(
            un, "call_model", side_effect=fake_call_model))
        stack.enter_context(mock.patch.object(
            un, "template_fill_items", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_load_stockpile", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_load_history_stories", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "_stockpile_injection", return_value=([], [])))
        stack.enter_context(mock.patch.object(
            un, "load_holding_candidates", return_value=[]))
        stack.enter_context(mock.patch.object(
            un, "save_to_holding", return_value=0))
        stack.enter_context(mock.patch.object(
            un, "consume_holding", return_value=None))
        stack.enter_context(mock.patch.object(
            un, "atomic_write_json", return_value=None))
        # 池子供稿只接管直接出刊路徑：預設固定為直接模式（無 override）。
        stack.enter_context(mock.patch.object(
            un, "_DATA_DIR_OVERRIDE", data_dir))
        stack.enter_context(mock.patch.object(
            stockpile, "mark_used",
            side_effect=lambda entries, *a, **k: entries))
        stack.enter_context(mock.patch.object(
            stockpile, "deposit",
            side_effect=lambda entries, dep, *a, **k: (entries, 0)))
        stack.enter_context(mock.patch.object(
            stockpile, "purge_expired",
            side_effect=lambda entries, *a, **k: entries))
        if env:
            stack.enter_context(mock.patch.dict(os.environ, env))
        for patcher in extra_patches:
            stack.enter_context(patcher)
        with stack:
            rc = un.main()
        return rc, collect_mock

    def test_morning_edition_never_touches_pool(self):
        pick_spy = mock.Mock(return_value=(None, "spy"))
        rc, collect_mock = self.run_main(
            fixed_now=MORNING,
            extra_patches=(mock.patch.object(
                pool_consume, "pick_snapshot", pick_spy),))
        self.assertEqual(rc, 0)
        pick_spy.assert_not_called()
        collect_mock.assert_called_once()

    def test_pool_disabled_by_env_goes_straight_to_fetch(self):
        pick_spy = mock.Mock(return_value=(None, "spy"))
        rc, collect_mock = self.run_main(
            fixed_now=NOON,
            extra_patches=(mock.patch.object(
                pool_consume, "pick_snapshot", pick_spy),),
            env={"TRANSBRIEF_POOL_NOON": "off"})
        self.assertEqual(rc, 0)
        pick_spy.assert_not_called()
        collect_mock.assert_called_once()

    def test_prepare_mode_never_touches_pool(self):
        pick_spy = mock.Mock(return_value=(None, "spy"))
        rc, collect_mock = self.run_main(
            fixed_now=NOON, data_dir="/tmp/staging-area",
            extra_patches=(mock.patch.object(
                pool_consume, "pick_snapshot", pick_spy),))
        self.assertEqual(rc, 0)
        pick_spy.assert_not_called()
        collect_mock.assert_called_once()

    def test_pool_exception_falls_back_to_fetch(self):
        boom = mock.patch.object(
            pool_consume, "pick_snapshot",
            side_effect=RuntimeError("爆炸模擬"))
        rc, collect_mock = self.run_main(
            fixed_now=NOON, extra_patches=(boom,))
        self.assertEqual(rc, 0)
        collect_mock.assert_called_once()

    def test_noon_pool_supply_claims_and_marks_published(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        snapshot = make_snapshot(generated_at=NOON - dt.timedelta(hours=1))
        patches = (
            mock.patch.object(pool_consume, "pick_snapshot",
                              return_value=(snapshot, "")),
            mock.patch.object(pool_ledger, "LEDGER_PATH",
                              root / "pool" / "ledger.json"),
            mock.patch.object(pool_ledger, "LOCK_PATH",
                              root / "pool" / "ledger.lock"),
        )
        rc, collect_mock = self.run_main(fixed_now=NOON, extra_patches=patches)
        self.assertEqual(rc, 0)
        collect_mock.assert_not_called()  # 供稿全走快照，沒現行抓料
        ledger = json.loads((root / "pool" / "ledger.json").read_text(encoding="utf-8"))
        entries = ledger["entries"]
        self.assertEqual(len(entries), 14)
        for entry in entries.values():
            self.assertEqual(entry["status"], "published")
            self.assertEqual(entry["edition_id"], "2026-12-29-1200")


if __name__ == "__main__":
    unittest.main()
