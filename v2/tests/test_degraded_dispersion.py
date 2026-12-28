"""降級選稿分散修復（2026-12-26 站主批准）新增測試。

背景：v2 試跑第 3 版（18:00）國際區 GOV.UK 一家塞了 7 則、台灣區教育部
塞了 4 則，被集中度把關正確擋下——把關沒問題，壞的是降級選稿本身
不會分散，且同區降級標題大量重複。本檔驗證產生端修復：

- 降級補選在選稿時即遵守每區每來源 ≤2、每區每分類 ≤2（計入 AI 稿）。
- 降級中文標題同區不重複；組不出不重複標題的候選略過不選。
- 分散後不足最低 4 則就照實不可出刊，不破上限湊數。

全部使用假 provider，不呼叫網路、不呼叫 Gemini、不產生費用。
"""
import json
import unittest
from datetime import datetime, timezone

from transbrief_v2.ai_content import (
    AIError, ModelPolicy, generate_zone, template_fill, zone_cap_errors,
)

NOW = datetime(2026, 12, 26, 18, 5, tzinfo=timezone.utc)
EDITION = "2026-12-26-1800"


def make_source(source_id, *, zone="international", name_zh="測試來源"):
    host = f"{source_id}.example.gov"
    return {
        "schemaVersion": "2.0", "sourceId": source_id,
        "name": {"zh": name_zh, "en": f"Source {source_id}"}, "zone": zone,
        "feedUrl": f"https://{host}/feed", "allowedHosts": [host],
        "license": {"level": "green", "usage": "summary",
                    "url": f"https://{host}/license", "attribution": f"資料來源：{name_zh}",
                    "verifiedAt": "2026-12-01T00:00:00+08:00", "expiresAt": None},
        "enabled": True,
    }


def make_candidate(source_id, idx, *, zone="international", title, summary,
                   published="2026-12-26T06:00:00+08:00"):
    host = f"{source_id}.example.gov"
    return {
        "schemaVersion": "2.0", "candidateId": f"{source_id}-{idx}",
        "sourceId": source_id, "sourceIndex": idx, "zone": zone,
        "originalTitle": title, "originalSummary": summary,
        "originalUrl": f"https://{host}/news/{idx}",
        "publishedAt": published, "fetchedAt": "2026-12-26T06:15:00+08:00",
        "licenseLevel": "green", "dedupeKey": f"k-{source_id}-{idx}",
    }


class DeadProvider:
    """AI 完全沒回應（一直 503），整區走降級路徑。"""

    def generate(self, *, model, prompt, timeout):
        raise AIError("busy", status=503)


def policy():
    return ModelPolicy(models=["m1"], max_attempts_per_story=1,
                       backoff_seconds=(0,), sleep=lambda s: None)


def source_counts(stories):
    counts = {}
    for s in stories:
        counts[s["sourceId"]] = counts.get(s["sourceId"], 0) + 1
    return counts


def category_counts(stories):
    counts = {}
    for s in stories:
        zh = s["category"]["zh"]
        counts[zh] = counts.get(zh, 0) + 1
    return counts


# 試跑第 3 版情境：國際池被 GOV.UK 大量佔據（10 則），混入其他來源若干。
GOVUK_TITLES = [
    ("Government announces new defence funding", "The government announced new defence funding for the armed forces."),
    ("New trade deal signed with partners", "A new trade deal was signed, officials said."),
    ("Energy bills support scheme extended", "The energy bills support scheme was extended for households."),
    ("Health service waiting lists fall", "Health service waiting lists fell again, figures show."),
    ("Storm warning issued for coastal areas", "A storm warning was issued for coastal areas this weekend."),
    ("Chip exports rise as technology demand grows", "Chip exports rose as technology demand grew, data show."),
    ("Culture funding for museums announced", "Culture funding for museums was announced by the department."),
    ("Government publishes farming update", "The government published an update on farming support."),
    ("New security review launched", "A new security review was launched by the government."),
    ("Market reaction to budget statement", "Markets reacted to the budget statement on Tuesday."),
]
OTHER_INTL = [
    ("nasa", "NASA announces new moon mission", "NASA announced a new moon mission with partners."),
    ("nasa", "NASA telescope finds 3 distant planets", "A NASA telescope found distant planets, scientists said."),
    ("noaa", "NOAA issues storm outlook for the season", "NOAA issued its storm outlook for the season."),
    ("state", "State department trade briefing on Asia policy", "The state department briefed reporters on trade and Asia policy."),
    ("dol", "Labor department reports energy jobs data", "The labor department reported new energy jobs data."),
]


