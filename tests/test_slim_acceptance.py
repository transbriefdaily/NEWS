"""精簡模式步驟 5 驗收補測（規格 5.H 未被步驟 1–4 覆蓋的項目）：
- deadline 邊界 −1 秒／+1 秒、預算起點不受抓料耗時影響
- 國際區下限：台灣燒滿自己的一半，國際仍有完整下限（牆鐘交棒）
- 台灣省下的時間流給國際（國際可用超過自己名目的一半）
- 精簡收斂下系統性事實停發照常觸發
- 精簡收斂下整版停發（則數不足）時 slim 彙總照記（退回包改寫案例，移植時並存保留）
- gate 時鐘持續異常：只 fallback 一次、check 不外拋、已鎖定不解鎖
- 精簡 prepare 失敗後，下一次 prepare 照常（不鎖死）
- slimMode 不改變逐則 degraded（社群／短片資格的判讀依據）
"""
import copy
import importlib.util
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import update_news as un  # noqa: E402
from tests.test_slim_mode import (  # noqa: E402
    FakeClock, candidate, gemini_payload, model_story,
    rewrite_payload, run_call_model_clock)


def _load_sibling(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tsp = _load_sibling("test_staged_publish")
tsl = _load_sibling("test_slim_prepare")
ter = _load_sibling("test_edition_records")
import draft_repair  # noqa: E402
import prepare_edition as prep  # noqa: E402


class DeadlineBoundaryTests(unittest.TestCase):
    def test_minus_one_second_not_expired_plus_one_expired(self):
        clock = FakeClock(1000.0)
        slim = un.SlimDeadline(1000.0, 720, clock=clock)
        clock.advance(719.0)  # 距 overall deadline 還差 1 秒
        self.assertFalse(slim.check("international", "write"))
        clock.advance(2.0)    # 超過 1 秒
        self.assertTrue(slim.check("international", "write"))

    def test_budget_start_independent_of_fetch_time(self):
        # 預算起點 = call_model 進入點（started），與先前抓料
        # 花多久無關：started 不同，deadline 跟著 started 走。
        slim = un.SlimDeadline(5000.0, 720, clock=FakeClock(5000.0))
        self.assertEqual(slim.zone_deadline("taiwan"), 5360.0)
        self.assertEqual(slim.zone_deadline("international"), 5720.0)

    def test_clock_always_raises_falls_back_once_never_raises(self):
        def bad_clock():
            raise RuntimeError("clock dead")
        slim = un.SlimDeadline(1000.0, 720, clock=bad_clock)
        self.assertFalse(slim.check("taiwan", "write"))
        self.assertFalse(slim.check("taiwan", "write"))
        self.assertFalse(slim.check("international", "repair"))
        summary = slim.summary()
        self.assertTrue(summary["fallback"])
        self.assertFalse(summary["converged"])

    def test_locked_zone_stays_locked_when_clock_later_fails(self):
        clock = FakeClock(1000.0)
        slim = un.SlimDeadline(1000.0, 720, clock=clock)
        clock.advance(400.0)
        self.assertTrue(slim.check("taiwan", "write"))
        slim._clock = lambda: (_ for _ in ()).throw(RuntimeError("x"))
        # 已鎖定在讀時鐘之前就回傳，不受後續異常影響、不解鎖。
        self.assertTrue(slim.check("taiwan", "write"))
        self.assertFalse(slim.summary()["fallback"])


class IntlFloorTests(unittest.TestCase):
    def test_taiwan_burns_its_half_intl_still_gets_floor(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        intl = [candidate(100 + i, "international") for i in range(7)]

        def handler(kind, prompt):
            if kind == "rewrite":
                return rewrite_payload([])
            if prompt["zone"] == "taiwan":
                clock.advance(360.0)  # 台灣把自己的一半燒滿
                return urllib.error.URLError("slow")
            return gemini_payload([model_story(a) for a in intl])

        result, _ = run_call_model_clock(taiwan + intl, handler, clock)
        intl_stories = [s for s in result["stories"]
                        if s["zone"] == "international"]
        self.assertEqual(len(intl_stories), 7)
        self.assertNotIn("international",
                         result["slim"]["convergedZones"])

    def test_intl_uses_time_taiwan_saved_wall_clock(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        intl = [candidate(100 + i, "international") for i in range(7)]
        intl_calls = {"n": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                return rewrite_payload([])
            if prompt["zone"] == "taiwan":
                clock.advance(300.0)  # 台灣 300 秒寫滿（省 60）
                return gemini_payload(
                    [model_story(a) for a in taiwan])
            intl_calls["n"] += 1
            if intl_calls["n"] == 1:
                # 國際第一呼叫內耗時 400 秒（> 名目一半 360）：
                # 只有「截止 = 啟動 +720」的牆鐘口徑放得行。
                clock.advance(400.0)
                return gemini_payload([model_story(intl[0])])
            return gemini_payload([model_story(a) for a in intl[1:]])

        result, _ = run_call_model_clock(taiwan + intl, handler, clock)
        self.assertEqual(intl_calls["n"], 2)
        intl_stories = [s for s in result["stories"]
                        if s["zone"] == "international"]
        self.assertEqual(len(intl_stories), 7)


def _finding(source_id, title):
    return {
        "storyId": "", "storyKey": "", "sourceId": source_id,
        "titleZh": title, "type": "FACT_NUMBER", "field": "zh",
        "detail": "數字對不上：草稿「900億元」在來源找不到對應",
        "blocking": True, "mode": "gate",
    }


class SystemicStopUnderSlimTests(ter.MainRecordBase):
    def test_systemic_stop_fires_when_slim_converged(self):
        articles, generated = ter.clean_edition()
        generated = dict(generated)
        generated["slim"] = dict(tsl.SlimFlagChannelRecordTests
                                 .SLIM_SUMMARY)
        findings = [_finding(f"src{i}", f"捏造標題{i}")
                    for i in range(3)]

        def _call_model(*args, **kwargs):
            un.FACT_GATE_FINDINGS.extend(copy.deepcopy(findings))
            return copy.deepcopy(generated)

        # 本測試驗 enforce 模式的停發行為（2027-01-02 修法包
        # PR-1 起預設 record_only 止血，雙模式對照見
        # test_systemic_stop_mode）。
        rc, _out = self.run_main(
            payload=(articles, generated),
            extra_patches=(
                mock.patch.object(un, "call_model",
                                  side_effect=_call_model),
                mock.patch.object(draft_repair, "SYSTEMIC_STOP_MODE",
                                  "enforce"),))
        self.assertEqual(rc, 1)
        self.assertFalse(self.news_path.exists())  # 保留上一版
        record = json.loads(
            self.record_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(record["editionFailureCode"],
                         "SYSTEMIC_FACT_FAIL")
        self.assertTrue(record["slimMode"])  # 精簡與停發並存照記


class EditionStopUnderSlimTests(ter.MainRecordBase):
    # 移植保留（2027-01-02）：本類是退回包在閘門不存在時改寫的
    # 案例，驗「停發時 slim 彙總照記」——與上方系統性停發案例
    # 驗同一性質、不同觸發源，兩者並存。
    def test_below_floor_stop_still_records_slim_summary(self):
        # 2027-01-02 退回包改寫：原案例以系統性事實停發為觸發源，
        # 事實閘門退回後該停發路徑不存在；改以「國際區則數不足」
        # （COUNT_BELOW_FLOOR）觸發整版停發，被驗性質不變——停發
        # 時 slim 彙總照記、出刊紀錄帶 editionFailureCode、保留
        # 上一版。候補全數用罄（無備選、無模板補位空間）才會
        # 真的跌破下限：文章只給實際用到的 10 則（台 7＋國際 3）。
        articles, generated = ter.clean_edition()
        intl_stories = [s for s in generated["stories"]
                        if s["zone"] == "international"][:3]
        kept = [s for s in generated["stories"]
                if s["zone"] == "taiwan"] + intl_stories
        used_idx = {s["sourceIndex"] for s in kept}
        articles = [a for a in articles
                    if a["sourceIndex"] in used_idx]
        generated = dict(generated)
        generated["stories"] = kept
        generated["spares"] = []
        generated["slim"] = dict(tsl.SlimFlagChannelRecordTests
                                 .SLIM_SUMMARY)

        def _call_model(*args, **kwargs):
            return copy.deepcopy(generated)

        rc, _out = self.run_main(
            payload=(articles, generated),
            extra_patches=(
                mock.patch.object(un, "call_model",
                                  side_effect=_call_model),))
        self.assertEqual(rc, 1)
        self.assertFalse(self.news_path.exists())  # 保留上一版
        record = json.loads(
            self.record_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(record["editionFailureCode"],
                         "COUNT_BELOW_FLOOR")
        self.assertTrue(record["slimMode"])  # 精簡與停發並存照記


class PrepareNotLockedAfterSlimFailureTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        formal = tsp.make_payload(tsp.DATE, tsp.FORMAL_UPDATED)
        tsl.write_json(self.root / "news.json", formal)
        tsl.write_json(self.root / "news_archive.json", [formal])
        tsl.write_json(self.root / "stockpile.json", [])
        self.addCleanup(self._tmp.cleanup)

    def test_failed_slim_prepare_does_not_lock_next(self):
        old = tsl.shaped_payload(4, 4, degraded=1, slim=True)
        runner, _ = tsp.fake_runner(old)
        self.assertEqual(
            prep.run_prepare(self.root, tsp.DATE, tsp.SLOT,
                             runner=runner), 0)
        # 下一次 prepare：管線失敗（rc=1）→ 待發區不更新
        fail_runner, _ = tsp.fake_runner(old, rc=1)
        self.assertEqual(
            prep.run_prepare(self.root, tsp.DATE, tsp.SLOT,
                             runner=fail_runner), 1)
        pending = json.loads(
            (self.root / "pending" / "news.json").read_text(
                encoding="utf-8"))
        self.assertTrue(pending["slimMode"])
        # 再下一次：較佳非精簡成品照常取代（沒有被前次卡住）
        new = tsl.shaped_payload(4, 4, degraded=0, slim=False,
                                 updated=tsl.NEW_UPDATED)
        runner2, calls2 = tsp.fake_runner(new)
        self.assertEqual(
            prep.run_prepare(self.root, tsp.DATE, tsp.SLOT,
                             runner=runner2), 0)
        self.assertEqual(calls2["n"], 1)
        pending = json.loads(
            (self.root / "pending" / "news.json").read_text(
                encoding="utf-8"))
        self.assertEqual(pending["updatedAt"], tsl.NEW_UPDATED)
        self.assertFalse(pending["slimMode"])


class SlimDoesNotChangeStoryFlagsTests(ter.MainRecordBase):
    def test_story_degraded_flags_identical_with_and_without_slim(self):
        rc, _ = self.run_main()
        self.assertEqual(rc, 0)
        news_a = json.loads(self.news_path.read_text(encoding="utf-8"))
        articles, generated = ter.clean_edition()
        generated = dict(generated)
        generated["slim"] = dict(tsl.SlimFlagChannelRecordTests
                                 .SLIM_SUMMARY)
        rc, _ = self.run_main(payload=(articles, generated))
        self.assertEqual(rc, 0)
        news_b = json.loads(self.news_path.read_text(encoding="utf-8"))
        self.assertFalse(news_a["slimMode"])
        self.assertTrue(news_b["slimMode"])
        flags_a = [(s["id"], s.get("degraded"))
                   for s in news_a["stories"]]
        flags_b = [(s["id"], s.get("degraded"))
                   for s in news_b["stories"]]
        self.assertEqual(flags_a, flags_b)


if __name__ == "__main__":
    unittest.main()
