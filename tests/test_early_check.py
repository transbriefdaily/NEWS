"""寫稿後早驗（2026-12-29 案 A＋v2 修訂）離線測試。

早驗點在 main() 的主稿 enrich 完成、終驗之前：逐則證據檢查（與
publish_gate 共用 redesign_rules.impact_has_concrete_path）剔除
路徑空話的國際主稿進暫存（原因碼 early_evidence_hollow、類別
evidence_hollow）；整批配比以出刊關卡最嚴判準（0 分上限 2）跑
本尊驗證，組不起來就地啟動既有救援鏈，與終驗共用補稿旗標。

測試 (1) 分兩層的原因（查證紀錄）：enrich 的 _impact_is_valid 用
update_news 自己那支字串版檢查，其模糊詞 pattern 比 redesign 版
多一條替代（global .{0,20}polic），嚴格度實測 redesign ⊆
update_news（2 萬組隨機字串：redesign 擋下而 update 放行者 0 組）
——新鮮 enrich 過的稿不可能在早驗被證據檢查攔下，早驗證據關卡
守的是與 publish_gate 相同的作用面（其他來源進版的發布格式稿、
兩支 regex 未來漂移）。故證據剔除的「檢查邏輯」以發布格式夾具在
函式層驗證，「main 處置接線」（存暫存、採用剔除後稿組、照常
出刊）以 stub 早驗結果在 main 層驗證；配比救援的 main 層行為
（案例 2）則全程用真檢查、真換選跑。

全部離線：抓取／寫稿／補稿／檔案寫入皆 mock，不連網。
"""
import contextlib
import copy
import datetime as dt
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redesign_rules  # noqa: E402
import safeguards  # noqa: E402
import stockpile  # noqa: E402
import update_news as un  # noqa: E402

TODAY = dt.datetime.now(un.TZ_TPE).strftime("%Y-%m-%d")
NOW = dt.datetime.now(un.TZ_TPE)
TOPICS = list(un.TOPIC_LABELS)
CATEGORIES_ZH = redesign_rules.CATEGORIES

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

CONCRETE_IMPACT = {
    "zh": "透過供應鏈傳導到台灣市場",
    "en": "Transmitted to Taiwan through supply chains and markets",
}
HOLLOW_IMPACT = {
    "zh": "將影響全球政策，值得各界關注",
    "en": "May affect global policy and deserves attention",
}
NONE_IMPACT = {
    "zh": "與台灣無直接傳導路徑",
    "en": "No direct path to Taiwan",
}


# ------------------------------------------------------------ 候選／model 稿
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


def tw_candidates():
    return [cand(i, sid, TOPICS[i % len(TOPICS)])
            for i, (sid, _base) in enumerate(TW_SOURCES)]


def model_item(article, *, score, kind, importance=3, hollow=False):
    zone = un._derived_zone(article)
    if kind == "local":
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    elif kind == "none":
        impact = {"kind": "none", "relevant": False, **NONE_IMPACT}
    else:
        impact = {"kind": kind, "relevant": True,
                  **(HOLLOW_IMPACT if hollow else CONCRETE_IMPACT)}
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


def tw_items(articles):
    return [model_item(a, score=0, kind="local", importance=3)
            for a in articles]


def generated_payload(stories, spares):
    return {
        "stories": stories,
        "spares": spares,
        "hook": "本版重點",
        "taiwanImpact": {k: "【間接影響】測試文字，透過供應鏈傳導到台灣，後續持續觀察發展。"
                         for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test text transmitted to Taiwan through supply chains."
                           for k in ("security", "energy", "finance", "tech", "conclusion")},
    }