def trial3_international_pool():
    sources = {"govuk": make_source("govuk", name_zh="英國政府")}
    cands = [make_candidate("govuk", i + 1, title=t, summary=s)
             for i, (t, s) in enumerate(GOVUK_TITLES)]
    for sid, title, summary in OTHER_INTL:
        if sid not in sources:
            sources[sid] = make_source(sid, name_zh=f"來源{sid}")
        idx = sum(1 for c in cands if c["sourceId"] == sid) + 1
        cands.append(make_candidate(sid, idx, title=title, summary=summary))
    return cands, sources


class SourceMonopolyTests(unittest.TestCase):
    def test_govuk_monopoly_capped_in_trial3_scenario(self):
        cands, sources = trial3_international_pool()
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="international", now=NOW)
        self.assertEqual(len(result.stories), 7, result.failures)
        self.assertTrue(result.publishable)
        counts = source_counts(result.stories)
        self.assertEqual(counts["govuk"], 2, counts)
        self.assertTrue(all(v <= 2 for v in counts.values()), counts)
        self.assertTrue(all(v <= 2 for v in category_counts(result.stories).values()),
                        category_counts(result.stories))
        self.assertEqual(zone_cap_errors(result.stories), [])
        titles = [s["title"]["zh"] for s in result.stories]
        self.assertEqual(len(titles), len(set(titles)), titles)

    def test_taiwan_ministry_monopoly_capped(self):
        # 試跑第 3 版台灣區情境：教育部塞 4 則。
        sources = {sid: make_source(sid, zone="taiwan", name_zh=name)
                   for sid, name in [("moe", "教育部"), ("ey", "行政院"),
                                     ("motc", "交通部"), ("moi", "內政部")]}
        pool = [
            ("moe", "教育部公布校園健康檢查措施", "教育部公布校園健康檢查措施，協助學校安排學生檢查。"),
            ("moe", "教育部說明課綱調整方向", "教育部說明課綱調整方向，新增科技領域課程內容。"),
            ("moe", "教育部推動閱讀計畫", "教育部推動閱讀計畫，鼓勵學生培養閱讀習慣。"),
            ("moe", "教育部公布教師甄選時程", "教育部公布教師甄選時程，歡迎符合資格者報名。"),
            ("ey", "行政院說明物價穩定措施", "行政院說明物價穩定措施，持續監控油價與民生用品價格。"),
            ("ey", "行政院公布交通建設進度", "行政院公布交通建設進度，帶動貿易物流效率提升。"),
            ("motc", "交通部公布連假疏運計畫", "交通部公布連假疏運計畫，提醒民眾留意氣候變化。"),
            ("motc", "交通部說明觀光推廣成果", "交通部說明觀光推廣成果，來台旅客持續成長。"),
            ("moi", "內政部公布住宅政策說明", "內政部公布住宅政策說明，強化社區安全與居住品質。"),
            ("moi", "內政部提醒防詐宣導", "內政部提醒民眾留意詐騙手法，遇可疑來電先查證。"),
        ]
        cands = [make_candidate(sid, i + 1, zone="taiwan", title=t, summary=s)
                 for i, (sid, t, s) in enumerate(pool)]
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="taiwan", now=NOW)
        self.assertEqual(len(result.stories), 7, result.failures)
        self.assertEqual(source_counts(result.stories)["moe"], 2)
        self.assertEqual(zone_cap_errors(result.stories), [])

    def test_single_source_only_pool_stays_below_minimum(self):
        # 候選池只有單一來源：分散後只能組出 2 則，照實不可出刊，
        # 不為了湊滿 4 則破上限。
        sources = {"govuk": make_source("govuk", name_zh="英國政府")}
        cands = [make_candidate("govuk", i + 1, title=t, summary=s)
                 for i, (t, s) in enumerate(GOVUK_TITLES)]
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="international", now=NOW)
        self.assertEqual(len(result.stories), 2)
        self.assertFalse(result.publishable)
        self.assertEqual(zone_cap_errors(result.stories), [])


