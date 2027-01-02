"""第 1 步・地基（2027-01-01 定案版）：硬限制單一設定來源、單一
計數函式、影響三態、story_id／story_key 單一出處。

釘住的行為：
- PUBLICATION_RULES 是唯一數值來源，各模組的常數都由它派生。
- 無影響（未證明）上限兩道門檻統一為 2，計數走同一個函式，
  降級模板稿（證據不足）也計入——2027-01-01 早版雙制並存的
  事故不准重演。
- taiwan_relation_score 與 story_key 全系統一份實作：update_news
  與 save_records 的同名函式只是委託，結果必須與 redesign_rules
  完全一致。
"""
import unittest

import redesign_rules as rr
import save_records
import update_news as un


def _intl(source_id, kind, score_marker="absent", degraded=False):
    story = {
        "sourceId": source_id,
        "region": "US",
        "zone": "international",
        "url": f"https://example.com/{source_id}",
        "impact": {"kind": kind, "relevant": kind != "none",
                   "zh": "說明文字", "en": "note"},
    }
    if score_marker != "absent":
        story["taiwanScore"] = score_marker
    if degraded:
        story["_degraded"] = True
        story["impact"] = {"kind": "none", "relevant": False, "zh": "", "en": ""}
    return story


def _tw():
    return {"sourceId": "tw_ey", "region": "TW", "zone": "taiwan",
            "impact": {"kind": "local", "relevant": True,
                       "zh": "在地影響", "en": "local impact"}}


class PublicationRulesTest(unittest.TestCase):
    def test_rules_values(self):
        self.assertEqual(rr.PUBLICATION_RULES["zone_story_target"], 7)
        self.assertEqual(rr.PUBLICATION_RULES["zone_story_min"], 4)
        self.assertEqual(rr.PUBLICATION_RULES["max_no_relation"], 2)
        self.assertEqual(rr.PUBLICATION_RULES["max_per_zone_source"], 2)
        self.assertEqual(rr.PUBLICATION_RULES["max_per_zone_category"], 2)
        self.assertEqual(rr.PUBLICATION_RULES["min_categories"], 5)
        self.assertEqual(rr.PUBLICATION_RULES["min_continents"], 3)

    def test_nasa_rule_value(self):
        self.assertEqual(rr.PUBLICATION_RULES["max_nasa_per_edition"], 1)
        self.assertEqual(un.MAX_NASA_PER_EDITION, 1)

    def test_rules_immutable(self):
        # A5 防誤改：執行期賦值必須失敗，改數值只能改定義處。
        with self.assertRaises(TypeError):
            rr.PUBLICATION_RULES["max_no_relation"] = 99
        self.assertEqual(rr.PUBLICATION_RULES["max_no_relation"], 2)

    def test_constants_derive_from_rules(self):
        self.assertEqual(rr.ZONE_STORY_TARGET, rr.PUBLICATION_RULES["zone_story_target"])
        self.assertEqual(rr.ZONE_STORY_MIN, rr.PUBLICATION_RULES["zone_story_min"])
        self.assertEqual(rr.MAX_PER_ZONE_SOURCE, rr.PUBLICATION_RULES["max_per_zone_source"])
        self.assertEqual(rr.MAX_PER_ZONE_CATEGORY, rr.PUBLICATION_RULES["max_per_zone_category"])
        self.assertEqual(un.ZONE_STORY_TARGET, rr.ZONE_STORY_TARGET)
        self.assertEqual(un.ZONE_STORY_MIN, rr.ZONE_STORY_MIN)
        self.assertEqual(un.MAX_SOURCE_PER_ZONE, rr.MAX_PER_ZONE_SOURCE)
        self.assertEqual(un.MAX_CATEGORY_PER_ZONE, rr.MAX_PER_ZONE_CATEGORY)
        self.assertEqual(un.MAX_NO_TAIWAN_RELATION, 2)
        self.assertEqual(un.PUBLISH_GATE_MAX_NO_RELATION, 2)

    def test_audit_quarantine_is_outside_repo(self):
        self.assertEqual(rr.AUDIT_QUARANTINE["kind"], "github_actions_artifact")
        self.assertIn("artifact_name", rr.AUDIT_QUARANTINE)