# ------------------------------------------------------------ 發布格式稿
def pub_story(index, zone, *, sid, score, kind, continent, category_zh,
              hollow=False):
    if zone == "taiwan":
        base = dict(TW_SOURCES)[sid]
        region = "TW"
        impact = {"kind": "local", "relevant": True,
                  "zh": "在地影響完整說明", "en": "Complete local impact"}
    else:
        base = INTL_SOURCE_INFO[sid][0]
        region = INTL_SOURCE_INFO[sid][1]
        if kind == "none":
            impact = {"kind": "none", "relevant": False, **NONE_IMPACT}
        else:
            impact = {"kind": kind, "relevant": True,
                      **(HOLLOW_IMPACT if hollow else CONCRETE_IMPACT)}
    story = {
        "id": f"{TODAY}-{index}",
        "sourceId": sid, "region": region, "zone": zone,
        "url": f"{base}{index}",
        "continent": continent, "country": "",
        "category": {"zh": category_zh, "en": "Category"},
        "title": {"zh": f"標題{index}", "en": f"Title {index}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "impact": impact,
        "importance": 3,
    }
    if zone == "international":
        story["taiwanScore"] = score
    return story


# ------------------------------------------------------------ main 接線
class MainFlowBase(unittest.TestCase):
    def run_main(self, *, articles, generated, supplement_side=None,
                 extra_patches=()):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(
            safeguards, "kill_switch_on", return_value=False))
        stack.enter_context(mock.patch.object(
            un, "collect_diverse_articles", return_value=articles))
        stack.enter_context(mock.patch.object(
            un, "call_model", return_value=generated))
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
        save_mock = stack.enter_context(mock.patch.object(
            un, "save_to_holding", return_value=0))
        stack.enter_context(mock.patch.object(
            un, "consume_holding", return_value=None))
        writes = []

        def fake_write(path, payload):
            writes.append((str(path), payload))

        stack.enter_context(mock.patch.object(
            un, "atomic_write_json", side_effect=fake_write))
        stack.enter_context(mock.patch.object(
            un, "_DATA_DIR_OVERRIDE", "/tmp/early-check-test"))
        stack.enter_context(mock.patch.object(
            stockpile, "mark_used",
            side_effect=lambda entries, *a, **k: entries))
        stack.enter_context(mock.patch.object(
            stockpile, "deposit",
            side_effect=lambda entries, dep, *a, **k: (entries, 0)))
        stack.enter_context(mock.patch.object(
            stockpile, "purge_expired",
            side_effect=lambda entries, *a, **k: entries))
        reselect_spy = stack.enter_context(mock.patch.object(
            un, "reselect_for_impact", wraps=un.reselect_for_impact))
        supp_mock = stack.enter_context(mock.patch.object(
            un, "supplement_international",
            side_effect=supplement_side or (lambda *a, **k: [])))
        for patcher in extra_patches:
            stack.enter_context(patcher)
        out = io.StringIO()
        with stack, contextlib.redirect_stdout(out):
            rc = un.main()
        news_payload = next(
            (p for path, p in writes if path == str(un.NEWS_JSON_PATH)), None)
        return rc, supp_mock, reselect_spy, save_mock, out.getvalue(), news_payload


# ------------------------------------------------- (1a) 證據檢查函式層
class EarlyCheckFunctionTests(unittest.TestCase):
    def test_hollow_story_held_and_rest_kept(self):
        tw = [
            pub_story(i, "taiwan", sid=sid, score=None, kind="local",
                      continent="Asia", category_zh=CATEGORIES_ZH[i % 7])
            for i, (sid, _b) in enumerate(TW_SOURCES[:5])
        ]
        intl_specs = [
            # (sid, score, kind, continent, cat_idx, hollow)
            ("govuk", 2, "indirect", "Europe", 0, False),
            ("eu_commission", 3, "direct", "Europe", 1, True),   # 空話
            ("beehive", 2, "indirect", "Oceania", 2, False),
            ("global_voices", 0, "none", "Global", 3, False),
            ("nasa", 1, "indirect", "North America", 4, False),
            ("state_dept", 2, "direct", "North America", 5, False),
        ]
        intl = [
            pub_story(10 + j, "international", sid=sid, score=score,
                      kind=kind, continent=cont, hollow=hollow,
                      category_zh=CATEGORIES_ZH[cat_idx])
            for j, (sid, score, kind, cont, cat_idx, hollow)
            in enumerate(intl_specs)
        ]
        spares = [
            pub_story(30, "international", sid="noaa", score=2,
                      kind="indirect", continent="North America",
                      category_zh=CATEGORIES_ZH[6]),
            pub_story(31, "international", sid="dol", score=0,
                      kind="none", continent="North America",
                      category_zh=CATEGORIES_ZH[0]),
        ]
        result = un.early_composition_check(tw + intl, spares, today_str=TODAY)
        self.assertEqual(result["checked"], 6)
        self.assertEqual(result["evidence_failed"], 1)
        self.assertEqual(
            [s["sourceId"] for s in result["held"]], ["eu_commission"])
        self.assertNotIn("eu_commission",
                         [s["sourceId"] for s in result["kept"]])
        self.assertEqual(len(result["kept"]), 5 + 5)
        # 剔除後配比仍組得起來（0 分 1 則、洲別 ≥3、類別 ≥5）。
        self.assertEqual(result["composition_errors"], [])
        # 備選可用數：只計國際且分數 ≥1（noaa 計、dol 不計）。
        self.assertEqual(result["spares_available"], 1)
        self.assertEqual(result["skipped_checks"],
                         list(un.EARLY_SKIPPED_CHECKS))
        # 輸入不得被修改。
        self.assertEqual(len(intl), 6)


