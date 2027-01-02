"""防斷更精簡模式測試（八項優化第 4 項・設計草案 v2.1 定版規格）。

步驟 1：deadline 物件統一＋精簡收斂語意＋合批重寫內部重試迴圈
deadline 檢查。全部以假時鐘（fake clock）驅動，不真的 sleep、
不呼叫 Gemini、不碰網路。
"""
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import draft_repair  # noqa: E402
import prepare_edition as prep  # noqa: E402
import update_news as un  # noqa: E402

TODAY = "2026-12-25"
TOPIC_CODES = list(un.TOPIC_LABELS)
CONTINENTS = ["Asia", "Europe", "Africa", "North America",
              "South America", "Oceania", "Asia"]


def candidate(index, zone, **overrides):
    taiwan = zone == "taiwan"
    base = {
        "sourceIndex": index,
        "sourceId": f"tw_src{index}" if taiwan else f"intl_src{index}",
        "sourceName": f"Source {index}",
        "category": TOPIC_CODES[index % len(TOPIC_CODES)],
        "region": "TW" if taiwan else "US",
        "continentHint": "Asia" if taiwan else CONTINENTS[index % len(CONTINENTS)],
        "title": f"Candidate {index}",
        "url": f"https://example.com/{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-25T06:00:00+08:00",
    }
    base.update(overrides)
    return base


def model_story(article, impact=None, **overrides):
    zone = un._derived_zone(article)
    story = {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": 3,
        "impact": impact or {
            "kind": "local" if zone == "taiwan" else "indirect",
            "zh": "在地影響完整說明" if zone == "taiwan" else "透過供應鏈傳導到台灣",
            "en": "Complete local impact" if zone == "taiwan" else "Transmitted to Taiwan through supply chains",
            "relevant": True,
        },
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": article["category"],
        "taiwanScore": (
            0 if zone == "taiwan"
            else {"none": 0, "indirect": 2, "direct": 3}.get(
                (impact or {}).get("kind", "indirect"), 2)
        ),
        "title": f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }
    story.update(overrides)
    return story


def gemini_payload(stories):
    body = {
        "hook": "本版重點",
        "stories": stories,
        "taiwanImpact": {k: "【間接影響】測試" for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test" for k in ("security", "energy", "finance", "tech", "conclusion")},
    }
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(body, ensure_ascii=False)}]}}]}


def rewrite_payload(fixes):
    body = {"fixes": fixes}
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(body, ensure_ascii=False)}]}}]}


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class FakeClock:
    """可手動推進的假時鐘：call_model 內所有 monotonic 讀數都
    由它供給，handler 可在呼叫中 advance() 模擬時間流逝。"""

    def __init__(self, start=1000.0):
        self.t = float(start)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)


def run_call_model_clock(articles, handler, clock, extra_env=None):
    """handler(kind, prompt) -> payload dict 或 Exception。
    kind 為 "write" 或 "rewrite"。回傳 (result, prompts)。"""
    prompts = []

    def fake_urlopen(request, timeout=45):
        body = json.loads(request.data.decode("utf-8"))
        prompt = json.loads(body["contents"][0]["parts"][0]["text"])
        kind = "rewrite" if prompt.get("task") == "draft_rewrite" else "write"
        prompts.append((kind, prompt))
        result = handler(kind, prompt)
        if isinstance(result, Exception):
            raise result
        return FakeResponse(result)

    env = {"GEMINI_API_KEY": "fake-key"}
    if extra_env:
        env.update(extra_env)
    with (
        mock.patch.dict(os.environ, env),
        mock.patch.object(un, "discover_model_v1beta", return_value="model-a"),
        mock.patch.object(un, "DISCOVERED_MODELS",
                          ["model-a", "model-b", "model-c"]),
        mock.patch.object(un.urllib.request, "urlopen",
                          side_effect=fake_urlopen),
        mock.patch.object(un.time, "sleep", return_value=None),
        mock.patch.object(un.time, "monotonic", clock),
    ):
        result = un.call_model(articles, TODAY)
    return result, prompts


def taiwan_full(articles):
    return [model_story(a) for a in articles
            if un._derived_zone(a) == "taiwan"]


# ── 步驟 1：SlimDeadline 單位測試 ──