class ImpactStateTest(unittest.TestCase):
    def test_proven(self):
        self.assertEqual(rr.impact_state(_intl("nasa", "direct", 2)), "proven")
        self.assertEqual(rr.impact_state(_intl("nasa", "indirect")), "proven")

    def test_none(self):
        self.assertEqual(rr.impact_state(_intl("nasa", "none")), "none")
        self.assertEqual(rr.impact_state(_intl("nasa", "none", 0)), "none")

    def test_insufficient(self):
        self.assertEqual(rr.impact_state(_intl("nasa", "none", degraded=True)), "insufficient")
        self.assertEqual(rr.impact_state(_intl("nasa", "direct", "bad")), "insufficient")
        bare = {"sourceId": "nasa", "region": "US", "zone": "international"}
        self.assertEqual(rr.impact_state(bare), "insufficient")

    def test_taiwan_not_applicable(self):
        self.assertIsNone(rr.impact_state(_tw()))

    def test_count_unproven(self):
        stories = [
            _intl("nasa", "direct", 2),          # proven
            _intl("state_dept", "indirect"),     # proven
            _intl("govuk", "none"),              # none
            _intl("dol", "none", 0),             # none
            _intl("eu", "none", degraded=True),  # insufficient（計入）
            _tw(),                               # 不計
        ]
        self.assertEqual(rr.count_unproven_international(stories), 3)

    def test_count_unproven_skips_taiwan_and_unknown_zone(self):
        # A1：呼叫端傳入集合不一（validate 傳全集、gate 傳國際子集），
        # 函式自己過濾——台灣區稿混入不計、分區無證據（未知）的稿
        # 不默默計入。
        taiwan_none = {"sourceId": "tw_ey", "region": "TW",
                       "zone": "taiwan",
                       "impact": {"kind": "none", "relevant": False,
                                  "zh": "", "en": ""}, "taiwanScore": 0}
        unknown = {"sourceId": "mystery_wire",
                   "impact": {"kind": "none", "relevant": False,
                              "zh": "", "en": ""}, "taiwanScore": 0}
        known_intl = _intl("govuk", "none")
        self.assertEqual(
            rr.count_unproven_international(
                [taiwan_none, unknown, known_intl]), 1)
        self.assertEqual(rr.count_unproven_international([unknown]), 0)


class PublishGateUnifiedCapTest(unittest.TestCase):
    def _gate_errors(self, intl_stories):
        stories = [_tw() for _ in range(4)] + intl_stories
        return rr.publish_gate(stories)

    def test_three_unproven_blocked_at_two(self):
        intl = [_intl("nasa", "direct", 2), _intl("state_dept", "indirect"),
                _intl("govuk", "none"), _intl("dol", "none"), _intl("eu", "none")]
        errors = self._gate_errors(intl)
        self.assertTrue(any("超過上限2則" in e for e in errors), errors)

    def test_two_unproven_passes_cap(self):
        intl = [_intl("nasa", "direct", 2), _intl("state_dept", "indirect"),
                _intl("noaa", "direct", 3), _intl("govuk", "none"),
                _intl("dol", "none")]
        errors = self._gate_errors(intl)
        self.assertFalse(any("超過上限" in e for e in errors), errors)

    def test_degraded_not_counted_toward_cap(self):
        # 2027-01-02 退回包：publish_gate 計數還原 #82 合併前
        # 公式——降級稿不計（舊規則）；2 則 none 恰在上限內。
        # 註：publish_gate 收到的是 enrich 後的稿，降級標記在該
        # 階段的欄位名是 "degraded"（_intl 的 _degraded 是寫稿形狀）。
        eu = _intl("eu", "none", degraded=True)
        eu["degraded"] = True
        intl = [_intl("nasa", "direct", 2), _intl("state_dept", "indirect"),
                _intl("govuk", "none"), _intl("dol", "none"),
                eu]
        errors = self._gate_errors(intl)
        self.assertFalse(any("超過上限" in e for e in errors), errors)