# -------------------------------------- (1b) main 處置接線：空話進暫存
class EarlyHoldingWiringTests(MainFlowBase):
    def test_held_story_saved_with_reason_code_and_class(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "govuk", "security"),
            cand(101, "eu_commission", "energy"),
            cand(102, "beehive", "finance"),
            cand(103, "global_voices", "tech"),
            cand(104, "nasa", "health"),
            cand(105, "state_dept", "climate"),
            cand(106, "dol", "culture"),
        ]
        articles = tw + intl_selected
        stories = tw_items(tw)
        specs = [(2, "indirect"), (2, "indirect"), (3, "direct"),
                 (0, "none"), (0, "none"), (2, "indirect"), (2, "indirect")]
        for article, (score, kind) in zip(intl_selected, specs):
            stories.append(model_item(article, score=score, kind=kind))

        real_check = un.early_composition_check

        def stub_check(enriched, spares, *, today_str):
            result = real_check(enriched, spares, today_str=today_str)
            kept, held = [], list(result["held"])
            for story in result["kept"]:
                if story.get("sourceId") == "dol":
                    held.append(story)
                else:
                    kept.append(story)
            result["kept"] = kept
            result["held"] = held
            result["evidence_failed"] = len(held)
            result["composition_errors"] = []
            return result

        rc, _supp, _spy, save_mock, out, payload = self.run_main(
            articles=articles,
            generated=generated_payload(stories, []),
            extra_patches=(mock.patch.object(
                un, "early_composition_check", side_effect=stub_check),))
        self.assertEqual(rc, 0)  # 剔除後照常出刊
        # 存暫存：原因碼與類別正確、只存被剔除的那一則。
        save_mock.assert_called_once()
        call = save_mock.call_args
        self.assertEqual([s["sourceId"] for s in call.args[0]], ["dol"])
        self.assertEqual(call.kwargs["reason"], "early_evidence_hollow")
        self.assertEqual(call.kwargs["reason_class"], "evidence_hollow")
        # 出刊名單不含被剔除的稿，其餘 13 則都在。
        published_ids = [s["sourceId"] for s in payload["newsList"]]
        self.assertNotIn("dol", published_ids)
        self.assertEqual(len(published_ids), 13)
        self.assertIn("證據不合格 1 則", out)


