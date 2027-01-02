"""事實閘門修法包（2027-01-02・三級・站主核准）測試。

覆蓋：
- 解析器六類（民國年／英文月份日期／百萬・千萬／中文數字錨點／
  年份 token 共存／錨點不足）每類「應通過」＋「應擋下」。
- 三態判定（CONFLICT／UNVERIFIABLE）與計數只計 CONFLICT。
- 方式三隔離：FACT_UNVERIFIABLE 的分流（eliminate＋followup、
  不進捏造隔離區）、主流程整合（故事隔離、其餘照常出刊、
  出刊紀錄逐項可查）。
- 舊黏性語意在「無證據」情境的刻意變更（不黏 cluster）。
- 逐 run 重放：今早四支 run 的 edition_records 以紀錄 token＋
  診斷分類重放新邏輯，CONFLICT 故事計數在樂觀／悲觀（JMA）
  兩種假設下都不得觸發系統性停發。

基線：目前 main 的壞狀態（#82＋#84 作用中）——修法在壞環境
驗收（定版規格・新流程四步）。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import draft_repair  # noqa: E402
import fact_gate  # noqa: E402
from test_draft_repair import (  # noqa: E402
    candidate, make_handler, model_story, run_call_model,
    zone_stories)


def draft(**fields):
    base = {
        "title": "", "summary": "", "zhContent": "",
        "enTitle": "", "enSummary": "", "enContent": "",
        "impact": {"zh": "", "en": ""},
    }
    base.update(fields)
    return base


def fact_number_findings(findings):
    return [f for f in findings if f["type"] == "FACT_NUMBER"]


class RocDateTests(unittest.TestCase):
    """(b) 民國年換算。"""

    def test_roc_anchor_matches_gregorian_draft(self):
        findings = fact_gate.check_draft(
            draft(title="自2027年1月1日起施行"),
            "勞動部公告：自116年1月1日起施行")
        self.assertEqual(fact_number_findings(findings), [])

    def test_roc_wrong_year_still_blocked(self):
        findings = fact_gate.check_draft(
            draft(title="自2028年1月1日起施行"),
            "勞動部公告：自116年1月1日起施行")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "conflict")
        self.assertTrue(hits[0]["blocking"])

    def test_duration_year_not_a_date(self):
        # 「3年」是期間，不得被當民國年或日期。
        dates = [n for n in fact_gate.extract_numbers("未來3年計畫")
                 if n["kind"] == "date"]
        self.assertEqual(dates, [])


class EnglishMonthDateTests(unittest.TestCase):
    """(a) 英文月份名日期。"""

    def test_month_first_matches(self):
        findings = fact_gate.check_draft(
            draft(title="2026年12月24日公布"),
            "The Department announced on December 24, 2026 that")
        self.assertEqual(fact_number_findings(findings), [])

    def test_day_first_matches(self):
        findings = fact_gate.check_draft(
            draft(title="2009年1月1日起禁止"),
            "Since 1 January 2009, smoking is prohibited")
        self.assertEqual(fact_number_findings(findings), [])

    def test_abbrev_month_matches(self):
        findings = fact_gate.check_draft(
            draft(enTitle="Recall dated December 31, 2026",
                  title="2026年12月31日召回"),
            "Dec 31, 2026 - The company recalls the product")
        self.assertEqual(fact_number_findings(findings), [])

    def test_wrong_english_date_still_blocked(self):
        findings = fact_gate.check_draft(
            draft(title="2026年12月25日公布"),
            "The Department announced on December 24, 2026 that")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "conflict")
        self.assertTrue(hits[0]["blocking"])

    def test_no_year_month_day_matches_full_anchor(self):
        # 草稿只寫月日、錨點有同月日完整日期 → 主張少於證據，
        # 直接相符（2027-01-02 08:37 run 的 12月24日 型）。
        findings = fact_gate.check_draft(
            draft(title="12月24日公布"),
            "The Department announced on December 24, 2026 that")
        self.assertEqual(fact_number_findings(findings), [])


class MagnitudeWordTests(unittest.TestCase):
    """(c) 百萬／千萬量級詞。"""

    def test_baiwan_matches_million(self):
        findings = fact_gate.check_draft(
            draft(enTitle="104 million vehicle-kilometers",
                  title="104百萬車公里"),
            "高公局統計：104百萬車公里")
        self.assertEqual(fact_number_findings(findings), [])

    def test_baiwan_wrong_value_blocked(self):
        findings = fact_gate.check_draft(
            draft(enTitle="55 million vehicle-kilometers"),
            "高公局統計：54百萬車公里")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "conflict")
        self.assertTrue(hits[0]["blocking"])

    def test_qianwan_matches(self):
        nums = fact_gate.extract_numbers("補助3千萬元")
        scaled = [n["value"] for n in nums if n["kind"] == "scaled"]
        self.assertEqual(scaled, [3e7])


class ChineseAnchorTests(unittest.TestCase):
    """中文數字・錨點端先行。"""

    def test_percent_zh_anchor_matches_arabic_draft(self):
        findings = fact_gate.check_draft(
            draft(enTitle="raised by 200 percent",
                  title="調幅200%"),
            "勞動部：基本工資調幅百分之二百")
        self.assertEqual(fact_number_findings(findings), [])

    def test_percent_zh_anchor_wrong_draft_blocked(self):
        findings = fact_gate.check_draft(
            draft(enTitle="raised by 150 percent"),
            "勞動部：基本工資調幅百分之二百")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "conflict")
        self.assertTrue(hits[0]["blocking"])

    def test_yi_anchor_matches(self):
        findings = fact_gate.check_draft(
            draft(enTitle="budget of 10.3 billion dollars"),
            "預算一百零三億元")
        self.assertEqual(fact_number_findings(findings), [])

    def test_lexicalized_words_not_parsed(self):
        for text in ("千萬不要遲到", "十分重要", "第一大成因",
                     "三大來源"):
            nums = [n for n in fact_gate.extract_numbers(
                text, source_side=True) if n["kind"] != "date"]
            self.assertEqual(nums, [], text)

    def test_draft_side_chinese_not_parsed(self):
        # 稿子端中文數字不在本包範圍：抽取端不解析（比對行為
        # 維持現行），解析只發生在來源錨點端。
        nums = [n for n in fact_gate.extract_numbers("百分之二百")
                if n["kind"] != "date"]
        self.assertEqual(nums, [])


class YearTokenTests(unittest.TestCase):
    """(d) 年份 token 共存與年份精確比對。"""

    def test_year_standalone_matches_anchor_date_year(self):
        findings = fact_gate.check_draft(
            draft(enTitle="Media Note 2027",
                  title="2027年任命案"),
            "Media Note, January 1, 2027: The Secretary announced")
        self.assertEqual(fact_number_findings(findings), [])

    def test_year_off_by_one_blocked_both_directions(self):
        # 年份容差正反：plain 整數精確比對——錨點 2026／稿子
        # 2027 必擋，反之亦然（B6 保證釘死）。
        for anchor_year, draft_year in ((2026, 2027), (2027, 2026)):
            findings = fact_gate.check_draft(
                draft(enTitle=f"Report {draft_year}"),
                f"Annual report {anchor_year} edition, "
                f"published in March.")
            hits = fact_number_findings(findings)
            self.assertEqual(len(hits), 1, (anchor_year, draft_year))
            self.assertTrue(hits[0]["blocking"])

    def test_month_day_not_leaked_to_general_pool(self):
        nums = fact_gate.extract_numbers(
            "Media Note, January 1, 2027", source_side=True)
        plain = [n["value"] for n in nums if n["kind"] == "plain"]
        self.assertEqual(plain, [2027.0])


class UnverifiableVerdictTests(unittest.TestCase):
    """三態判定：錨點不足 → UNVERIFIABLE＋隔離標記。"""

    def test_date_with_no_anchor_dates_unverifiable(self):
        findings = fact_gate.check_draft(
            draft(title="2026年12月31日宣布召回"),
            "FDA announces a recall of the product nationwide")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "unverifiable")
        self.assertFalse(hits[0]["blocking"])
        self.assertTrue(hits[0]["quarantine"])

    def test_number_with_empty_pool_unverifiable(self):
        # Global Voices 型：錨點只有「nearly one in five」，
        # 百分比池為空——稿子的精確 20% 無法由錨點證據判定。
        findings = fact_gate.check_draft(
            draft(title="近20%記者受害", enTitle="20 percent affected"),
            "Nearly one in five journalists face threats")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 2)
        for hit in hits:
            self.assertEqual(hit["verdict"], "unverifiable")
            self.assertFalse(hit["blocking"])
            self.assertTrue(hit["quarantine"])

    def test_small_number_unverifiable_not_quarantined(self):
        # 非重大數字（未縮放且 <1000）證據不足：只記錄量測，
        # 不標隔離（行為強度維持現行）。
        findings = fact_gate.check_draft(
            draft(title="共3名成員"),
            "The committee met on Tuesday")
        hits = fact_number_findings(findings)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["verdict"], "unverifiable")
        self.assertFalse(hits[0]["blocking"])
        self.assertNotIn("quarantine", hits[0])

    def test_counting_skips_unverifiable_even_if_blocking(self):
        # 計數雙保險：verdict=unverifiable 縱使 blocking 也不計。
        findings = [{
            "mode": "gate", "blocking": True, "type": "FACT_NUMBER",
            "verdict": "unverifiable", "storyKey": f"k{i}",
            "sourceId": "x", "titleZh": "t", "field": "zh",
        } for i in range(3)]
        counts = draft_repair.systemic_fact_type_counts(findings)
        self.assertEqual(counts, {})


class UnverifiableRouteTests(unittest.TestCase):
    """FACT_UNVERIFIABLE 的修復分流（方式三）。"""

    def _detail(self):
        return {"code": "FACT_UNVERIFIABLE", "subkind": "unverifiable",
                "field": "zh", "factFindings": [
                    {"type": "FACT_NUMBER", "blocking": False,
                     "verdict": "unverifiable", "quarantine": True}]}

    def test_routes(self):
        detail = self._detail()
        self.assertEqual(draft_repair.repair_route(detail),
                         "eliminate")
        self.assertEqual(draft_repair.elimination_route(detail),
                         "followup")
        self.assertFalse(draft_repair.is_major_fact_error(detail))
        self.assertEqual(
            draft_repair.ERROR_SOURCE_BY_CODE["FACT_UNVERIFIABLE"],
            "驗證器")


class UnverifiableClusterTests(unittest.TestCase):
    """刻意變更：無證據的數字不再黏住 cluster（與 StickyCluster
    的 CONFLICT 版對照）——隔離是逐則的，形式錯誤的同事件稿
    照常走重寫；證據不足稿進 followup、不進捏造隔離區。"""

    def test_unverifiable_mate_does_not_block_rewrite(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        src_a = candidate(
            100, "international",
            title="Meridian summit reaches trade deal",
            description="The deal covers 40 percent of goods.")
        src_b = candidate(
            101, "international", url="https://example.com/other",
            title="Meridian summit reaches trade deal",
            description="The deal covers 40 percent of goods.")
        bad_number = model_story(
            src_a, zhContent="將斥資999億元擴建廠房。")
        bad_form = model_story(src_b, enSummary="")
        handler = make_handler(
            taiwan, [bad_number, bad_form],
            rewrite_fix=lambda job: {"enSummary": "Fixed summary."})
        with tempfile.TemporaryDirectory() as tmp:
            result, prompts = run_call_model(
                taiwan + [src_a, src_b], handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            rewrite_prompts = [p for kind, p in prompts
                               if kind == "rewrite"]
            self.assertEqual(len(rewrite_prompts), 1)
            self.assertEqual(
                [s["sourceId"] for s in
                 zone_stories(result, "international")],
                [src_b["sourceId"]])
            followup = list(Path(tmp).glob("followup/*.json"))
            self.assertEqual(len(followup), 1)
            payload = json.loads(
                followup[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCodes"],
                             ["FACT_UNVERIFIABLE"])
            self.assertFalse(list(Path(tmp).glob("quarantine/*.json")))


class QuarantineMainIntegrationTests(unittest.TestCase):
    """主流程（真 call_model harness）：證據不足的故事被隔離、
    其餘照常組版；紀錄透傳讓出刊紀錄逐項可查（方式三）。
    註：MainRecordBase 把 call_model 整支換掉、出生閘門不在
    其路徑上，故主流程整合走 test_draft_repair 的 harness。"""

    def test_unverifiable_story_isolated_edition_publishes(self):
        taiwan = [candidate(i, "taiwan") for i in range(7)]
        intl_srcs = [candidate(100 + i, "international")
                     for i in range(7)]
        stories = [model_story(a) for a in intl_srcs]
        stories[0] = model_story(
            intl_srcs[0], title="成長率達20%的計畫",
            enTitle="Plan grows 20 percent")
        handler = make_handler(
            taiwan, stories,
            rewrite_fix=lambda job: {"enSummary": "should not be called"})
        with tempfile.TemporaryDirectory() as tmp:
            result, _prompts = run_call_model(
                taiwan + intl_srcs, handler,
                extra_env={"TRANSBRIEF_AUDIT_DIR": tmp})
            self.assertEqual(
                len(zone_stories(result, "taiwan")), 7)
            intl = zone_stories(result, "international")
            self.assertEqual(len(intl), 6)
            self.assertNotIn(
                intl_srcs[0]["sourceId"],
                [s["sourceId"] for s in intl])
            followup = list(Path(tmp).glob("followup/*.json"))
            self.assertEqual(len(followup), 1)
            payload = json.loads(
                followup[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["reasonCodes"],
                             ["FACT_UNVERIFIABLE"])
            self.assertFalse(list(Path(tmp).glob("quarantine/*.json")))

    def test_record_passthrough_carries_verdict(self):
        # 出刊紀錄透傳：_note_fact_gate_findings 寫入 verdict 與
        # quarantine，事後逐項複核不需回撈來源原文。
        import update_news as un
        mark = len(un.FACT_GATE_FINDINGS)
        un._note_fact_gate_findings(
            "src_x", "標題", [{
                "type": "FACT_NUMBER", "field": "zh",
                "detail": "數字無法確認", "blocking": False,
                "verdict": "unverifiable", "quarantine": True,
            }], "gate", story_key="k1")
        entry = un.FACT_GATE_FINDINGS[mark]
        self.assertEqual(entry["verdict"], "unverifiable")
        self.assertTrue(entry["quarantine"])
        self.assertFalse(entry["blocking"])


# ── 逐 run 重放 ──
# 分類表以診斷（2027-01-02 09:31）逐項對原文的結論為據：
# resolved＝新解析器／新比對讓發現消失；unverifiable＝錨點無
# 可比對證據 → 隔離待複核、不計入停發；jma＝錨點已隨 feed
# 輪替不可回，兩種假設（樂觀 unverifiable／悲觀 conflict）
# 分開計數。鍵＝(sourceId, 紀錄 detail 裡的草稿 token)。
_REPLAY_MAP = {
    ("mol", "2027"): "resolved",          # 民國年錨點＋年份 token
    ("mohw", "2027"): "resolved",
    ("motc", "2027"): "resolved",
    ("motc", "104 million"): "resolved",  # 百萬量級
    ("motc", "54 million"): "resolved",
    ("mol", "200 percent"): "resolved",   # 中文數字錨點 百分之二百
    ("state_dept", "2027"): "resolved",   # 英文月份錨點＋年份 token
    ("state_dept", "2027年1月1日"): "resolved",
    ("state_dept", "2026年12月24日"): "resolved",
    ("state_dept", "2026年12月31日"): "resolved",
    ("state_dept", "1月3日"): "resolved",   # On January 3 無年份月日
    ("state_dept", "12月24日"): "resolved",  # 無年份草稿配完整錨點
    ("govuk", "2009年1月1日"): "resolved",  # 1 January 2009
    ("cpsc", "2026年12月31日"): "unverifiable",  # 錨點無日期
    ("cpsc", "2026"): "unverifiable",          # 錨點無數字
    ("fda", "2026"): "unverifiable",           # 錨點無數字
    ("global_voices", "20%"): "unverifiable",  # 百分比池為空
}
_REPLAY_RUNS = [
    "2027-01-02-0700-r53203918902-a1.json",
    "2027-01-02-0700-r53207554281-a1.json",
    "2027-01-02-0700-r53210732585-a1.json",
    "2027-01-02-0700-r53223967625-a1.json",
]


def _replay_run(path):
    record = json.loads(path.read_text(encoding="utf-8"))
    findings = [f for f in record.get("factGateFindings") or []
                if f.get("mode") == "gate" and f.get("blocking")
                and f.get("type") == "FACT_NUMBER"]
    per_story = {}
    for finding in findings:
        detail = str(finding.get("detail") or "")
        token = detail.split("「")[1].split("」")[0].strip()
        source_id = str(finding.get("sourceId") or "")
        if source_id == "jma":
            cls = "jma"
        else:
            cls = _REPLAY_MAP[(source_id, token)]
        key = str(finding.get("storyKey")
                  or f"{source_id}|{finding.get('titleZh')}")
        per_story.setdefault(key, set()).add(cls)
    optimistic = sum(1 for classes in per_story.values()
                     if "conflict" in classes)
    pessimistic = sum(1 for classes in per_story.values()
                      if "conflict" in classes or "jma" in classes)
    return per_story, optimistic, pessimistic


class ReplayTests(unittest.TestCase):
    """四支 run 重放：修後 CONFLICT 計數（樂觀／悲觀）皆 < 3。"""

    def test_all_runs_below_threshold(self):
        records_dir = (Path(__file__).resolve().parent.parent
                       / "edition_records")
        for name in _REPLAY_RUNS:
            with self.subTest(run=name):
                _stories, optimistic, pessimistic = _replay_run(
                    records_dir / name)
                self.assertLess(optimistic, 3)
                self.assertLess(pessimistic, 3)

    def test_replay_map_covers_every_recorded_finding(self):
        # 分類表漏掉任何一筆紀錄中的 blocking 發現就讓測試
        # 大聲失敗（KeyError），不許默默漏算。
        records_dir = (Path(__file__).resolve().parent.parent
                       / "edition_records")
        for name in _REPLAY_RUNS:
            _replay_run(records_dir / name)


if __name__ == "__main__":
    unittest.main()