class ValidateUnifiedCapTest(unittest.TestCase):
    PATH_ZH = "透過國際貿易市場價格傳導，影響台灣進口成本。"
    PATH_EN = "Transmitted to Taiwan through trade market prices and import costs."

    def _story(self, source_id, zone, url, cat, continent, kind, score):
        if kind == "local":
            impact = {"kind": "local", "relevant": True,
                      "zh": "影響台灣民眾生活。", "en": "Affects daily life in Taiwan."}
        elif kind == "none":
            impact = {"kind": "none", "relevant": False, "zh": "", "en": ""}
        else:
            impact = {"kind": kind, "relevant": True,
                      "zh": self.PATH_ZH, "en": self.PATH_EN}
        story = {"sourceId": source_id, "zone": zone, "url": url,
                 "category": {"zh": cat}, "continent": continent,
                 "country": "", "impact": impact,
                 "title": {"zh": "測試標題", "en": "Test title"},
                 "summary": {"zh": "", "en": ""},
                 "content": {"zh": "", "en": ""}}
        if score is not None:
            story["taiwanScore"] = score
        return story

    def _edition(self, zero_count):
        tw = [
            self._story("tw_ey", "taiwan", "https://www.ey.gov.tw/Page/1", "安全與外交", "Asia", "local", None),
            self._story("moea", "taiwan", "https://www.moea.gov.tw/MNS/1", "能源與物價", "Asia", "local", None),
            self._story("nstc", "taiwan", "https://www.nstc.gov.tw/1", "科技與供應鏈", "Asia", "local", None),
            self._story("moa", "taiwan", "https://www.moa.gov.tw/1", "健康與社會", "Asia", "local", None),
        ]
        intl = [
            self._story("nasa", "international", "https://www.nasa.gov/1", "科技與供應鏈", "North America", "direct", 2),
            self._story("state_dept", "international", "https://www.state.gov/1", "安全與外交", "North America", "indirect", 1),
            self._story("beehive", "international", "https://www.beehive.govt.nz/1", "文化與生活", "Oceania", "indirect", 1),
        ]
        zeros = [
            self._story("govuk", "international", "https://www.gov.uk/1", "健康與社會", "Europe", "none", 0),
            self._story("dol", "international", "https://www.dol.gov/1", "金融與貿易", "North America", "none", 0),
            self._story("eu_commission", "international", "https://ec.europa.eu/1", "能源與物價", "Europe", "none", 0),
        ]
        return tw + intl + zeros[:zero_count]

    def test_three_zeros_rejected_at_cap_two(self):
        with self.assertRaises(un.ImpactCountError) as ctx:
            un.validate_editorial_set(self._edition(3), allow_degraded=False)
        self.assertIn("上限2", str(ctx.exception))

    def test_two_zeros_passes(self):
        un.validate_editorial_set(self._edition(2), allow_degraded=False)


