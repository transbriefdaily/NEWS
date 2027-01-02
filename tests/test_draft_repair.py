"""第 5 步・帶錯重寫測試（定案版設計三/四）。

單位測試 draft_repair 純邏輯；整合測試以 mock 跑 call_model，
驗收對應 ChatGPT 10 案例中的 2／3／4／8／10：
- 案例 2：同故事連續兩次同類錯誤 → 第 2 輪失敗後淘汰、無第 3 輪。
- 案例 3：同故事多來源 → 重寫計數不被換 source 重置。
- 案例 4：impact 找不到證據 → 程式降級誠實 none、零重寫呼叫。
- 案例 8：重大事實錯誤（譯名＋數字矛盾）→ 不重寫、淘汰進稽核
  區，缺額由合格備選頂上。
- 案例 10：同版重跑 → 快取命中、不重複付費呼叫。
全部 mock，不真呼叫 Gemini、不碰網路。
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
import fact_gate  # noqa: E402
import redesign_rules  # noqa: E402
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


# Mens 型厚錨點（比照 state_dept media note）：標題＋摘要遠超
# 第 7 步程式降級門檻（fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS）。
THICK_DESCRIPTION = (
    "The Department of State announced the appointment on Monday. "
    "The new director will lead the policy planning staff, "
    "coordinating long-range strategy reviews across regional "
    "bureaus and representing the department in interagency "
    "meetings. The announcement noted the director's prior service "
    "in two administrations and academic work on alliance "
    "management, and said the appointment takes effect at the end "
    "of the month following a transition period with the acting "
    "director, who will remain as deputy.")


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


def run_call_model(articles, handler, extra_env=None):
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
        mock.patch.object(un, "DISCOVERED_MODELS", ["model-a", "model-b"]),
        mock.patch.object(un.urllib.request, "urlopen", side_effect=fake_urlopen),
        mock.patch.object(un.time, "sleep", return_value=None),
    ):
        result = un.call_model(articles, TODAY)
    return result, prompts


def taiwan_full(articles):
    return [model_story(a) for a in articles if un._derived_zone(a) == "taiwan"]


def make_handler(taiwan_articles, intl_first_response, rewrite_fix):
    """台灣區第一次就回滿 7 則；國際區第一次回 intl_first_response
    （stories 清單），之後的寫稿呼叫一律 URLError 提早結束嘗試；
    重寫呼叫依 rewrite_fix(job) 產生 fixes。"""
    state = {"intl_writes": 0}

    def handler(kind, prompt):
        if kind == "rewrite":
            fixes = []
            for job in prompt["jobs"]:
                fields = rewrite_fix(job)
                if fields is not None:
                    fixes.append({"key": job["key"], "fields": fields})
            return rewrite_payload(fixes)
        if prompt["zone"] == "taiwan":
            return gemini_payload(taiwan_full(taiwan_articles))
        state["intl_writes"] += 1
        if state["intl_writes"] == 1:
            return gemini_payload(intl_first_response)
        return urllib.error.URLError("no more attempts")

    return handler


def zone_stories(result, zone):
    return [s for s in result["stories"] if s["zone"] == zone]


# ── 單位測試：分類與欄位 ──

class RoutingTests(unittest.TestCase):
    def test_fact_number_eliminates_to_quarantine(self):
        detail = {"code": "FACT_NUMBER", "field": "zh", "subkind": "fact"}
        self.assertEqual(draft_repair.repair_route(detail), "eliminate")
        self.assertEqual(draft_repair.elimination_route(detail), "quarantine")
        self.assertEqual(draft_repair.allowed_rewrite_fields(detail), [])

    def test_fact_term_direct_fix_only(self):
        detail = {"code": "FACT_TERM", "field": "zh", "subkind": "fact"}
        self.assertEqual(draft_repair.repair_route(detail), "direct_fix")
        self.assertEqual(draft_repair.allowed_rewrite_fields(detail), [])
        self.assertEqual(draft_repair.elimination_route(detail), "quarantine")

    def test_evidence_goes_program_not_rewrite(self):
        detail = {"code": "EVIDENCE", "field": "impact", "subkind": "impact"}
        self.assertEqual(draft_repair.repair_route(detail), "impact_program")
        self.assertEqual(draft_repair.allowed_rewrite_fields(detail), [])
        self.assertEqual(draft_repair.elimination_route(detail), "followup")

    def test_form_fields_rewriteable_impact_never(self):
        for code, field in (("ZH_FIELD", "summary"), ("EN_FIELD", "enSummary"),
                            ("MODEL_FORMAT", "taiwanScore")):
            subkind = "score" if code == "MODEL_FORMAT" else "empty"
            detail = {"code": code, "field": field, "subkind": subkind}
            self.assertEqual(draft_repair.allowed_rewrite_fields(detail),
                             [field])
        identity = {"code": "MODEL_FORMAT", "field": "sourceId",
                    "subkind": "identity"}
        self.assertEqual(draft_repair.repair_route(identity), "eliminate")
        self.assertEqual(draft_repair.elimination_route(identity), "quarantine")

    def test_signature_includes_fact_types(self):
        detail = {"code": "FACT_TERM", "field": "title",
                  "factFindings": [{"type": "FACT_TERM"},
                                   {"type": "FACT_NUMBER"}]}
        self.assertEqual(draft_repair.error_signature(detail),
                         "FACT_TERM|title|FACT_NUMBER,FACT_TERM")


class FeedbackTests(unittest.TestCase):
    def test_four_parts_with_source_evidence(self):
        src = candidate(100, "international",
                        title="Fed holds rates steady",
                        description="The Fed kept rates at 4.5 percent.")
        item = model_story(src, enSummary="")
        detail = {"code": "EN_FIELD", "field": "enSummary",
                  "subkind": "empty", "detail": "欄位 enSummary 空白"}
        feedback = draft_repair.build_error_feedback(detail, item, src)
        for part in ("type", "position", "sourceEvidence", "allowedScope"):
            self.assertTrue(feedback[part], part)
        self.assertIn("Fed holds rates steady", feedback["sourceEvidence"])
        self.assertIn("enSummary", feedback["allowedScope"])
        self.assertIn("impact", feedback["allowedScope"])
        self.assertNotIn("太空泛", feedback["text"])


class TermFixTests(unittest.TestCase):
    def test_wrong_zh_and_latin_fixed(self):
        src_text = "Anand speaks\nNASA launches a rocket"
        item = {"title": "安南與NASA共同宣布",
                "summary": "安南表示支持",
                "zhContent": "內文提到NASA計畫。"}
        fixed, changed = draft_repair.apply_term_fixes(item, src_text)
        self.assertTrue(changed)
        self.assertIn("阿南德", fixed["title"])
        self.assertIn("美國太空總署", fixed["title"])
        self.assertNotIn("安南", fixed["summary"])
        self.assertEqual(item["title"], "安南與NASA共同宣布")  # 原稿不動

    def test_no_source_hit_no_change(self):
        item = {"title": "安南宣布計畫", "summary": "摘要", "zhContent": "內文"}
        fixed, changed = draft_repair.apply_term_fixes(
            item, "Someone else speaks\nNothing relevant")
        self.assertFalse(changed)
        self.assertEqual(fixed["title"], "安南宣布計畫")


class DowngradeTests(unittest.TestCase):
    def test_downgrade_text_states_evidence_limit_not_no_impact(self):
        # V4：降級文字只能陳述證據限制（未能評估），不得斷言
        # 「無直接影響」這類事實結論；且降級稿計入未證明上限。
        self.assertIn("未能評估", draft_repair.DOWNGRADE_IMPACT_ZH)
        self.assertIn("cannot be assessed", draft_repair.DOWNGRADE_IMPACT_EN)
        self.assertNotIn("無直接影響", draft_repair.DOWNGRADE_IMPACT_ZH)
        self.assertNotIn("no clear impact", draft_repair.DOWNGRADE_IMPACT_EN)
        src = candidate(100, "international")
        item = model_story(src, impact={
            "kind": "direct", "relevant": True,
            "zh": "將影響全球市場", "en": "May affect global markets"})
        downgraded = draft_repair.downgrade_impact_to_none(item)
        story = {
            "sourceId": src["sourceId"], "region": src["region"],
            "zone": "international", "impact": downgraded["impact"],
            "taiwanScore": downgraded["taiwanScore"],
        }
        self.assertEqual(redesign_rules.impact_state(story), "none")
        self.assertEqual(
            redesign_rules.count_unproven_international([story]), 1)

    def test_downgrade_passes_both_impact_validators(self):
        src = candidate(100, "international")
        item = model_story(src, impact={
            "kind": "direct", "relevant": True,
            "zh": "將影響全球市場", "en": "May affect global markets"})
        downgraded = draft_repair.downgrade_impact_to_none(item)
        self.assertEqual(downgraded["impact"]["kind"], "none")
        self.assertEqual(downgraded["taiwanScore"], 0)
        self.assertTrue(un._impact_is_valid(downgraded["impact"],
                                            "international"))
        story = {
            "sourceId": src["sourceId"], "region": src["region"],
            "zone": "international", "impact": downgraded["impact"],
            "taiwanScore": 0,
        }
        self.assertTrue(redesign_rules.impact_is_valid(story))
        self.assertEqual(redesign_rules.impact_state(story), "none")
        self.assertEqual(item["impact"]["kind"], "direct")  # 原稿不動


class LedgerTests(unittest.TestCase):
    def test_cross_source_same_event_shares_cluster(self):
        # 案例 3（單位層）：同事件換來源 → 同 cluster、計次連續。
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        src_a = candidate(100, "international",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of goods.")
        src_b = candidate(101, "international",
                          url="https://example.com/other",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of goods.")
        cluster_a = ledger.cluster_for(src_a)
        cluster_b = ledger.cluster_for(src_b)
        self.assertEqual(cluster_a, cluster_b)
        ledger.note_round(cluster_a)
        self.assertEqual(ledger.rounds_used(cluster_b), 1)

    def test_different_event_different_cluster(self):
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        src_a = candidate(100, "international",
                          title="Harbor festival opens downtown",
                          description="Crowds gathered at the harbor.")
        src_b = candidate(101, "international",
                          title="Central bank cuts rates sharply",
                          description="The bank cut rates by 2 points.")
        self.assertNotEqual(ledger.cluster_for(src_a),
                            ledger.cluster_for(src_b))

    def test_cache_and_budget(self):
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        ledger.cache_put("c1", "EN_FIELD|enSummary|", {"enSummary": "Fixed"})
        self.assertEqual(ledger.cache_get("c1", "EN_FIELD|enSummary|"),
                         {"enSummary": "Fixed"})
        self.assertIsNone(ledger.cache_get("c1", "ZH_FIELD|title|"))
        self.assertIsNone(ledger.cache_get("c2", "EN_FIELD|enSummary|"))
        self.assertEqual(ledger.budget_left(),
                         draft_repair.REWRITE_MAX_BATCH_CALLS_PER_EDITION)
        ledger.note_batch_call()
        self.assertEqual(ledger.budget_left(),
                         draft_repair.REWRITE_MAX_BATCH_CALLS_PER_EDITION - 1)

    def test_persistence_roundtrip_only_with_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {"TRANSBRIEF_AUDIT_DIR": tmp}
            with mock.patch.dict(os.environ, env):
                first = draft_repair.RewriteLedger(TODAY, "local")
                first.bind_persistence(root)
                first.note_round("c1")
                first.cache_put("c1", "sig", {"enSummary": "Fixed"})
                first.note_batch_call()
                first.save()
                second = draft_repair.RewriteLedger(TODAY, "local")
                second.bind_persistence(root)
                self.assertEqual(second.rounds_used("c1"), 1)
                self.assertEqual(second.cache_get("c1", "sig"),
                                 {"enSummary": "Fixed"})
                self.assertEqual(second.batch_calls, 1)
                other_run = draft_repair.RewriteLedger(TODAY, "run-999")
                other_run.bind_persistence(root)
                self.assertEqual(other_run.rounds_used("c1"), 0)

    def test_audit_root_default_outside_repo(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TRANSBRIEF_AUDIT_DIR", None)
            root = draft_repair.audit_root()
        self.assertNotIn("transbrief-foundation", str(root))


class StorageTests(unittest.TestCase):
    def test_quarantine_snapshot_structure_no_full_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_body = "這是草稿全文不應出現的長段落" * 30
            item = {"title": "阿南德宣布計畫", "zhContent": secret_body}
            detail = {"code": "FACT_NUMBER", "field": "zh",
                      "subkind": "fact",
                      "detail": "數字對不上：草稿「500億」在來源找不到對應",
                      "factFindings": [{
                          "type": "FACT_NUMBER", "field": "zh",
                          "detail": "數字對不上：草稿「500億」在來源找不到對應",
                          "blocking": True}]}
            rel = draft_repair.write_quarantine_snapshot(
                root, run_id="r1", run_attempt="1", story_id="u:abc",
                cluster="u:abc", draft_id="intl_src100:100", attempt=1,
                model="model-a", detail=detail, item=item)
            path = root / rel
            self.assertTrue(path.exists())
            self.assertIn("quarantine", rel)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["kind"], "audit_quarantine")
            for key in ("runId", "storyId", "draftId", "attempt", "model",
                        "promptVersion", "validatorVersion", "reasonCode",
                        "timestamp", "errorFragments"):
                self.assertIn(key, payload)
            self.assertNotIn(secret_body, path.read_text(encoding="utf-8"))
            self.assertLessEqual(
                len(payload["errorFragments"][0]["excerpt"]),
                draft_repair.FRAGMENT_MAX_CHARS)

    def test_followup_entry_separate_location_and_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = candidate(100, "international")
            item = model_story(src)
            detail = {"code": "EVIDENCE", "field": "impact",
                      "subkind": "impact"}
            rel = draft_repair.write_followup_entry(
                root, run_id="r1", story_id="u:abc", cluster="u:abc",
                src=src, item=item, detail=detail)
            payload = json.loads((root / rel).read_text(encoding="utf-8"))
            self.assertIn("followup", rel)
            self.assertEqual(payload["kind"], "followup_pending")
            self.assertFalse((root / "quarantine").exists())


class SummarizeTests(unittest.TestCase):
    def test_categories_repeat_rate_and_averages(self):
        events = [
            {"kind": "rewrite_outcome", "cluster": "c1",
             "signatureBefore": "EN_FIELD|enSummary|",
             "signatureAfter": "EN_FIELD|enSummary|", "cached": False},
            {"kind": "rewrite_outcome", "cluster": "c2",
             "signatureBefore": "ZH_FIELD|title|",
             "signatureAfter": "accepted", "cached": False},
            {"kind": "rewrite_call", "zone": "international",
             "jobs": 2, "round": 1, "actualModelCalls": 3},
            {"kind": "eliminated", "route": "quarantine", "cluster": "c1"},
        ]
        rejections = [
            {"reasonCode": "EN_FIELD", "sourceId": "s1", "titleZh": "甲"},
            {"reasonCode": "FACT_TERM", "sourceId": "s2", "titleZh": "乙"},
            {"reasonCode": "FACT_SOURCE_MISSING", "sourceId": "s3",
             "titleZh": "丙"},
        ]
        findings = [{"mode": "gate", "blocking": False, "type": "FACT_STATE"},
                    {"mode": "gate", "blocking": True, "type": "FACT_TERM"}]
        eliminations = [{"reasonCode": "SRC_OVER"}, {"reasonCode": "X"}]
        summary = draft_repair.summarize(events, rejections, findings,
                                         eliminations)
        self.assertEqual(summary["byReasonCode"]["EN_FIELD"], 1)
        self.assertEqual(summary["bySourceCategory"]["來源資料"], 1)
        self.assertEqual(summary["bySourceCategory"]["驗證器"], 1)
        self.assertEqual(summary["bySourceCategory"]["組版"], 1)
        self.assertEqual(summary["bySourceCategory"]["模型"], 2)
        self.assertEqual(summary["repeatErrorRate"], 0.5)
        self.assertEqual(summary["repeatErrorNumerator"], 1)
        self.assertEqual(summary["repeatErrorDenominator"], 2)
        self.assertEqual(summary["avgRewriteRoundsPerStory"], 1.0)
        self.assertEqual(summary["rewriteBatchCalls"], 1)
        self.assertEqual(summary["rewriteActualModelCalls"], 3)
        self.assertEqual(summary["eliminated"]["quarantine"], 1)

    def test_systemic_signature_marks_not_reattributes(self):
        # stats-v2（V6）：系統性簽名只標記、不覆蓋原始分類——
        # 同簽名 ≥3 故事仍計「模型」，另列 systemicSignatures
        # 帶 storyCount 與 systemic 旗標。
        events = [
            {"kind": "eliminated", "route": "record_only", "cluster": c,
             "signature": "ZH_FIELD|enSummary|", "sourceId": c}
            for c in ("c1", "c2", "c3")
        ]
        rejections = [{"reasonCode": "ZH_FIELD", "sourceId": s,
                       "titleZh": s} for s in ("a", "b", "c")]
        summary = draft_repair.summarize(events, rejections, [], [])
        self.assertEqual(summary["countingRules"], "draft-repair-stats-v2")
        self.assertEqual(summary["bySourceCategory"]["提示詞"], 0)
        self.assertEqual(summary["bySourceCategory"]["模型"], 3)
        self.assertEqual(summary["systemicSignatures"], [{
            "signature": "ZH_FIELD|enSummary|",
            "storyCount": 3, "systemic": True}])

    def test_repeat_rate_numerator_denominator_fields(self):
        # stats-v2（V6）：分子分母以 cluster 計並分開存；分母 0
        # 時 rate 為 None（不再假裝 0）。
        summary = draft_repair.summarize([], [], [], [])
        self.assertIsNone(summary["repeatErrorRate"])
        self.assertEqual(summary["repeatErrorNumerator"], 0)
        self.assertEqual(summary["repeatErrorDenominator"], 0)
        self.assertEqual(summary["rewriteActualModelCalls"], 0)


# ── 整合測試：驗收案例 ──

class Case2TwoRoundsThenEliminateTests(unittest.TestCase):
    def test_same_error_twice_eliminated_no_third_call(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        bad_src = candidate(100, "international")
        bad_story = model_story(bad_src, enSummary="")
        handler = make_handler(
            taiwan, [bad_story],
            rewrite_fix=lambda job: {"enSummary": "   "})
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, prompts = run_call_model(taiwan + [bad_src], handler)
        rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
        # 兩輪合批呼叫（每輪 1 次），沒有第 3 輪。
        self.assertEqual(len(rewrite_prompts), 2)
        self.assertEqual(zone_stories(result, "international"), [])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        outcomes = [e for e in events if e.get("kind") == "rewrite_outcome"]
        self.assertEqual(len(outcomes), 2)
        eliminated = [e for e in events if e.get("kind") == "eliminated"]
        self.assertEqual(len(eliminated), 1)
        self.assertEqual(eliminated[0]["route"], "record_only")


class Case3CrossSourceCountingTests(unittest.TestCase):
    def test_shared_cluster_rounds_not_reset_by_source(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src_a = candidate(100, "international",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of goods.")
        src_b = candidate(101, "international",
                          url="https://example.com/other",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of goods.")
        stories = [model_story(src_a, enSummary=""),
                   model_story(src_b, enSummary="")]
        handler = make_handler(
            taiwan, stories, rewrite_fix=lambda job: {"enSummary": ""})
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, prompts = run_call_model(taiwan + [src_a, src_b], handler)
        rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
        # 同事件兩稿同批：2 輪共 2 次合批呼叫（不是逐稿 4 次）。
        self.assertEqual(len(rewrite_prompts), 2)
        self.assertEqual(len(rewrite_prompts[0]["jobs"]), 2)
        self.assertEqual(zone_stories(result, "international"), [])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        outcomes = [e for e in events if e.get("kind") == "rewrite_outcome"]
        clusters = {e["cluster"] for e in outcomes}
        self.assertEqual(len(clusters), 1)  # 同一故事 cluster


class Case4ImpactDowngradeTests(unittest.TestCase):
    def test_no_evidence_downgraded_without_rewrite_call(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        # 第 7 步起程式降級要求錨點充足：本案例驗的是「有錨點、
        # impact 無證據 → 程式降級」，fixture 用 Mens 型厚摘要；
        # 薄錨點的行為見 ThinAnchorDowngradeTests。
        src = candidate(100, "international",
                        description=THICK_DESCRIPTION)
        vague = model_story(src, impact={
            "kind": "direct", "relevant": True,
            "zh": "將影響全球市場走向", "en": "May affect global markets"})
        handler = make_handler(
            taiwan, [vague],
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, prompts = run_call_model(taiwan + [src], handler)
        rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
        self.assertEqual(rewrite_prompts, [])  # 零重寫呼叫
        intl = zone_stories(result, "international")
        self.assertEqual(len(intl), 1)
        self.assertEqual(intl[0]["impact"]["kind"], "none")
        self.assertFalse(intl[0]["impact"]["relevant"])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        downgrades = [e for e in events
                      if e.get("kind") == "impact_downgrade"]
        self.assertEqual(len(downgrades), 1)
        self.assertEqual(downgrades[0]["outcome"], "accepted")


class ThinAnchorDowngradeTests(unittest.TestCase):
    """第 7 步・薄來源不准程式降級（部分收緊，補修落差 #2）：
    錨點（標題＋摘要）薄到登陸頁程度時，程式不代替模型判定
    無影響——不降級、稿件進待延續區；錨點充足時降級照常。
    本類只驗「薄來源＋降級」組合；厚來源內文錨定不在範圍。"""

    VAGUE_IMPACT = {
        "kind": "direct", "relevant": True,
        "zh": "將影響全球市場走向", "en": "May affect global markets"}

    def _run_one(self, src, tmp=None):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        vague = model_story(src, impact=dict(self.VAGUE_IMPACT))
        handler = make_handler(
            taiwan, [vague],
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        env = {"TRANSBRIEF_AUDIT_DIR": tmp} if tmp else None
        result, prompts = run_call_model(
            taiwan + [src], handler, extra_env=env)
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        return result, prompts, events

    def test_ukhsa_like_thin_source_not_downgraded_goes_followup(self):
        # UKHSA 型：標題＋一行短描述（錨點 77 字，實測值）。
        src = candidate(
            100, "international",
            title="UKHSA cold-health alerts winter 2026/27",
            description="Updates on latest cold health alerts.")
        with tempfile.TemporaryDirectory() as tmp:
            # W5(b)：降級函式根本不得被呼叫（impact 欄位未被
            # 改動的直接證據），不只是「呼叫了但沒成功」。
            with mock.patch.object(
                    draft_repair, "downgrade_impact_to_none",
                    wraps=draft_repair.downgrade_impact_to_none) as spy:
                result, prompts, events = self._run_one(src, tmp=tmp)
            self.assertEqual(spy.call_count, 0)
            # 不降級：沒有任何 impact_downgrade accepted。
            downgrades = [e for e in events
                          if e.get("kind") == "impact_downgrade"]
            self.assertEqual(
                [e["outcome"] for e in downgrades],
                ["skipped_thin_anchor"])
            # 稿件不進版、零重寫呼叫。
            self.assertEqual(zone_stories(result, "international"), [])
            self.assertEqual(
                [p for kind, p in prompts if kind == "rewrite"], [])
            # 分流進待延續區（followup），不進隔離稽核區。
            eliminated = [e for e in events
                          if e.get("kind") == "eliminated"]
            self.assertEqual([e["route"] for e in eliminated],
                             ["followup"])
            followup_files = list(Path(tmp).glob("followup/*.json"))
            self.assertEqual(len(followup_files), 1)
            payload = json.loads(
                followup_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["kind"], "followup_pending")
            self.assertFalse(list(Path(tmp).glob("quarantine/*.json")))

    def test_mens_like_thick_source_still_downgrades(self):
        src = candidate(100, "international",
                        description=THICK_DESCRIPTION)
        result, _prompts, events = self._run_one(src)
        downgrades = [e for e in events
                      if e.get("kind") == "impact_downgrade"]
        self.assertEqual([e["outcome"] for e in downgrades],
                         ["accepted"])
        intl = zone_stories(result, "international")
        self.assertEqual(len(intl), 1)
        self.assertEqual(intl[0]["impact"]["kind"], "none")

    def test_anchor_exactly_at_threshold_downgrades(self):
        # 錨點＝標題 13 字＋換行 1＋摘要 N 字；N=186 → 恰 200。
        src = candidate(100, "international",
                        description="x" * 186)
        self.assertEqual(
            len(draft_repair.source_text_of(src)),
            fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS)
        _result, _prompts, events = self._run_one(src)
        downgrades = [e for e in events
                      if e.get("kind") == "impact_downgrade"]
        self.assertEqual([e["outcome"] for e in downgrades],
                         ["accepted"])

    def test_anchor_one_below_threshold_skips(self):
        src = candidate(100, "international",
                        description="x" * 185)
        self.assertEqual(
            len(draft_repair.source_text_of(src)),
            fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS - 1)
        result, _prompts, events = self._run_one(src)
        downgrades = [e for e in events
                      if e.get("kind") == "impact_downgrade"]
        self.assertEqual([e["outcome"] for e in downgrades],
                         ["skipped_thin_anchor"])
        self.assertEqual(zone_stories(result, "international"), [])


class Case8FactErrorQuarantineTests(unittest.TestCase):
    def test_term_and_number_error_no_rewrite_quarantined_spare_fills(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src_bad = candidate(
            100, "international",
            title="Anand outlines new trade plan",
            # 2027-01-02 修法包：錨點補可比對證據（100 million），
            # 稿子「500億元」才是已確認矛盾（CONFLICT）；錨點無
            # 證據的型態改判證據不足，見 test_fact_gate_v2。
            description="Anand said the plan covers many goods "
                        "worth 100 million dollars.")
        bad_story = model_story(
            src_bad,
            title="安南宣布新貿易計畫",
            zhContent="將斥資500億元擴建廠房，創造就業機會。")
        src_good = candidate(101, "international")
        good_story = model_story(src_good)
        handler = make_handler(
            taiwan, [bad_story, good_story],
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + [src_bad, src_good], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
            self.assertEqual(rewrite_prompts, [])  # 事實錯誤不給重寫
            intl = zone_stories(result, "international")
            # 壞稿淘汰、合格備選頂上。
            self.assertEqual([s["sourceId"] for s in intl],
                             [src_good["sourceId"]])
            quarantine_files = list(Path(tmp).glob("quarantine/*.json"))
            self.assertEqual(len(quarantine_files), 1)
            payload = json.loads(
                quarantine_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["kind"], "audit_quarantine")
            self.assertEqual(payload["reasonCode"], "FACT_NUMBER")
            self.assertTrue(payload["storyId"].startswith("u:"))
            self.assertFalse(list(Path(tmp).glob("followup/*.json")))


class Case10RerunCacheTests(unittest.TestCase):
    def test_rerun_hits_cache_no_second_paid_call(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src = candidate(100, "international")
        bad_story = model_story(src, enSummary="")

        def fresh_handler():
            return make_handler(
                taiwan, [bad_story],
                rewrite_fix=lambda job: {"enSummary": "English summary fixed"})

        with tempfile.TemporaryDirectory() as tmp:
            env = {"TRANSBRIEF_AUDIT_DIR": tmp}
            result1, prompts1 = run_call_model(
                taiwan + [src], fresh_handler(), extra_env=env)
            rewrite1 = [p for kind, p in prompts1 if kind == "rewrite"]
            self.assertEqual(len(rewrite1), 1)  # 第一跑付費 1 次
            self.assertEqual(len(zone_stories(result1, "international")), 1)
            self.assertTrue((Path(tmp) / "rewrite_ledger.json").exists())

            events_mark = len(un.DRAFT_REPAIR_EVENTS)
            result2, prompts2 = run_call_model(
                taiwan + [src], fresh_handler(), extra_env=env)
            rewrite2 = [p for kind, p in prompts2 if kind == "rewrite"]
            self.assertEqual(rewrite2, [])  # 重跑快取命中、零付費呼叫
            self.assertEqual(len(zone_stories(result2, "international")), 1)
            events = un.DRAFT_REPAIR_EVENTS[events_mark:]
            hits = [e for e in events if e.get("cacheHit")]
            self.assertEqual(len(hits), 1)


# ── 三方審查修正（V1/V2/V5/V7/V8/V9/V12）新增測試 ──

def sequence_handler(taiwan_articles, intl_responses, rewrite_fix=None):
    """國際區依序回 intl_responses（每元素是一次寫稿的故事清
    單），用完後 URLError 結束嘗試；台灣區第一次就回滿。"""
    state = {"intl": 0}

    def handler(kind, prompt):
        if kind == "rewrite":
            fixes = []
            for job in prompt["jobs"]:
                fields = rewrite_fix(job) if rewrite_fix else None
                if fields is not None:
                    fixes.append({"key": job["key"], "fields": fields})
            return rewrite_payload(fixes)
        if prompt["zone"] == "taiwan":
            return gemini_payload(taiwan_full(taiwan_articles))
        state["intl"] += 1
        if state["intl"] <= len(intl_responses):
            return gemini_payload(intl_responses[state["intl"] - 1])
        return urllib.error.URLError("no more attempts")

    return handler


class LedgerCacheKeyTests(unittest.TestCase):
    def test_cache_miss_when_source_content_changes(self):
        # V5：同 story_id＋同簽名，來源原文改版 → 不得命中舊快取。
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        ledger.cache_put("c1", "EN_FIELD|enSummary|",
                         {"enSummary": "Fixed"}, source_hash="hash-a")
        self.assertIsNone(ledger.cache_get(
            "c1", "EN_FIELD|enSummary|", source_hash="hash-b"))
        self.assertEqual(
            ledger.cache_get("c1", "EN_FIELD|enSummary|",
                             source_hash="hash-a"),
            {"enSummary": "Fixed"})

    def test_cache_key_carries_rule_versions(self):
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        ledger.cache_put("c1", "sig", {"enSummary": "Fixed"},
                         source_hash="h")
        (key,) = list(ledger.cache.keys())
        self.assertIn(draft_repair.PROMPT_VERSION, key)
        self.assertIn(draft_repair.VALIDATOR_VERSION, key)


class LedgerCorruptionTests(unittest.TestCase):
    def _bind(self, tmp, content):
        root = Path(tmp)
        (root / "rewrite_ledger.json").write_text(content,
                                                  encoding="utf-8")
        ledger = draft_repair.RewriteLedger(TODAY, "local")
        with mock.patch.dict(os.environ, {"TRANSBRIEF_AUDIT_DIR": tmp}):
            ledger.bind_persistence(root)
        return ledger

    def test_broken_json_marks_load_failed_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._bind(tmp, "{not json")
            self.assertTrue(ledger.load_failed)
            self.assertEqual(ledger.rounds_used("c1"), 0)
            self.assertIsNone(ledger.cache_get("c1", "sig"))

    def test_type_error_marks_load_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._bind(tmp, json.dumps({
                "date": TODAY, "runId": "local",
                "rounds": "oops", "cache": {}, "batchCalls": 0}))
            self.assertTrue(ledger.load_failed)
            self.assertEqual(ledger.batch_calls, 0)

    def test_valid_file_loads_without_failure_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = self._bind(tmp, json.dumps({
                "date": TODAY, "runId": "local",
                "rounds": {"c1": 2}, "cache": {}, "batchCalls": 1}))
            self.assertFalse(ledger.load_failed)
            self.assertEqual(ledger.rounds_used("c1"), 2)


class AuditRootGuardTests(unittest.TestCase):
    def test_repo_internal_root_rejected(self):
        repo_root = Path(draft_repair.__file__).resolve().parent
        with self.assertRaises(ValueError):
            draft_repair._assert_audit_root_safe(
                repo_root / "edition_records")
        with self.assertRaises(ValueError):
            draft_repair._assert_audit_root_safe(repo_root)

    def test_workflow_out_dir_and_tmp_allowed(self):
        repo_root = Path(draft_repair.__file__).resolve().parent
        draft_repair._assert_audit_root_safe(
            repo_root / "audit_quarantine_out")
        with tempfile.TemporaryDirectory() as tmp:
            draft_repair._assert_audit_root_safe(Path(tmp))


class StickyClusterTests(unittest.TestCase):
    def test_cluster_mate_major_blocks_rewrite(self):
        # V1：同事件兩來源——其一出現數字矛盾（blocking），整個
        # cluster 黏住：另一稿的形式錯誤也不得進重寫鏈。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        # 2027-01-02 修法包：錨點補金額證據（500 million），
        # 「999億元」為已確認矛盾、黏性語意不變；無證據型
        # 見 test_fact_gate_v2 的 UnverifiableClusterTests。
        src_a = candidate(100, "international",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of "
                                      "goods and will cost 500 "
                                      "million dollars.")
        src_b = candidate(101, "international",
                          url="https://example.com/other",
                          title="Meridian summit reaches trade deal",
                          description="The deal covers 40 percent of "
                                      "goods and will cost 500 "
                                      "million dollars.")
        bad_number = model_story(src_a, zhContent="將斥資999億元擴建廠房。")
        bad_form = model_story(src_b, enSummary="")
        handler = make_handler(
            taiwan, [bad_number, bad_form],
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        with tempfile.TemporaryDirectory() as tmp:
            events_mark = len(un.DRAFT_REPAIR_EVENTS)
            result, prompts = run_call_model(
                taiwan + [src_a, src_b], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
            self.assertEqual(rewrite_prompts, [])
            self.assertEqual(zone_stories(result, "international"), [])
            quarantine_files = list(Path(tmp).glob("quarantine/*.json"))
            self.assertEqual(len(quarantine_files), 1)
            payload = json.loads(
                quarantine_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCode"], "FACT_NUMBER")
            events = un.DRAFT_REPAIR_EVENTS[events_mark:]
            outcomes = [e for e in events
                        if e.get("kind") == "rewrite_outcome"]
            self.assertEqual(outcomes, [])

    def test_same_source_major_then_form_error(self):
        # V1+V2+V12：同候補先數字矛盾、後形式錯誤——合併後以
        # 最嚴重者為準：不重寫、淘汰當下已進稽核區、後續寫稿
        # prompt 把該候補列入不可使用清單。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src = candidate(100, "international",
                        title="Harbor city approves port expansion",
                        # 修法包：錨點補金額證據（3 billion），
                        # 「999億元」為已確認矛盾（同 Case8 註）。
                        description="The plan will cost 3 billion "
                                    "dollars and was approved on "
                                    "Tuesday.")
        bad_number = model_story(src, zhContent="將斥資999億元擴建廠房。")
        bad_form = model_story(src, enSummary="")
        handler = sequence_handler(taiwan, [[bad_number], [bad_form]])
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + [src], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
            self.assertEqual(rewrite_prompts, [])
            self.assertEqual(zone_stories(result, "international"), [])
            quarantine_files = list(Path(tmp).glob("quarantine/*.json"))
            self.assertEqual(len(quarantine_files), 1)
            payload = json.loads(
                quarantine_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCode"], "FACT_NUMBER")
            intl_writes = [p for kind, p in prompts
                           if kind == "write"
                           and p["zone"] == "international"]
            self.assertGreaterEqual(len(intl_writes), 2)
            used_segment = intl_writes[1]["instructions"].split(
                "不可使用已選用的 sourceIndex：")[1].split("。")[0]
            self.assertIn("100", used_segment)


class ZoneFullDiversionTests(unittest.TestCase):
    def test_major_error_quarantined_even_when_zone_fills(self):
        # V2：本區補滿、修復階段不啟動，重大事實錯誤稿仍有快照。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        goods = [candidate(100 + i, "international") for i in range(7)]
        bad_src = candidate(107, "international",
                            title="Harbor city approves port expansion",
                            # 修法包：錨點補金額證據（3 billion），
                            # 「999億元」為已確認矛盾（同 Case8 註）。
                            description="The 3 billion dollar plan "
                                        "was approved on Tuesday.")
        stories = [model_story(a) for a in goods]
        stories.append(model_story(bad_src, zhContent="將斥資999億元擴建。"))
        handler = make_handler(
            taiwan, stories,
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + goods + [bad_src], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            self.assertEqual(len(zone_stories(result, "international")), 7)
            quarantine_files = list(Path(tmp).glob("quarantine/*.json"))
            self.assertEqual(len(quarantine_files), 1)
            payload = json.loads(
                quarantine_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCode"], "FACT_NUMBER")

    def test_evidence_story_followup_when_zone_fills(self):
        # V2：證據不足稿在本區嘗試結束時寫入待延續區（即使本區
        # 已補滿、修復階段未啟動）。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        goods = [candidate(100 + i, "international") for i in range(7)]
        vague_src = candidate(107, "international")
        stories = [model_story(a) for a in goods]
        stories.append(model_story(vague_src, impact={
            "kind": "direct", "relevant": True,
            "zh": "將影響全球市場走向", "en": "May affect global markets"}))
        handler = make_handler(
            taiwan, stories,
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + goods + [vague_src], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            self.assertEqual(len(zone_stories(result, "international")), 7)
            followup_files = list(Path(tmp).glob("followup/*.json"))
            self.assertEqual(len(followup_files), 1)
            payload = json.loads(
                followup_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["kind"], "followup_pending")
            self.assertFalse(list(Path(tmp).glob("quarantine/*.json")))


class RewriteNewFactErrorTests(unittest.TestCase):
    def test_rewrite_introducing_fact_error_eliminated_no_round_two(self):
        # V7：重寫在被點名欄位引入新的數字矛盾 → 重驗以 FACT_*
        # 擋下、立即淘汰進稽核區，不進第 2 輪。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src = candidate(100, "international",
                        title="Harbor city approves port expansion",
                        # 修法包：錨點補金額證據（2 billion），
                        # 重寫引入的 999 billion 為已確認矛盾。
                        description="The plan will cost 2 billion "
                                    "dollars and was approved on "
                                    "Tuesday.")
        bad = model_story(src, enSummary="")
        handler = make_handler(
            taiwan, [bad],
            rewrite_fix=lambda job: {
                "enSummary": "The project will cost 999 billion dollars."})
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + [src], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
            self.assertEqual(len(rewrite_prompts), 1)
            self.assertEqual(zone_stories(result, "international"), [])
            quarantine_files = list(Path(tmp).glob("quarantine/*.json"))
            self.assertEqual(len(quarantine_files), 1)
            payload = json.loads(
                quarantine_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCode"], "FACT_NUMBER")

    def test_rewrite_wrong_field_counts_as_failure(self):
        # V7：模型回傳未被點名的欄位（被點名欄位缺漏）→ 視為
        # 修復失敗，兩輪後淘汰（record_only）。
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src = candidate(100, "international")
        bad = model_story(src, enSummary="")
        handler = make_handler(
            taiwan, [bad],
            rewrite_fix=lambda job: {"summary": "改錯欄位"})
        events_mark = len(un.DRAFT_REPAIR_EVENTS)
        result, prompts = run_call_model(taiwan + [src], handler)
        rewrite_prompts = [p for kind, p in prompts if kind == "rewrite"]
        self.assertEqual(len(rewrite_prompts), 2)
        self.assertEqual(zone_stories(result, "international"), [])
        events = un.DRAFT_REPAIR_EVENTS[events_mark:]
        eliminated = [e for e in events if e.get("kind") == "eliminated"]
        self.assertEqual(len(eliminated), 1)
        self.assertEqual(eliminated[0]["route"], "record_only")


class SentinelIsolationTests(unittest.TestCase):
    def test_quarantine_content_never_reaches_prompts_or_records(self):
        # V8b：稽核區內容（哨兵字串）不得出現在候選組裝、寫稿
        # prompt、管線結果或錯誤樣態彙總中。
        sentinel = "SENTINEL-QUARANTINE-9f3b7c"
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src = candidate(100, "international")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "quarantine").mkdir(parents=True)
            (root / "quarantine" / "seed.json").write_text(
                json.dumps({"kind": "audit_quarantine",
                            "errorFragments": [{"excerpt": sentinel}]},
                           ensure_ascii=False),
                encoding="utf-8")
            handler = make_handler(
                taiwan, [model_story(src)],
                rewrite_fix=lambda job: None)
            events_mark = len(un.DRAFT_REPAIR_EVENTS)
            result, prompts = run_call_model(
                taiwan + [src], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            self.assertEqual(len(zone_stories(result, "international")), 1)
            self.assertNotIn(sentinel, json.dumps(prompts,
                                                  ensure_ascii=False))
            self.assertNotIn(sentinel, json.dumps(result,
                                                  ensure_ascii=False))
            events = un.DRAFT_REPAIR_EVENTS[events_mark:]
            self.assertNotIn(sentinel, json.dumps(events,
                                                  ensure_ascii=False))
            summary = draft_repair.summarize(events, [], [], [])
            self.assertNotIn(sentinel, json.dumps(summary,
                                                  ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