class SlimDeadlineUnitTests(unittest.TestCase):
    def make(self, clock, budget=720, enabled=True, start=1000.0):
        return un.SlimDeadline(start, budget, enabled=enabled, clock=clock)

    def test_zone_deadlines_split_w_in_half(self):
        clock = FakeClock()
        slim = self.make(clock)
        self.assertEqual(slim.zone_deadline("taiwan"), 1360.0)
        self.assertEqual(slim.zone_deadline("international"), 1720.0)
        self.assertEqual(slim.overall_deadline, 1720.0)

    def test_check_before_deadline_is_false(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(359)
        self.assertFalse(slim.check("taiwan", "write"))
        self.assertFalse(slim.converged)

    def test_check_at_exact_deadline_is_true(self):
        # 邊界取「不發」側：now == deadline 視同到點（規格 5.H）。
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(360)
        self.assertTrue(slim.check("taiwan", "write"))
        self.assertTrue(slim.converged_for("taiwan"))

    def test_lock_once_trigger_not_rewritten(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(400)
        self.assertTrue(slim.check("taiwan", "write"))
        first = slim.first_trigger
        self.assertEqual(first["reason"], "write_deadline")
        self.assertEqual(first["elapsedSeconds"], 400.0)
        clock.advance(500)
        self.assertTrue(slim.check("taiwan", "write"))
        self.assertIs(slim.first_trigger, first)
        self.assertEqual(slim.first_trigger["elapsedSeconds"], 400.0)

    def test_zones_converge_independently(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(360)  # 台灣到點、國際未到
        self.assertTrue(slim.check("taiwan", "write"))
        self.assertFalse(slim.check("international", "write"))
        clock.advance(360)  # 國際到點
        self.assertTrue(slim.check("international", "write"))
        self.assertEqual(
            slim.triggers["international"]["reason"], "write_deadline")

    def test_repair_phase_reason_code(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(720)
        self.assertTrue(slim.check("international", "repair"))
        self.assertEqual(
            slim.triggers["international"]["reason"], "repair_deadline")

    def test_disabled_never_converges(self):
        clock = FakeClock()
        slim = self.make(clock, enabled=False)
        clock.advance(100000)
        self.assertFalse(slim.check("taiwan", "write"))
        self.assertFalse(slim.check("international", "repair"))
        self.assertFalse(slim.converged)

    def test_overshoot_seconds_recorded(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(360 + 45)  # 在途呼叫跨點 45 秒後才被注意到
        self.assertTrue(slim.check("taiwan", "write"))
        self.assertEqual(slim.first_trigger["overshootSeconds"], 45.0)
        self.assertEqual(slim.summary()["overshootSeconds"], 45.0)

    def test_slim_mode_requires_actual_suppression(self):
        # 5.D 為真條件：收斂但沒壓掉任何呼叫／重寫 → 不算精簡。
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(400)
        slim.check("taiwan", "write")
        self.assertTrue(slim.converged)
        self.assertFalse(slim.summary()["slimMode"])
        slim.note_suppressed_call()
        self.assertTrue(slim.summary()["slimMode"])

    def test_fail_open_only_once_and_locked_zone_stays(self):
        clock = FakeClock()
        slim = self.make(clock)
        clock.advance(400)
        self.assertTrue(slim.check("taiwan", "write"))  # 先鎖定台灣
        calls_before = clock.calls

        def boom():
            raise RuntimeError("clock broken")

        slim._clock = boom
        # 已鎖定的區不諮詢時鐘、維持收斂（例外不解鎖）。
        self.assertTrue(slim.check("taiwan", "write"))
        # 未鎖定區：閘故障 → fail-open 回 False、只記一次。
        self.assertFalse(slim.check("international", "write"))
        self.assertTrue(slim.fallback_used)
        self.assertIn("clock broken", slim.fallback_error)
        # fallback 後不再諮詢時鐘（換回好時鐘也不觸發）。
        slim._clock = clock
        clock.advance(100000)
        self.assertFalse(slim.check("international", "write"))
        self.assertEqual(clock.calls, calls_before)


# ── 步驟 1：重寫內部重試迴圈的 deadline 截斷（整合）──

def _rewrite_truncation_handler(clock, taiwan_articles, bad_src):
    """台灣第一次寫滿；國際第一次回一則可重寫的壞稿（enSummary
    空白），其後寫稿一律 URLError 耗盡 attempts。重寫呼叫：第
    1 試把時鐘推進到 deadline 之後並回 HTTP 500——修復 deadline
    檢查補上後，第 2 試不該再發。"""
    state = {"intl_writes": 0, "rewrite_calls": 0}

    def handler(kind, prompt):
        if kind == "rewrite":
            state["rewrite_calls"] += 1
            if state["rewrite_calls"] == 1:
                clock.advance(10000)
            return urllib.error.HTTPError(
                "https://example.invalid", 500, "boom", None, None)
        if prompt["zone"] == "taiwan":
            return gemini_payload(taiwan_full(taiwan_articles))
        state["intl_writes"] += 1
        if state["intl_writes"] == 1:
            return gemini_payload([model_story(bad_src, enSummary="")])
        return urllib.error.URLError("no more attempts")

    return handler, state


class RewriteRetryTruncationTests(unittest.TestCase):
    def _scenario(self, extra_env=None):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        handler, state = _rewrite_truncation_handler(
            clock, taiwan, bad_src)
        result, prompts = run_call_model_clock(
            taiwan + [bad_src], handler, clock, extra_env=extra_env)
        return result, state

    def test_retry_loop_stops_after_deadline(self):
        result, state = self._scenario()
        # 第 1 試跨過 deadline → 第 2／3 試被截斷，只發 1 次。
        self.assertEqual(state["rewrite_calls"], 1)
        slim = result["slim"]
        self.assertTrue(slim["converged"])
        self.assertEqual(slim["convergedZones"], ["international"])
        self.assertEqual(slim["reason"], "repair_deadline")
        self.assertGreaterEqual(slim["suppressedCalls"], 1)
        self.assertTrue(slim["slimMode"])

    def test_switch_off_keeps_original_retry_behavior(self):
        # 關閉開關：deadline_obj 不傳入，重試迴圈照現行把模型清
        # 單試完（3 個模型各 1 試），不因時鐘超點被截斷。
        result, state = self._scenario(
            extra_env={"TRANSBRIEF_SLIM_MODE": "off"})
        self.assertEqual(state["rewrite_calls"], 3)
        slim = result["slim"]
        self.assertFalse(slim["enabled"])
        self.assertFalse(slim["slimMode"])
        self.assertEqual(slim["suppressedCalls"], 0)


# ── 步驟 2：skipped_slim 終態與四態記帳 ──

class RewriteOutcomeStatesTests(unittest.TestCase):
    def states(self, events):
        return draft_repair.rewrite_outcome_states(events)

    def test_empty_events_all_zero(self):
        self.assertEqual(self.states([]), {
            "accepted": 0, "failed": 0, "skippedSlim": 0,
            "exhausted": 0})

    def test_precedence_accepted_over_skipped_over_failed(self):
        events = [
            {"kind": "rewrite_outcome", "cluster": "c1",
             "outcome": "failed", "round": 1},
            {"kind": "rewrite_skipped", "cluster": "c1",
             "outcome": "skipped_slim", "round": 2},
            {"kind": "rewrite_outcome", "cluster": "c2",
             "outcome": "failed", "round": 1},
            {"kind": "rewrite_skipped", "cluster": "c2",
             "outcome": "skipped_slim", "round": 1},
            {"kind": "rewrite_outcome", "cluster": "c2",
             "outcome": "accepted", "round": 1},
        ]
        states = self.states(events)
        self.assertEqual(states["skippedSlim"], 1)  # c1
        self.assertEqual(states["accepted"], 1)     # c2
        self.assertEqual(states["failed"], 0)

    def test_failed_at_max_round_counts_exhausted(self):
        events = [
            {"kind": "rewrite_outcome", "cluster": "c1",
             "outcome": "failed", "round": 1},
            {"kind": "rewrite_outcome", "cluster": "c1",
             "outcome": "failed", "round": 2},
            {"kind": "rewrite_outcome", "cluster": "c2",
             "outcome": "failed", "round": 1},
        ]
        states = self.states(events)
        self.assertEqual(states["exhausted"], 1)
        self.assertEqual(states["failed"], 1)

    def test_call_failed_is_no_state(self):
        events = [{"kind": "rewrite_outcome", "cluster": "c1",
                   "outcome": "call_failed", "round": 1}]
        self.assertEqual(self.states(events), {
            "accepted": 0, "failed": 0, "skippedSlim": 0,
            "exhausted": 0})

    def test_summarize_carries_outcome_states(self):
        summary = draft_repair.summarize([], [], [], [])
        self.assertEqual(summary["rewriteOutcomeStates"], {
            "accepted": 0, "failed": 0, "skippedSlim": 0,
            "exhausted": 0})


def _deadline_during_writes_handler(clock, taiwan_articles,
                                    first_intl_stories):
    """國際第 1 次寫稿回 first_intl_stories（壞稿群），第 2 次
    把時鐘推進到 deadline 後並 URLError——第 3 次 attempt 開頭
    即鎖定精簡收斂。重寫呼叫不該發生（階段 2 被跳過）。"""
    state = {"intl_writes": 0, "rewrite_calls": 0}

    def handler(kind, prompt):
        if kind == "rewrite":
            state["rewrite_calls"] += 1
            return rewrite_payload(
                [{"key": job["key"],
                  "fields": {"enSummary": "Recovered summary"}}
                 for job in prompt["jobs"]])
        if prompt["zone"] == "taiwan":
            return gemini_payload(taiwan_full(taiwan_articles))
        state["intl_writes"] += 1
        if state["intl_writes"] == 1:
            return gemini_payload(first_intl_stories)
        if state["intl_writes"] == 2:
            clock.advance(10000)
        return urllib.error.URLError("no more attempts")

    return handler, state


class SkippedSlimIntegrationTests(unittest.TestCase):
    def test_stage2_skipped_marks_skipped_slim_no_rounds_spent(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        handler, state = _deadline_during_writes_handler(
            clock, taiwan, [model_story(bad_src, enSummary="")])
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, _prompts = run_call_model_clock(
            taiwan + [bad_src], handler, clock)
        # 階段 2 整段被跳過：沒有任何重寫呼叫。
        self.assertEqual(state["rewrite_calls"], 0)
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        skipped = [e for e in events
                   if e.get("kind") == "rewrite_skipped"]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["outcome"], "skipped_slim")
        # 分流照常發生（skipped 只是重寫記帳，不擋淘汰分流）。
        eliminated = [e for e in events if e.get("kind") == "eliminated"]
        self.assertEqual(len(eliminated), 1)
        slim = result["slim"]
        self.assertEqual(slim["rewriteOutcomeStates"], {
            "accepted": 0, "failed": 0, "skippedSlim": 1,
            "exhausted": 0})
        self.assertEqual(slim["suppressedRewrites"], 1)
        self.assertTrue(slim["slimMode"])
        self.assertEqual(slim["reason"], "write_deadline")
        intl = [s for s in result["stories"]
                if s["zone"] == "international"]
        self.assertEqual(intl, [])

    def test_stage1_completes_despite_convergence(self):
        # 收斂在寫稿期就鎖定：修復階段 1（零呼叫）仍對全部稿做
        # 完——可直修的稿被救回，只有階段 2 被跳過（規格 5.H）。
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        nasa_src = candidate(
            100, "international",
            title="NASA announces new lunar program",
            description="NASA officials outlined the NASA program "
                        "schedule for the coming year in detail.")
        en_src = candidate(101, "international")
        stories = [
            model_story(nasa_src, title="NASA 新計畫公布"),
            model_story(en_src, enSummary=""),
        ]
        handler, state = _deadline_during_writes_handler(
            clock, taiwan, stories)
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, _prompts = run_call_model_clock(
            taiwan + [nasa_src, en_src], handler, clock)
        self.assertEqual(state["rewrite_calls"], 0)
        intl = [s for s in result["stories"]
                if s["zone"] == "international"]
        self.assertEqual(len(intl), 1)
        self.assertIn("美國太空總署", intl[0]["title"])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        direct = [e for e in events if e.get("kind") == "direct_fix"]
        self.assertEqual(
            [e["outcome"] for e in direct], ["accepted"])
        self.assertEqual(
            result["slim"]["rewriteOutcomeStates"]["skippedSlim"], 1)

    def test_normal_rewrite_accepted_counts_accepted(self):
        # 無收斂的常態：在途／正常重寫被收下 → 四態記 accepted，
        # 輪次照計（rewrite_call 事件存在）。
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        state = {"intl_writes": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                return rewrite_payload(
                    [{"key": job["key"],
                      "fields": {"enSummary": "Recovered summary"}}
                     for job in prompt["jobs"]])
            if prompt["zone"] == "taiwan":
                return gemini_payload(taiwan_full(taiwan))
            state["intl_writes"] += 1
            if state["intl_writes"] == 1:
                return gemini_payload(
                    [model_story(bad_src, enSummary="")])
            return urllib.error.URLError("no more attempts")

        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, _prompts = run_call_model_clock(
            taiwan + [bad_src], handler, clock)
        intl = [s for s in result["stories"]
                if s["zone"] == "international"]
        self.assertEqual(len(intl), 1)
        self.assertEqual(
            result["slim"]["rewriteOutcomeStates"]["accepted"], 1)
        self.assertFalse(result["slim"]["converged"])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        self.assertEqual(
            len([e for e in events if e.get("kind") == "rewrite_call"]),
            1)

    def test_two_failed_rounds_count_exhausted(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        state = {"intl_writes": 0, "rewrite_calls": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                state["rewrite_calls"] += 1
                return rewrite_payload(
                    [{"key": job["key"],
                      "fields": {"enSummary": "   "}}
                     for job in prompt["jobs"]])
            if prompt["zone"] == "taiwan":
                return gemini_payload(taiwan_full(taiwan))
            state["intl_writes"] += 1
            if state["intl_writes"] == 1:
                return gemini_payload(
                    [model_story(bad_src, enSummary="")])
            return urllib.error.URLError("no more attempts")

        result, _prompts = run_call_model_clock(
            taiwan + [bad_src], handler, clock)
        self.assertEqual(state["rewrite_calls"], 2)  # 兩輪、無第 3 輪
        self.assertEqual(
            result["slim"]["rewriteOutcomeStates"], {
                "accepted": 0, "failed": 0, "skippedSlim": 0,
                "exhausted": 1})


# ── 步驟 3：無進展停止計數器（規格 5.C）──

class NoProgressStopTests(unittest.TestCase):
    def _run(self, tw_script, intl_script, extra_env=None):
        """script：逐 attempt 的回應清單，元素為 stories 清單
        （呼叫成功）或 Exception（呼叫失敗）；超出長度後重複
        最後一項。回傳 (result, 各區寫稿呼叫次數)。"""
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        intl = [candidate(100 + i, "international") for i in range(7)]
        counts = {"taiwan": 0, "international": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                return rewrite_payload([])
            zone = prompt["zone"]
            counts[zone] += 1
            script = tw_script if zone == "taiwan" else intl_script
            item = script[min(counts[zone] - 1, len(script) - 1)]
            if isinstance(item, Exception):
                return item
            return gemini_payload(item)

        result, _prompts = run_call_model_clock(
            taiwan + intl, handler, clock, extra_env=extra_env)
        return result, counts, taiwan, intl

    def test_two_consecutive_zero_gain_stops_zone(self):
        intl_c = [candidate(100 + i, "international") for i in range(7)]
        result, counts, _tw, _i = self._run(
            [[model_story(a) for a in
              [candidate(i, "taiwan") for i in range(7)]]],
            [[model_story(intl_c[0])],        # attempt 1：+1
             [model_story(intl_c[0])],        # attempt 2：重複，+0
             [],                               # attempt 3：+0 → 停
             urllib.error.URLError("x")])
        self.assertEqual(counts["international"], 3)
        stories = [s for s in result["stories"]
                   if s["zone"] == "international"]
        self.assertEqual(len(stories), 1)
        state = result["slim"]["noProgress"]["international"]
        self.assertTrue(state["triggered"])
        self.assertEqual(state["stoppedAtAttempt"], 3)
        self.assertEqual(state["finalStreak"], 2)

    def test_call_failure_neither_counts_nor_resets(self):
        result, counts, _tw, _intl = self._run(
            [[model_story(a) for a in
              [candidate(i, "taiwan") for i in range(7)]]],
            [[],
             urllib.error.URLError("boom"),   # 失敗：不累加不歸零
             [],
             urllib.error.URLError("x")])
        self.assertEqual(counts["international"], 3)
        state = result["slim"]["noProgress"]["international"]
        self.assertTrue(state["triggered"])
        self.assertEqual(state["finalStreak"], 2)

    def test_gain_resets_streak(self):
        intl_c = [candidate(100 + i, "international") for i in range(7)]
        result, counts, _tw, _i = self._run(
            [[model_story(a) for a in
              [candidate(i, "taiwan") for i in range(7)]]],
            [[],
             [model_story(intl_c[0])],        # +1 → 歸零
             [],
             [],                               # 連續兩次 0 → 停
             urllib.error.URLError("x")])
        self.assertEqual(counts["international"], 4)
        state = result["slim"]["noProgress"]["international"]
        self.assertTrue(state["triggered"])
        self.assertEqual(state["stoppedAtAttempt"], 4)

    def test_zones_are_independent(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        intl = [candidate(100 + i, "international") for i in range(7)]
        result, counts, _t, _i = self._run(
            [[model_story(a) for a in taiwan[:3]],
             [model_story(taiwan[0])],
             []],
            [[model_story(a) for a in intl]])
        self.assertEqual(counts["taiwan"], 3)       # 台灣被停
        self.assertEqual(counts["international"], 1)  # 國際一次寫滿
        tw = [s for s in result["stories"] if s["zone"] == "taiwan"]
        intl_stories = [s for s in result["stories"]
                        if s["zone"] == "international"]
        self.assertEqual(len(tw), 3)
        self.assertEqual(len(intl_stories), 7)
        progress = result["slim"]["noProgress"]
        self.assertTrue(progress["taiwan"]["triggered"])
        self.assertFalse(progress["international"]["triggered"])

    def test_switch_off_disables_counter(self):
        intl_c = [candidate(100 + i, "international") for i in range(7)]
        result, counts, _tw, _i = self._run(
            [[model_story(a) for a in
              [candidate(i, "taiwan") for i in range(7)]]],
            [[model_story(intl_c[0])],
             [model_story(intl_c[0])],
             [],
             urllib.error.URLError("x")],
            extra_env={"TRANSBRIEF_SLIM_MODE": "off"})
        # 關閉時不早停：attempts 燒滿 8 次（之後全是失敗回應）。
        self.assertEqual(counts["international"], 8)
        self.assertEqual(result["slim"]["noProgress"], {})


# ── 三方 code review 修正批次（F1／F3／F4／F5／F6／F10／F11／F12）──

class SlimSwitchParityTests(unittest.TestCase):
    """F1：update_news 與 prepare_edition 的開關語意必須一致
    ——值（strip+lower）在 {off,0,false,no} → 關閉，其餘（含
    未設定、空字串）→ 開啟。"""

    OFF_VALUES = ["off", "0", "false", "no", "OFF", " False ", "No"]
    ON_VALUES = [None, "", "on", "yes", "1", "true"]

    def _check(self, value, expected):
        env = {} if value is None else {"TRANSBRIEF_SLIM_MODE": value}
        with mock.patch.dict(os.environ, env, clear=False):
            if value is None:
                os.environ.pop("TRANSBRIEF_SLIM_MODE", None)
            self.assertEqual(un._slim_enabled(), expected,
                             f"update_news value={value!r}")
            self.assertEqual(prep._slim_enabled(), expected,
                             f"prepare_edition value={value!r}")

    def test_off_values_close_both(self):
        for value in self.OFF_VALUES:
            self._check(value, False)

    def test_on_values_open_both(self):
        for value in self.ON_VALUES:
            self._check(value, True)


class SlimBudgetClampTests(unittest.TestCase):
    """F11：W 設定只允許收緊——大於 720 夾回 720。"""

    def _budget(self, raw):
        env = {} if raw is None else {
            "TRANSBRIEF_SLIM_WRITE_BUDGET_SECONDS": raw}
        with mock.patch.dict(os.environ, env, clear=False):
            if raw is None:
                os.environ.pop(
                    "TRANSBRIEF_SLIM_WRITE_BUDGET_SECONDS", None)
            return un._slim_write_budget_seconds()

    def test_above_cap_clamped_to_720(self):
        self.assertEqual(self._budget("99999"), 720)
        self.assertEqual(self._budget("721"), 720)

    def test_below_cap_passes_through(self):
        self.assertEqual(self._budget("300"), 300)
        self.assertEqual(self._budget("720"), 720)

    def test_invalid_or_unset_defaults_720(self):
        self.assertEqual(self._budget(None), 720)
        self.assertEqual(self._budget("abc"), 720)
        self.assertEqual(self._budget("0"), 720)
        self.assertEqual(self._budget("-5"), 720)


class RewriteOutcomeStatesFixTests(unittest.TestCase):
    """F6／F10：rewrite_exhausted 獨立 kind 的記帳與 round 型別
    防呆。"""

    def states(self, events):
        return draft_repair.rewrite_outcome_states(events)

    def test_exhausted_kind_counts_exhausted(self):
        events = [{"kind": "rewrite_exhausted", "cluster": "c1",
                   "outcome": "exhausted", "round": 2}]
        self.assertEqual(self.states(events), {
            "accepted": 0, "failed": 0, "skippedSlim": 0,
            "exhausted": 1})

    def test_exhausted_kind_not_in_summarize_attempted(self):
        # summarize 的 rewrite_outcome 母體不得含 rewrite_exhausted
        # （否則 rewriteStories／平均輪次被沒嘗試過的故事污染）。
        events = [{"kind": "rewrite_exhausted", "cluster": "c1",
                   "outcome": "exhausted", "round": 2,
                   "signatureBefore": "s", "signatureAfter": None}]
        summary = draft_repair.summarize(events, [], [], [])
        self.assertEqual(summary["rewriteStories"], 0)
        self.assertEqual(summary["rewriteOutcomeStates"]["exhausted"], 1)

    def test_round_safe_conversion(self):
        # round 是壞字串／None → 不拋錯、退 0（不誤判 exhausted）
        for bad_round in ("abc", None, {"x": 1}):
            events = [{"kind": "rewrite_outcome", "cluster": "c1",
                       "outcome": "failed", "round": bad_round}]
            states = self.states(events)
            self.assertEqual(states["failed"], 1, f"round={bad_round!r}")
            self.assertEqual(states["exhausted"], 0)
        # round 是數字字串 → 正常轉型、可判 exhausted
        events = [{"kind": "rewrite_outcome", "cluster": "c1",
                   "outcome": "failed", "round": "2"}]
        self.assertEqual(self.states(events)["exhausted"], 1)


class SuppressionLastRoundTests(unittest.TestCase):
    """F3／F5：最後一輪的重寫呼叫被收斂整個壓掉（attempts=0）
    時——rounds_exit 必須記 deadline、被跳過的稿記
    skipped_slim、不扣合批預算、不寫 rewrite_call 事件。
    _call_draft_rewrite 以替身模擬其入口收斂契約（check 鎖定
    ＋note_suppressed_call＋回 ({}, 0, False)）。"""

    def test_last_round_suppression_records_skipped_slim(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        state = {"intl_writes": 0, "rewrite_calls": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                raise AssertionError("transport 不應被呼叫（已替身）")
            if prompt["zone"] == "taiwan":
                return gemini_payload(taiwan_full(taiwan))
            state["intl_writes"] += 1
            if state["intl_writes"] == 1:
                return gemini_payload(
                    [model_story(bad_src, enSummary="")])
            return urllib.error.URLError("no more attempts")

        def fake_rewrite(zone, jobs, today, deadline_obj=None,
                         slim_zone=None):
            state["rewrite_calls"] += 1
            if state["rewrite_calls"] == 1:
                # 第 1 輪：呼叫成功、修正值空白 → 重驗失敗。
                return ({jobs[0]["key"]: {"enSummary": "   "}},
                        1, True)
            # 第 2 輪（最後一輪）：入口檢查時已收斂 → 整個壓掉。
            clock.advance(10000)
            self.assertTrue(deadline_obj.check(zone, "repair"))
            deadline_obj.note_suppressed_call()
            return {}, 0, False

        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        with mock.patch.object(un, "_call_draft_rewrite", fake_rewrite):
            result, _prompts = run_call_model_clock(
                taiwan + [bad_src],
                lambda kind, prompt: handler(kind, prompt), clock)
        self.assertEqual(state["rewrite_calls"], 2)
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        skipped = [e for e in events
                   if e.get("kind") == "rewrite_skipped"]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["outcome"], "skipped_slim")
        # F5：被壓掉的那輪沒有 rewrite_call 事件（只有第 1 輪）。
        rewrite_calls = [e for e in events
                         if e.get("kind") == "rewrite_call"]
        self.assertEqual(len(rewrite_calls), 1)
        self.assertEqual(rewrite_calls[0]["round"], 1)
        slim = result["slim"]
        self.assertEqual(slim["rewriteOutcomeStates"], {
            "accepted": 0, "failed": 0, "skippedSlim": 1,
            "exhausted": 0})
        self.assertGreaterEqual(slim["suppressedCalls"], 1)
        self.assertEqual(slim["suppressedRewrites"], 1)
        self.assertTrue(slim["slimMode"])
        intl = [s for s in result["stories"]
                if s["zone"] == "international"]
        self.assertEqual(intl, [])


def _burn_two_rounds_handler(taiwan, bad_src):
    """國際壞稿寫入 1 次，之後寫入全失敗；重寫兩輪都回空白
    修正（兩輪燒完）。回傳 (handler, state)。"""
    state = {"intl_writes": 0, "rewrite_calls": 0}

    def handler(kind, prompt):
        if kind == "rewrite":
            state["rewrite_calls"] += 1
            return rewrite_payload(
                [{"key": job["key"],
                  "fields": {"enSummary": "   "}}
                 for job in prompt["jobs"]])
        if prompt["zone"] == "taiwan":
            return gemini_payload(taiwan_full(taiwan))
        state["intl_writes"] += 1
        if state["intl_writes"] == 1:
            return gemini_payload(
                [model_story(bad_src, enSummary="")])
        return urllib.error.URLError("no more attempts")

    return handler, state


class ExhaustedPoolAtDeadlineTests(unittest.TestCase):
    """F4／F6 跨 run 場景：同版重跑沿用持久化 ledger，壞稿的
    輪次在上一 run 已用盡；本 run 修復階段一到點，pool 裡的
    它必須記 exhausted（不是 skipped_slim）、不計
    suppressedRewrites；開關關閉時 exhausted 事件仍須用獨立
    kind、不得寄生 rewrite_outcome。"""

    def _run1_burn_rounds(self, env):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        handler, state = _burn_two_rounds_handler(taiwan, bad_src)
        result, _ = run_call_model_clock(
            taiwan + [bad_src], handler, clock, extra_env=env)
        self.assertEqual(state["rewrite_calls"], 2)
        self.assertEqual(
            result["slim"]["rewriteOutcomeStates"]["exhausted"], 1)
        return taiwan, bad_src

    def test_exhausted_entry_not_recorded_skipped_slim(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"TRANSBRIEF_AUDIT_DIR": tmp,
                   "GITHUB_RUN_ID": "f4-run"}
            taiwan, bad_src = self._run1_burn_rounds(env)
            clock = FakeClock()
            handler, _state = _deadline_during_writes_handler(
                clock, taiwan, [model_story(bad_src, enSummary="")])
            events_mark = len(un.DRAFT_REPAIR_EVENTS)
            result, _ = run_call_model_clock(
                taiwan + [bad_src], handler, clock, extra_env=env)
            events = un.DRAFT_REPAIR_EVENTS[events_mark:]
            exhausted = [e for e in events
                         if e.get("kind") == "rewrite_exhausted"]
            skipped = [e for e in events
                       if e.get("kind") == "rewrite_skipped"]
            self.assertEqual(len(exhausted), 1)
            self.assertEqual(len(skipped), 0)
            states = draft_repair.rewrite_outcome_states(events)
            self.assertEqual(states["exhausted"], 1)
            self.assertEqual(states["skippedSlim"], 0)
            self.assertEqual(result["slim"]["suppressedRewrites"], 0)

    def test_switch_off_exhausted_event_uses_own_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"TRANSBRIEF_AUDIT_DIR": tmp,
                   "GITHUB_RUN_ID": "f6-run"}
            taiwan, bad_src = self._run1_burn_rounds(env)
            clock = FakeClock()
            handler, _state = _burn_two_rounds_handler(taiwan, bad_src)
            events_mark = len(un.DRAFT_REPAIR_EVENTS)
            off_env = dict(env, TRANSBRIEF_SLIM_MODE="off")
            result, _ = run_call_model_clock(
                taiwan + [bad_src], handler, clock, extra_env=off_env)
            events = un.DRAFT_REPAIR_EVENTS[events_mark:]
            exhausted = [e for e in events
                         if e.get("kind") == "rewrite_exhausted"]
            self.assertEqual(len(exhausted), 1)
            parasitic = [e for e in events
                         if e.get("kind") == "rewrite_outcome"
                         and e.get("outcome") == "exhausted"]
            self.assertEqual(parasitic, [])
            states = draft_repair.rewrite_outcome_states(events)
            self.assertEqual(states["exhausted"], 1)
            self.assertFalse(result["slim"]["enabled"])


class ZoneCountsFreshnessTests(unittest.TestCase):
    """F12：收斂觸發快照的 zoneCounts 必須含修復期間的進度
    （每輪開頭同步），不是 repair_phase 開頭的舊值。"""

    def test_trigger_snapshot_counts_repair_progress(self):
        clock = FakeClock()
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src_a = candidate(100, "international")
        src_b = candidate(101, "international")
        state = {"intl_writes": 0}

        def handler(kind, prompt):
            if kind == "rewrite":
                # 第 1 輪重寫：A 修好、B 回空白；呼叫中把時鐘
                # 推過國際 deadline（下一輪開頭才鎖定收斂）。
                clock.advance(10000)
                fixes = []
                for job in prompt["jobs"]:
                    if job["key"].endswith("#100"):
                        fixes.append({"key": job["key"], "fields": {
                            "enSummary": "Recovered summary"}})
                    else:
                        fixes.append({"key": job["key"], "fields": {
                            "enSummary": "   "}})
                return rewrite_payload(fixes)
            if prompt["zone"] == "taiwan":
                return gemini_payload(taiwan_full(taiwan))
            state["intl_writes"] += 1
            if state["intl_writes"] == 1:
                return gemini_payload([
                    model_story(src_a, enSummary=""),
                    model_story(src_b, enSummary="")])
            return urllib.error.URLError("no more attempts")

        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, _ = run_call_model_clock(
            taiwan + [src_a, src_b], handler, clock)
        slim = result["slim"]
        self.assertTrue(slim["converged"])
        # A 已在修復第 1 輪被收下（collected 0→1），第 2 輪開
        # 頭同步後觸發的快照必須是 1，不是修復開頭的 0。
        self.assertEqual(
            slim["zoneCountsAtTrigger"]["international"], 1)
        self.assertEqual(
            slim["rewriteOutcomeStates"]["accepted"], 1)
        # B 在第 2 輪被收斂跳過（事件層可稽；四態以 cluster
        # 計，A/B 同 cluster 時優先序 accepted＞skipped_slim，
        # 故 states 的 skippedSlim 不另計——既有口徑）。
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        self.assertEqual(
            len([e for e in events
                 if e.get("kind") == "rewrite_skipped"]), 1)


if __name__ == "__main__":
    unittest.main()
