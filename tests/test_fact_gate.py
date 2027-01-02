"""最小事實關（2027-01-01 定案版・設計五／施工第 2 步）。

釘住的行為：
- 譯名表：來源有 Anand、草稿寫安南 → 擋；NASA 原文留在中文
  欄位 → 擋；正確譯法 → 不擋。
- 數字：大額／百分比／日期對不上 → 擋；小數字對不上 → 只記錄。
  億與 billion 換算後對得上就不擋。
- 完成狀態：來源未然語氣＋草稿寫已完成 → 擋；來源無未然語氣
  時不誤擋。
- 寫稿整合：_normalized_model_story 遇 blocking 發現回 None 並
  記 FACT_* 原因碼；只記錄的發現不擋稿；降級模板稿只記錄。
"""
import unittest
from unittest import mock

import fact_gate
import update_news as un

CONCRETE_IMPACT = {
    "kind": "indirect", "relevant": True,
    "zh": "透過供應鏈傳導到台灣市場",
    "en": "Transmitted to Taiwan through supply chains and markets",
}


def draft(**overrides):
    base = {
        "title": "中文標題", "summary": "中文摘要",
        "zhContent": "中文內文。", "enTitle": "English title",
        "enSummary": "English summary", "enContent": "English body.",
        "impact": {"kind": "indirect", "relevant": True,
                   "zh": "透過供應鏈傳導到台灣市場",
                   "en": "Transmitted to Taiwan through supply chains"},
    }
    base.update(overrides)
    return base


def blocking(findings):
    return [f for f in findings if f["blocking"]]