# --------------------------- (2) 0 分恰好 3 則：早驗以嚴格上限提早救援
class EarlyRescueTests(MainFlowBase):
    def _three_zero_fixture(self):
        tw = tw_candidates()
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
        stories = tw_items(tw)
        specs = [(0, "none"), (0, "none"), (0, "none"),
                 (2, "indirect"), (3, "direct"), (2, "indirect"),
                 (2, "indirect")]
        for article, (score, kind) in zip(intl_selected, specs):
            stories.append(model_item(article, score=score, kind=kind))
        spares = [model_item(spare_articles[0], score=2, kind="indirect",
                             importance=4)]
        return articles, generated_payload(stories, spares)

    def test_three_zeros_trigger_early_rescue_with_strict_cap(self):
        articles, generated = self._three_zero_fixture()
        rc, supp, reselect_spy, _save, out, payload = self.run_main(
            articles=articles, generated=generated)
        self.assertEqual(rc, 0)
        # 3 則 0 分：未證明上限已統一為 2（2027-01-01 地基步，
        # 舊制 validate 3／gate 2 雙制廢止），兩道門檻都會擋——
        # 早驗判定組不起來並提早換選。
        self.assertEqual(reselect_spy.call_count, 1)  # 只在早驗跑一次
        supp.assert_not_called()  # 換選就解，不必補稿
        stats = [line for line in out.splitlines() if "早驗統計" in line]
        self.assertEqual(len(stats), 1)
        self.assertIn("配比組不起來", stats[0])
        self.assertIn("救援提早啟動、救回", stats[0])
        # 終驗沒有再擋下（早驗已救回）：不該出現終驗擋下字樣。
        self.assertNotIn("未通過發布門檻", out)
        self.assertNotIn("未通過完整編輯驗證", out)
        intl = [s for s in payload["newsList"]
                if s["zone"] == "international"]
        zeros = [s for s in intl
                 if un.taiwan_relation_score(s) == 0]
        self.assertLessEqual(len(zeros), 2)

    def test_supplement_at_most_once_across_early_and_terminal(self):
        # 0 分 5 則、備選空、補稿回空：早驗救援失敗後，終驗不得
        # 重跑救援——整程 reselect 1 次、supplement 1 次、保留上一版。
        tw = tw_candidates()
        intl_selected = [
            cand(100, "nasa", "health"),
            cand(101, "govuk", "security"),
            cand(102, "eu_commission", "energy"),
            cand(103, "beehive", "finance"),
            cand(104, "global_voices", "tech"),
            cand(105, "dol", "climate"),
        ]
        intl_unused = [
            cand(106, "noaa", "security"),
            cand(107, "beehive", "energy"),
            cand(108, "state_dept", "finance"),
        ]
        articles = tw + intl_selected + intl_unused
        stories = tw_items(tw)
        specs = [(2, "indirect", 3), (0, "none", 1), (0, "none", 2),
                 (0, "none", 3), (0, "none", 4), (0, "none", 5)]
        for article, (score, kind, imp) in zip(intl_selected, specs):
            stories.append(model_item(
                article, score=score, kind=kind, importance=imp))
        rc, supp, reselect_spy, save_mock, out, _payload = self.run_main(
            articles=articles,
            generated=generated_payload(stories, []),
            supplement_side=lambda *a, **k: [])
        self.assertEqual(rc, 1)  # 保留上一版
        supp.assert_called_once()
        self.assertEqual(reselect_spy.call_count, 1)
        save_mock.assert_called()  # 被擋稿件進暫存區
        stats = [line for line in out.splitlines() if "早驗統計" in line]
        self.assertIn("救援提早啟動、未救回", stats[0])


# --------------------------------------- (3) 整批乾淨時早驗 no-op
class EarlyNoOpTests(MainFlowBase):
    VOLATILE = {"updatedAt", "accessedAt", "durationSeconds",
                "duration_seconds"}

    def _strip(self, obj):
        if isinstance(obj, dict):
            return {k: self._strip(v) for k, v in obj.items()
                    if k not in self.VOLATILE}
        if isinstance(obj, list):
            return [self._strip(v) for v in obj]
        if isinstance(obj, str):
            # 報告 markdown 裡嵌的實測耗時（如表格格 "| 0.1 |"）是量測值，
            # 兩次 run_main 落在不同 0.1 秒桶就會假性不一致（實測抓到
            # 0.1 vs 0.0 的 flake），比對前正規化成固定字串。
            return re.sub(r"\|\s*\d+\.\d+\s*\|", "| <elapsed> |", obj)
        return obj

    def test_clean_batch_output_identical_with_and_without_early_check(self):
        tw = tw_candidates()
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
        stories = tw_items(tw)
        specs = [(2, "indirect"), (2, "indirect"), (3, "direct"),
                 (0, "none"), (2, "indirect"), (2, "indirect"),
                 (3, "direct")]
        for article, (score, kind) in zip(intl_selected, specs):
            stories.append(model_item(article, score=score, kind=kind))
        spares = [model_item(spare_articles[0], score=2, kind="indirect")]
        generated = generated_payload(stories, spares)

        rc1, _s1, _r1, _save1, _o1, payload_real = self.run_main(
            articles=articles, generated=copy.deepcopy(generated))

        def noop_check(enriched, spares, *, today_str):
            return {"kept": list(enriched), "held": [], "checked": 0,
                    "evidence_failed": 0, "composition_errors": [],
                    "spares_available": 0,
                    "skipped_checks": list(un.EARLY_SKIPPED_CHECKS)}

        rc2, _s2, _r2, _save2, _o2, payload_noop = self.run_main(
            articles=articles, generated=copy.deepcopy(generated),
            extra_patches=(mock.patch.object(
                un, "early_composition_check", side_effect=noop_check),))
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual(
            json.dumps(self._strip(payload_real), sort_keys=True,
                       ensure_ascii=False),
            json.dumps(self._strip(payload_noop), sort_keys=True,
                       ensure_ascii=False))