class CategoryMonopolyTests(unittest.TestCase):
    def test_same_category_capped(self):
        sources = {sid: make_source(sid, zone="taiwan", name_zh=f"來源{sid}")
                   for sid in ("src-a", "src-b", "src-c", "src-d", "src-e")}
        tech = [
            ("src-a", "晶片廠宣布擴產計畫", "晶片廠宣布擴產計畫，帶動供應鏈訂單成長。"),
            ("src-b", "半導體設備訂單創新高", "半導體設備訂單創新高，廠商持續擴充產能因應。"),
            ("src-c", "科技大廠公布研發成果", "科技大廠公布研發成果，展示最新製程技術進展。"),
            ("src-d", "晶片設計公司發表新產品", "晶片設計公司發表新產品，主打低功耗高效能表現。"),
        ]
        others = [
            ("src-a", "關稅制度解說專文", "學者解說關稅制度的運作方式與歷史背景說明。"),
            ("src-b", "油價走勢分析說明", "分析師說明油價走勢的成因與後續觀察重點。"),
            ("src-c", "流感疫情趨緩說明", "流感疫情趨緩，就醫人數下降，量能恢復穩定。"),
            ("src-e", "文化節慶活動登場", "文化節慶活動登場，多場表演與市集同步舉行。"),
        ]
        cands = [make_candidate(sid, i + 1, zone="taiwan", title=t, summary=s)
                 for i, (sid, t, s) in enumerate(tech + others)]
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="taiwan", now=NOW)
        counts = category_counts(result.stories)
        self.assertLessEqual(counts.get("科技與供應鏈", 0), 2, counts)
        self.assertEqual(zone_cap_errors(result.stories), [])
        self.assertTrue(result.publishable)


GOOD_AI = {
    "category": {"zh": "健康與社會", "en": "Health and Society"}, "importance": 4,
    "title": {"zh": "政府宣布 2027 年新制補助 100 元",
              "en": "Government announces 100 subsidy from 2027"},
    "summary": {"zh": "政府宣布 2027 年起提供補助 100 元，民眾可依規定申請並留意期限。",
                "en": "The government will provide a subsidy of 100 from 2027; people may apply."},
    "content": {"zh": "政府宣布 2027 年起實施新制，每人補助 100 元，相關單位將公布申請方式與期限，民眾應備妥文件。",
                "en": "The government will start the scheme in 2027 with a subsidy of 100 per person and publish how to apply."},
    "impact": {"kind": "local", "relevant": True,
               "zh": "影響台灣民眾，2027 年起可領補助 100 元，應留意申請時間。",
               "en": "Affects people in Taiwan, who can receive 100 from 2027 and should note the timing."},
}


class DatedProvider:
    """publishedAt 為 2026-12-24 的候選一律 503（模擬該批 AI 失敗走降級），
    其餘回傳合格 AI 內容。"""

    def generate(self, *, model, prompt, timeout):
        if "2026-12-24" in prompt:
            raise AIError("busy", status=503)
        return json.dumps(GOOD_AI, ensure_ascii=False)


class PartialDegradedDispersionTests(unittest.TestCase):
    def test_degraded_fill_counts_ai_stories_toward_cap(self):
        sources = {sid: make_source(sid, zone="taiwan", name_zh=f"來源{sid}")
                   for sid in ("src-a", "src-b", "src-c")}
        ok_summary = "政府宣布 2027 年起補助 100 元，影響民眾。"
        ok_title = "政府宣布 2027 年新制，補助 100 元"
        cands = [
            make_candidate("src-a", 1, zone="taiwan", title=ok_title,
                           summary=ok_summary, published="2026-12-25T06:00:00+08:00"),
            make_candidate("src-a", 2, zone="taiwan", title=ok_title,
                           summary=ok_summary, published="2026-12-25T06:00:00+08:00"),
            # src-a 第三則 AI 失敗走降級：AI 稿已占同來源 2 則，降級不得再補。
            make_candidate("src-a", 3, zone="taiwan", title=ok_title,
                           summary=ok_summary, published="2026-12-24T06:00:00+08:00"),
            make_candidate("src-b", 1, zone="taiwan", title="油價調降公告",
                           summary="油價調降，民眾加油更便宜，詳見原文說明。",
                           published="2026-12-24T06:00:00+08:00"),
            make_candidate("src-c", 1, zone="taiwan", title="文化節慶活動登場",
                           summary="文化節慶活動登場，多場表演同步舉行慶祝。",
                           published="2026-12-24T06:00:00+08:00"),
        ]
        result = generate_zone(cands, sources, DatedProvider(), policy(),
                               edition_id=EDITION, zone="taiwan", now=NOW)
        self.assertEqual(len(result.stories), 4, result.failures)
        self.assertTrue(result.publishable)
        self.assertEqual(source_counts(result.stories)["src-a"], 2)
        a_stories = [s for s in result.stories if s["sourceId"] == "src-a"]
        self.assertTrue(all(s.get("generationMode") != "template_fallback"
                            for s in a_stories))
        degraded_ids = {d["candidateId"] for d in result.degraded}
        self.assertEqual(degraded_ids, {"src-b-1", "src-c-1"})
        a3_failures = [f for f in result.failures
                       if f["candidateId"] == "src-a-3"]
        self.assertEqual(len(a3_failures), 1)
        self.assertTrue(any("上限" in e for e in a3_failures[0]["errors"]),
                        a3_failures)