class TermTableTests(unittest.TestCase):
    def test_anand_wrong_translation_blocked(self):
        src = "Secretary Rubio spoke with Canadian Foreign Minister Anita Anand about trade."
        findings = fact_gate.check_draft(
            draft(title="魯比歐與安南通話"), src)
        hits = [f for f in blocking(findings) if f["type"] == "FACT_TERM"]
        self.assertTrue(hits, findings)

    def test_anand_correct_translation_passes(self):
        src = "Secretary Rubio spoke with Canadian Foreign Minister Anita Anand about trade."
        findings = fact_gate.check_draft(
            draft(title="魯比歐與阿南德通話"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_TERM"], findings)

    def test_nasa_latin_in_zh_blocked(self):
        src = "NASA announced a new test schedule."
        findings = fact_gate.check_draft(draft(title="NASA公布新時程"), src)
        self.assertTrue(
            [f for f in blocking(findings) if f["type"] == "FACT_TERM"],
            findings)

    def test_nasa_translated_passes(self):
        src = "NASA announced a new test schedule."
        findings = fact_gate.check_draft(
            draft(title="美國太空總署公布新時程"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_TERM"], findings)

    def test_term_not_in_source_no_check(self):
        findings = fact_gate.check_draft(draft(title="安南區交通改善"), "市政新聞一則")
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_TERM"], findings)


class NumberCheckTests(unittest.TestCase):
    def test_billion_yi_conversion_matches(self):
        src = "The program has a budget of 2.5 billion dollars."
        findings = fact_gate.check_draft(
            draft(zhContent="本計畫預算25億美元。"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_NUMBER"], findings)

    def test_large_number_mismatch_blocked(self):
        src = "The program has a budget of 2.5 billion dollars."
        findings = fact_gate.check_draft(
            draft(zhContent="本計畫預算30億美元。"), src)
        self.assertTrue(
            [f for f in blocking(findings) if f["type"] == "FACT_NUMBER"],
            findings)

    def test_percent_mismatch_blocked(self):
        src = "Wholesale trade rose 47% last month."
        findings = fact_gate.check_draft(
            draft(zhContent="批發業上月成長50%。"), src)
        self.assertTrue(
            [f for f in blocking(findings) if f["type"] == "FACT_NUMBER"],
            findings)

    def test_small_number_mismatch_record_only(self):
        src = "Three people were injured in the incident."
        findings = fact_gate.check_draft(
            draft(zhContent="這起事件造成5人受傷。"), src)
        hits = [f for f in findings if f["type"] == "FACT_NUMBER"]
        self.assertTrue(hits, findings)
        self.assertFalse(blocking(hits), findings)

    def test_date_parts_match(self):
        src = "The policy takes effect on 2027-01-06."
        findings = fact_gate.check_draft(
            draft(zhContent="新制自2027年1月6日起實施。"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_NUMBER"], findings)

    def test_date_swapped_month_day_blocked(self):
        # B1：日期整組比對——來源 2027-01-02、草稿 2027-02-01，
        # 舊法拆年／月／日混池會誤判相符，新制必須擋。
        src = "The policy takes effect on 2027-01-02."
        findings = fact_gate.check_draft(
            draft(zhContent="新制自2027年2月1日起實施。"), src)
        self.assertTrue(
            [f for f in blocking(findings) if f["type"] == "FACT_NUMBER"],
            findings)

    def test_percent_word_forms_share_pool(self):
        # B2：來源 "5 percent" 與草稿 "5%" 同池；全形 ％ 亦同。
        src = "Sales rose 5 percent last month."
        findings = fact_gate.check_draft(
            draft(zhContent="銷售上月成長5%。"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_NUMBER"], findings)

    def test_percentage_points_separate_from_percent(self):
        # B2：百分點與百分比分池——來源 5 percent、草稿寫 5 個
        # 百分點必須被抓；來源 percentage points 對草稿百分點放行。
        src = "Sales rose 5 percent last month."
        findings = fact_gate.check_draft(
            draft(zhContent="銷售上月上升5個百分點。"), src)
        self.assertTrue(
            [f for f in findings if f["type"] == "FACT_NUMBER"], findings)
        src2 = "The rate rose 5 percentage points last month."
        findings2 = fact_gate.check_draft(
            draft(zhContent="利率上月上升5個百分點。"), src2)
        self.assertFalse(
            [f for f in findings2 if f["type"] == "FACT_NUMBER"], findings2)

    def test_unscaled_integers_exact_match(self):
        # B6：未縮放整數精確比對——2035 不得誤配 2027（舊 0.5%
        # 容差會放行）；100,400 不得誤配 100,000。
        src = "The plan targets 2027 with 100,000 units in total."
        findings = fact_gate.check_draft(
            draft(zhContent="本計畫目標2035年，共100,400件。"), src)
        hits = [f for f in blocking(findings)
                if f["type"] == "FACT_NUMBER"]
        self.assertGreaterEqual(len(hits), 2, findings)


class RobustnessTests(unittest.TestCase):
    def test_impact_string_does_not_crash(self):
        # B3：impact 是字串（非 dict）不得當機。
        src = "NASA announced a new test schedule."
        findings = fact_gate.check_draft(
            draft(title="美國太空總署公布新時程", impact="字串"), src)
        self.assertIsInstance(findings, list)

    def test_empty_source_records_only(self):
        # B4：空來源只回一筆 FACT_SOURCE_MISSING、不擋；草稿的
        # 大數字不得被逐一誤擋。
        findings = fact_gate.check_draft(
            draft(zhContent="金額高達999億元。"), "")
        self.assertEqual(len(findings), 1, findings)
        self.assertEqual(findings[0]["type"], "FACT_SOURCE_MISSING")
        self.assertFalse(findings[0]["blocking"])

    def test_correct_translation_with_latin_parenthesis_passes(self):
        # B5：「美國太空總署（NASA）」是合法寫法，不擋。
        src = "NASA announced a new test schedule."
        findings = fact_gate.check_draft(
            draft(title="美國太空總署（NASA）公布新時程"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_TERM"], findings)

    def test_latin_block_case_insensitive(self):
        # B5：小寫 nasa 也要擋（詞邊界＋不分大小寫）。
        src = "NASA announced a new test schedule."
        findings = fact_gate.check_draft(draft(title="nasa公布新時程"), src)
        self.assertTrue(
            [f for f in blocking(findings) if f["type"] == "FACT_TERM"],
            findings)

    def test_senator_does_not_trigger_nato(self):
        # B5：senator 含 nato 子字串但無詞邊界，不得啟動 NATO 條目
        # （草稿出現 NATO 原文也不該因此被誤判——NATO latin_block
        # 本為 False，此處驗啟動比對的詞邊界）。
        src = "A senator commented on the budget."
        findings = fact_gate.check_draft(
            draft(title="參議員評論預算"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_TERM"], findings)


class CompletionStateTests(unittest.TestCase):
    def test_future_source_completed_draft_record_only(self):
        # B7：FACT_STATE 改只記錄不擋（對齊定案「記錄不擋試跑」）——
        # NASA 事故型樣本（來源 explained／將進行、草稿寫已組裝
        # 完成）仍要留下 finding，但 blocking 必須是 False。
        src = ("NASA will conduct the tanking test next month; "
               "the agency plans to complete assembly later.")
        findings = fact_gate.check_draft(
            draft(zhContent="太空總署已完成組裝。"), src)
        hits = [f for f in findings if f["type"] == "FACT_STATE"]
        self.assertTrue(hits, findings)
        self.assertFalse(blocking(hits), findings)

    def test_staged_completion_record_only(self):
        # B7：同篇不同階段——來源第一階段已完成、第二階段 will
        # 進行，草稿寫「已完成第一階段」是合法稿：finding 可留
        # （文章級比對分不出階段），但絕不可擋。
        src = ("Phase one was finished last week; the agency will "
               "start phase two next month.")
        findings = fact_gate.check_draft(
            draft(zhContent="第一階段已完成。"), src)
        hits = [f for f in findings if f["type"] == "FACT_STATE"]
        self.assertFalse(blocking(hits), findings)

    def test_no_unrealized_marker_no_block(self):
        src = "The assembly was finished last week, officials said."
        findings = fact_gate.check_draft(
            draft(zhContent="官方表示組裝已完成。"), src)
        self.assertFalse(
            [f for f in findings if f["type"] == "FACT_STATE"], findings)


class WritingIntegrationTests(unittest.TestCase):
    SRC = {
        "sourceIndex": 0, "sourceId": "state_dept",
        "sourceName": "Name state_dept", "category": "security",
        "region": "US", "continentHint": "North America",
        "title": "Rubio speaks with Canadian Foreign Minister Anita Anand",
        "url": "https://www.state.gov/0",
        "description": "Secretary Rubio spoke with Minister Anand about trade.",
        "author": "", "publishedAt": "2027-01-01T06:00:00+08:00",
    }

    def _item(self, zh_title):
        return {
            "sourceIndex": 0, "sourceId": "state_dept",
            "zone": "international", "importance": 3, "taiwanScore": 2,
            "impact": dict(CONCRETE_IMPACT),
            "continent": "North America", "country": "Canada",
            "category": "security",
            "title": zh_title, "summary": "中文摘要",
            "enTitle": "Rubio speaks with Anand",
            "enSummary": "English summary",
            "zhContent": "中文內文第一段。中文內文第二段。",
            "enContent": "English body text.",
        }

    def setUp(self):
        un.WRITING_REJECTIONS.clear()
        un.FACT_GATE_FINDINGS.clear()

    def test_wrong_term_rejected_at_writing(self):
        result = un._normalized_model_story(
            self._item("魯比歐與安南通話"), self.SRC, "international")
        self.assertIsNone(result)
        codes = [r["reasonCode"] for r in un.WRITING_REJECTIONS]
        self.assertIn("FACT_TERM", codes)

    def test_correct_term_accepted(self):
        result = un._normalized_model_story(
            self._item("魯比歐與阿南德通話"), self.SRC, "international")
        self.assertIsNotNone(result)

    def test_template_item_records_only(self):
        src = dict(self.SRC)
        src["title"] = "NASA will hold a briefing"
        src["description"] = "NASA will hold a briefing about the test."
        src["sourceId"] = "nasa"
        before = len(un.FACT_GATE_FINDINGS)
        item = un.template_story_item(src)
        self.assertIsNotNone(item)
        new = un.FACT_GATE_FINDINGS[before:]
        self.assertTrue(all(f["mode"] == "template" for f in new))

    def test_findings_carry_stable_story_key(self):
        # W3：同一候補兩次草稿（標題不同、都含譯名錯）→ findings
        # 的 storyKey 必須相同且等於候補的 story_id（以來源 URL
        # 為準），系統性計數只計一則——重寫改標題不得雙計。
        import draft_repair
        import redesign_rules
        before = len(un.FACT_GATE_FINDINGS)
        self.assertIsNone(un._normalized_model_story(
            self._item("魯比歐與安南通話"), self.SRC, "international"))
        self.assertIsNone(un._normalized_model_story(
            self._item("安南出席魯比歐記者會"), self.SRC,
            "international"))
        new = [f for f in un.FACT_GATE_FINDINGS[before:]
               if f["mode"] == "gate" and f["blocking"]]
        self.assertTrue(new)
        expected = redesign_rules.story_id(self.SRC)
        self.assertTrue(expected)
        self.assertTrue(all(f["storyKey"] == expected for f in new))
        self.assertEqual(
            draft_repair.systemic_fact_type_counts(new),
            {"FACT_TERM": 1})

    def test_check_draft_exception_becomes_fact_gate_error(self):
        # W9：事實關拋例外＝機制失效，必須以 FactGateError 往上
        # 拋（中止本版），不得被當成一般淘汰回 None 吞掉。
        with mock.patch.object(
                fact_gate, "check_draft",
                side_effect=RuntimeError("gate internal boom")):
            with self.assertRaises(fact_gate.FactGateError):
                un._normalized_model_story(
                    self._item("魯比歐與阿南德通話"), self.SRC,
                    "international")
            with self.assertRaises(fact_gate.FactGateError):
                un.template_story_item(self.SRC)


class DowngradeAnchorTests(unittest.TestCase):
    """第 7 步・程式降級錨點門檻（部分收緊，補修落差 #2）：
    門檻常數與邊界行為。實測錨點：UKHSA 型 77 字（擋）、
    state_dept media note 531–681 字（放）。"""

    def test_threshold_constant(self):
        self.assertEqual(fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS, 200)

    def test_ukhsa_like_anchor_insufficient(self):
        text = ("UKHSA cold-health alerts winter 2026/27\n"
                "Updates on latest cold health alerts.")
        self.assertEqual(len(text), 77)
        self.assertFalse(fact_gate.source_anchor_sufficient(text))

    def test_mens_like_anchor_sufficient(self):
        text = "Appointment of Jay Mens as Director of Policy Planning\n" \
               + "x" * 557
        self.assertGreaterEqual(len(text),
                                fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS)
        self.assertTrue(fact_gate.source_anchor_sufficient(text))

    def test_boundary_exact(self):
        limit = fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS
        self.assertFalse(fact_gate.source_anchor_sufficient("x" * (limit - 1)))
        self.assertTrue(fact_gate.source_anchor_sufficient("x" * limit))
        self.assertTrue(fact_gate.source_anchor_sufficient("x" * (limit + 1)))

    def test_empty_and_none(self):
        self.assertFalse(fact_gate.source_anchor_sufficient(""))
        self.assertFalse(fact_gate.source_anchor_sufficient(None))

    def test_surrounding_whitespace_not_counted(self):
        # W5(c)：前後空白不算厚度——199 字實文＋前後空白仍不足。
        limit = fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS
        padded = "   " + "x" * (limit - 1) + "\n  "
        self.assertFalse(fact_gate.source_anchor_sufficient(padded))
        self.assertTrue(fact_gate.source_anchor_sufficient(
            "  " + "x" * limit + " "))
        # 非字串不拋例外（str() 歸一）。
        self.assertFalse(fact_gate.source_anchor_sufficient(12345))


if __name__ == "__main__":
    unittest.main()