# --------------------------------------- (4) 暫存原因類別撈回規則
class HoldingReasonClassTests(unittest.TestCase):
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

    def test_evidence_hollow_not_retrievable_composition_is(self):
        evidence = pub_story(1, "international", sid="govuk", score=3,
                             kind="direct", continent="Europe",
                             category_zh=CATEGORIES_ZH[0])
        composition = pub_story(2, "international", sid="nasa", score=0,
                                kind="none", continent="North America",
                                category_zh=CATEGORIES_ZH[1])
        derived_evidence = pub_story(
            3, "international", sid="beehive", score=2, kind="indirect",
            continent="Oceania", category_zh=CATEGORIES_ZH[2])
        un.save_to_holding([evidence], reason="early_evidence_hollow",
                           reason_class="evidence_hollow",
                           today_str=TODAY, slot="07:00", now=NOW)
        un.save_to_holding([composition],
                           reason="編輯驗證擋下：國際區 0 分過多",
                           today_str=TODAY, slot="07:00", now=NOW)
        un.save_to_holding(
            [derived_evidence],
            reason="編輯驗證擋下：第2則台灣影響無具體傳導路徑（模板推論）",
            today_str=TODAY, slot="07:00", now=NOW)
        # 舊格式條目（無 reasonClass 欄位）直接寫檔，視為可撈回。
        legacy = pub_story(4, "international", sid="dol", score=1,
                           kind="indirect", continent="North America",
                           category_zh=CATEGORIES_ZH[3])
        entries = json.loads(self.holding_path.read_text(encoding="utf-8"))
        entries.append({
            "savedAt": NOW.isoformat(timespec="seconds"),
            "editionDate": TODAY, "slot": "07:00",
            "reason": "舊格式", "story": legacy,
        })
        self.holding_path.write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8")

        by_id = {e["story"]["sourceId"]: e
                 for e in json.loads(
                     self.holding_path.read_text(encoding="utf-8"))}
        self.assertEqual(by_id["govuk"]["reasonClass"], "evidence_hollow")
        self.assertEqual(by_id["nasa"]["reasonClass"],
                         "composition_overflow")
        self.assertEqual(by_id["beehive"]["reasonClass"],
                         "evidence_hollow")
        self.assertNotIn("reasonClass", by_id["dol"])

        retrieved = {s["sourceId"]
                     for s in un.load_holding_candidates(TODAY)}
        self.assertEqual(retrieved, {"nasa", "dol"})


# --------------------------------------- (5) 早驗統計日誌欄位齊全
class EarlyStatsLogTests(MainFlowBase):
    def test_stats_line_fields_complete(self):
        tw = tw_candidates()
        intl_selected = [
            cand(100, "govuk", "security"),
            cand(101, "eu_commission", "energy"),
            cand(102, "beehive", "finance"),
            cand(103, "global_voices", "tech"),
            cand(104, "nasa", "health"),
            cand(105, "state_dept", "climate"),
            cand(106, "dol", "culture"),
        ]
        articles = tw + intl_selected
        stories = tw_items(tw)
        specs = [(2, "indirect"), (2, "indirect"), (3, "direct"),
                 (0, "none"), (2, "indirect"), (2, "indirect"),
                 (3, "direct")]
        for article, (score, kind) in zip(intl_selected, specs):
            stories.append(model_item(article, score=score, kind=kind))
        rc, _supp, _spy, _save, out, _payload = self.run_main(
            articles=articles,
            generated=generated_payload(stories, []))
        self.assertEqual(rc, 0)
        stats = [line for line in out.splitlines()
                 if line.startswith("INFO: 早驗統計：")]
        self.assertEqual(len(stats), 1)
        line = stats[0]
        for needle in ("檢查 7 則", "證據不合格 0 則",
                       "原因碼：early_evidence_hollow",
                       "配比組得起來", "救援未啟動", "備選可用 0 則",
                       "未跑檢查：", "歷史去重對帳",
                       "enrich 後全量複核", "發布前建置檢查"):
            self.assertIn(needle, line)


if __name__ == "__main__":
    unittest.main()