class DegradedTitleDedupeTests(unittest.TestCase):
    def test_fallback_titles_use_distinctive_info(self):
        src = make_source("govuk", name_zh="英國政府")
        c1 = make_candidate("govuk", 1, title="Security partnership with NASA announced",
                            summary="A security partnership was announced.")
        c2 = make_candidate("govuk", 2, title="Security funding of 500 million for police",
                            summary="Security funding was announced for police forces.")
        t1 = template_fill(c1, src)["title"]["zh"]
        t2 = template_fill(c2, src)["title"]["zh"]
        self.assertNotEqual(t1, t2)
        self.assertIn("NASA", t1)
        self.assertIn("500", t2)
        # 確定性：同一候選組題結果穩定。
        self.assertEqual(template_fill(c1, src)["title"]["zh"], t1)

    def test_zone_degraded_titles_all_unique(self):
        cands, sources = trial3_international_pool()
        extra = [
            ("nasa", "NASA announces 2028 Mars mission", "NASA announced a Mars mission for 2028."),
            ("state", "State department cultural exchange program", "A cultural exchange program was announced."),
        ]
        for sid, title, summary in extra:
            idx = sum(1 for c in cands if c["sourceId"] == sid) + 1
            cands.append(make_candidate(sid, idx, title=title, summary=summary))
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="international", now=NOW)
        titles = [s["title"]["zh"] for s in result.stories]
        self.assertEqual(len(titles), len(set(titles)), titles)
        self.assertTrue(result.publishable)

    def test_identical_title_candidate_skipped_not_duplicated(self):
        sources = {sid: make_source(sid, zone="taiwan", name_zh=f"來源{sid}")
                   for sid in ("src-a", "src-b", "src-c", "src-d")}
        dup_title = "行政院公布新措施"
        dup_summary = "行政院公布新措施，民眾可查詢原文了解細節與時程。"
        cands = [
            make_candidate("src-a", 1, zone="taiwan", title=dup_title, summary=dup_summary),
            # 與第一則完全同標題（不同來源）：降級標題會撞題，應略過換下一位。
            make_candidate("src-b", 1, zone="taiwan", title=dup_title, summary=dup_summary),
            make_candidate("src-b", 2, zone="taiwan", title="交通部公布疏運計畫",
                           summary="交通部公布疏運計畫，提醒民眾留意氣候變化與路況。"),
            make_candidate("src-c", 1, zone="taiwan", title="內政部提醒防詐宣導",
                           summary="內政部提醒民眾留意詐騙手法，維護社區安全。"),
            make_candidate("src-d", 1, zone="taiwan", title="文化節慶活動登場",
                           summary="文化節慶活動登場，多場表演與市集同步舉行慶祝。"),
        ]
        result = generate_zone(cands, sources, DeadProvider(), policy(),
                               edition_id=EDITION, zone="taiwan", now=NOW)
        titles = [s["title"]["zh"] for s in result.stories]
        self.assertEqual(len(titles), len(set(titles)), titles)
        self.assertEqual(titles.count(dup_title), 1)
        self.assertEqual(len(result.stories), 4)
        skipped = [f for f in result.failures if f["candidateId"] == "src-b-1"]
        self.assertEqual(len(skipped), 1)
        self.assertTrue(any("重複" in e for e in skipped[0]["errors"]), skipped)


if __name__ == "__main__":
    unittest.main()