class SingleImplementationTest(unittest.TestCase):
    CASES = [
        {"taiwanScore": 3, "impact": {"kind": "none"}},
        {"taiwanScore": 0, "impact": {"kind": "direct"}},
        {"taiwanScore": True, "impact": {"kind": "direct"}},
        {"taiwanScore": 9, "impact": {"kind": "direct"}},
        {"impact": {"kind": "indirect"}},
        {"impact": {"kind": "none"}},
        {"impact": {"kind": "local"}},
        {"impact": "broken"},
        {},
        "not-a-dict",
    ]

    def test_score_parity(self):
        for case in self.CASES:
            self.assertEqual(un.taiwan_relation_score(case),
                             rr.taiwan_relation_score(case), case)

    def test_story_key_parity(self):
        samples = [
            {"sourceId": " nasa ", "url": " https://x "},
            {"sourceId": "govuk", "url": "https://www.gov.uk/a"},
            {},
            "not-a-dict",
        ]
        for s in samples:
            self.assertEqual(un._story_key(s), rr.story_key(s), s)
            self.assertEqual(save_records.story_key(s), rr.story_key(s), s)

    def test_story_id_stable_and_distinct(self):
        a = {"sourceId": "nasa", "url": "https://www.nasa.gov/a/"}
        b = {"sourceId": "nasa", "url": "https://www.nasa.gov/a"}
        c = {"sourceId": "nasa", "url": "https://www.nasa.gov/b"}
        self.assertEqual(rr.story_id(a), rr.story_id(b))
        self.assertNotEqual(rr.story_id(a), rr.story_id(c))
        self.assertTrue(rr.story_id(a).startswith("u:"))
        t = {"title": {"zh": "標題", "en": "Title"}}
        self.assertTrue(rr.story_id(t).startswith("t:"))
        self.assertEqual(rr.story_id({}), "")

    def test_story_id_url_case_and_fragment(self):
        # A2：path 只差大小寫 → 不同 ID（伺服器可能分大小寫）；
        # fragment 不同 → 同 ID；scheme／host 大小寫 → 同 ID。
        lower = {"url": "https://www.nasa.gov/News/Story?A=1"}
        path_case = {"url": "https://www.nasa.gov/news/story?A=1"}
        frag = {"url": "https://www.nasa.gov/News/Story?A=1#section"}
        host_case = {"url": "HTTPS://WWW.NASA.GOV/News/Story?A=1"}
        query_case = {"url": "https://www.nasa.gov/News/Story?a=1"}
        self.assertNotEqual(rr.story_id(lower), rr.story_id(path_case))
        self.assertNotEqual(rr.story_id(lower), rr.story_id(query_case))
        self.assertEqual(rr.story_id(lower), rr.story_id(frag))
        self.assertEqual(rr.story_id(lower), rr.story_id(host_case))

    def test_story_id_title_nfc(self):
        # A2：標題 fallback 做 Unicode NFC——組合字元與預組字元同 ID。
        composed = {"title": {"zh": "caf\u00e9新聞"}}
        decomposed = {"title": {"zh": "cafe\u0301新聞"}}
        self.assertEqual(rr.story_id(composed), rr.story_id(decomposed))


class CrossGateSameScaleTest(unittest.TestCase):
    """A6 交叉測試：同一批國際區稿（未證明 0/1/2/3 則）分別進
    validate_editorial_set 與 publish_gate 正常路徑，斷言 0–2 兩邊
    都放行（就本上限而言）、3 兩邊都拒——證明兩道門檻同一把尺。

    註：validate 的 allow_degraded 與 publish_gate 的
    strict_impact_path 是「檢查路徑」差異（降級版豁免、影響路徑
    嚴格度），不是計數口徑差異；本測試用非降級稿＋有具體路徑的
    有影響稿，讓兩旗標不介入，單獨驗計數同尺。"""

    def _edition(self, zero_count):
        builder = ValidateUnifiedCapTest("test_two_zeros_passes")
        edition = builder._edition(zero_count)
        # zero_count 小時國際區不足下限 4 則，補有影響稿墊到 5 則，
        # 讓本測試單獨驗上限、不被則數下限干擾。
        pads = [
            builder._story("noaa", "international", "https://www.noaa.gov/1",
                           "氣候與災害", "North America", "indirect", 1),
            builder._story("nsf", "international", "https://www.nsf.gov/1",
                           "科技與供應鏈", "North America", "indirect", 1),
        ]
        edition.extend(pads[:max(0, 2 - zero_count)])
        return edition

    def test_zero_to_two_pass_both_three_rejected_both(self):
        for zero_count in (0, 1, 2, 3):
            edition = self._edition(zero_count)
            if zero_count <= 2:
                un.validate_editorial_set(edition, allow_degraded=False)
            else:
                with self.assertRaises(un.ImpactCountError):
                    un.validate_editorial_set(edition, allow_degraded=False)
            gate_errors = rr.publish_gate(edition)
            cap_errors = [e for e in gate_errors
                          if "無台灣影響" in e and "超過上限" in e]
            if zero_count <= 2:
                self.assertFalse(cap_errors, (zero_count, gate_errors))
            else:
                self.assertTrue(cap_errors, (zero_count, gate_errors))


if __name__ == "__main__":
    unittest.main()
