import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video.make_script import make_script, _truncate_clause, _dedup_body, _dedup_summary, _norm

def story(content=None, summary=None, **over):
    s = {"id": "n1", "title": {"zh": "台股油價新聞標題"},
         "summary": {"zh": summary or "台股今日上漲，油價維持凍漲，物價壓力趨緩。"},
         "content": {"zh": content or ("台股今日上漲，油價維持凍漲，物價壓力趨緩。"
                    "經濟部表示能源價格穩定有助企業成本控制，民眾日常支出也相對減輕，"
                    "市場關注後續通膨數據與央行政策動向，分析師認為短期波動仍須留意國際原油走勢，"
                    "同時提醒投資人注意風險分散與資金配置，避免追高殺低造成損失擴大。"
                    "政府部門也說明將持續監測國際能源價格與國內供需情形，必要時啟動穩定措施，"
                    "確保民生必需品供應無虞，並呼籲業者共同維護市場秩序，減少不必要的囤積與哄抬行為。")},
         "source": {"zh": "測試來源"}, "url": "https://example.com/news/1",
         "publishedAt": "2026-12-22T07:00:00+08:00"}
    s.update(over)
    return s

class MakeScriptTests(unittest.TestCase):
    def test_lines_text_consistent(self):
        s = make_script(story())
        self.assertEqual("".join(s["lines"]), s["text"])
        self.assertEqual(s["char_count"], len(s["text"]))
        self.assertTrue(205 <= s["char_count"] <= 250)
        self.assertTrue(s["text"].endswith("更多新聞，請看譯界簡報網站。"))

    def test_over_250_trimmed_consistent(self):
        long_content = "。".join(f"第{i}項市場觀察指出能源與物價變化影響企業營運成本及民眾消費意願" for i in range(20)) + "。"
        s = make_script(story(content=long_content))
        self.assertLessEqual(s["char_count"], 250)
        self.assertGreaterEqual(s["char_count"], 205)
        self.assertEqual("".join(s["lines"]), s["text"])
        self.assertEqual(s["lines"][-1], "更多新聞，請看譯界簡報網站。")

    def test_invalid_date_rejected(self):
        for bad in ("2026-13-40T99:99:99+08:00", "昨天", "2026/12/22"):
            with self.assertRaises(ValueError):
                make_script(story(publishedAt=bad))

    def test_missing_date_rejected(self):
        with self.assertRaises(ValueError):
            make_script(story(publishedAt=""))

    def test_summary_content_dedup(self):
        s = make_script(story())
        # 摘要句在內文重複出現，腳本中只應出現一次
        self.assertEqual(s["text"].count("台股今日上漲"), 1)

    def test_unsupported_impact_omitted(self):
        s = make_script(story(), taiwan_impact="台灣房價將因此大跌五成")
        self.assertNotIn("房價", s["text"])

    def test_supported_impact_kept_or_already_present(self):
        s = make_script(story(), taiwan_impact="油價維持凍漲")
        self.assertIn("油價維持凍漲", s["text"])
        self.assertEqual("".join(s["lines"]), s["text"])

    def test_source_fields_preserved(self):
        s = make_script(story())
        self.assertEqual(s["news_id"], "n1")
        self.assertEqual(s["source_name"], "測試來源")
        self.assertEqual(s["source_url"], "https://example.com/news/1")
        self.assertEqual(s["published_at"], "2026-12-22T07:00:00+08:00")

    def test_too_short_rejected(self):
        with self.assertRaises(ValueError):
            make_script(story(content="內容很短。", summary="摘要很短。"))

    def test_bad_url_rejected(self):
        for bad in ("notaurl", "ftp://example.com/x", "https://"):
            with self.assertRaises(ValueError):
                make_script(story(url=bad))

    def test_no_unsupported_content_added(self):
        s = make_script(story())
        for fabricated in ("保證獲利", "必漲", "獨家預測"):
            self.assertNotIn(fabricated, s["text"])

    def test_estimated_seconds_labelled(self):
        s = make_script(story())
        self.assertTrue(s["estimated_seconds_is_estimate"])
        self.assertIn("非實際", s["estimated_seconds_note"])

    def test_truncate_at_period_no_double_period(self):
        # 裁切位置剛好落在句號：不可產生「。。」
        result = _truncate_clause("一二三四五六七八九十。後面還有更多內容需要裁切掉", 12)
        self.assertFalse(result.endswith("。。"))
        self.assertTrue(result.endswith("。"))
        self.assertLessEqual(len(result), 12)

    def test_truncate_at_comma_and_semicolon(self):
        for punct in ("，", "；", "、", "："):
            result = _truncate_clause(f"一二三四五六七八九十{punct}後面還有更多內容需要裁切掉", 12)
            self.assertTrue(result.endswith("。"), result)
            self.assertFalse(result.endswith(punct + "。"), result)
            self.assertLessEqual(len(result), 12)

    def test_truncate_at_question_exclamation(self):
        result = _truncate_clause("一二三四五六七八九？！後面還有更多內容需要裁切掉", 12)
        self.assertFalse(result.endswith("？！。"))
        self.assertTrue(result.endswith("。"))
        self.assertNotIn("？", result[-3:])
        self.assertLessEqual(len(result), 12)

    def test_truncate_never_exceeds_budget(self):
        long_sentence = "市場觀察指出能源價格變化，" * 30 + "。"
        for budget in (2, 3, 4, 5, 6, 10, 12, 30, 60):
            result = _truncate_clause(long_sentence, budget)
            self.assertLessEqual(len(result), budget)
            self.assertFalse(result.endswith("。。"))
            if result:
                self.assertTrue(result.endswith("。"), result)

    def test_truncate_small_budgets_keep_period(self):
        # 小預算 2/3/4/5/6/10/12：非空結果保留句號、不超預算、
        # 不以逗號/分號等子句標點結尾
        sentence = "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸，後續還有更多內容。"
        for budget in (2, 3, 4, 5, 6, 10, 12):
            result = _truncate_clause(sentence, budget)
            self.assertTrue(result, budget)
            self.assertLessEqual(len(result), budget)
            self.assertTrue(result.endswith("。"), result)
            self.assertFalse(result.endswith(("，。", "；。", "、。" )), result)
            # 只要求不超過 budget，不要求長度一定等於 budget

    def test_truncate_insufficient_budget_returns_empty(self):
        # 預算不足以保留內容+句號時安全回傳空字串
        for budget in (0, 1):
            self.assertEqual(_truncate_clause("一二三四五。", budget), "")
        # 裁切後只剩標點亦回傳空字串，不產生只有句號的結果
        self.assertEqual(_truncate_clause("，。！？後續內容", 2), "")
        self.assertEqual(_truncate_clause("", 12), "")

    def test_truncate_exact_budget_unifies_period(self):
        # 原句長度剛好等於 budget，結尾 。！？ 均統一為單一句號
        for end in ("。", "！", "？"):
            sentence = "一二三四五六七八九十甲" + end
            result = _truncate_clause(sentence, len(sentence))
            self.assertEqual(result, "一二三四五六七八九十甲。")
            self.assertLessEqual(len(result), len(sentence))

    def test_truncate_within_budget_unifies_period(self):
        # 原句小於 budget 以 ！？ 結尾亦統一句號，內容完整保留
        for end in ("。", "！", "？", "？！", "，", ""):
            result = _truncate_clause("油價凍漲" + end, 12)
            self.assertEqual(result, "油價凍漲。")
            self.assertLessEqual(len(result), 12)

    def test_truncate_whitespace_and_punct_only_empty(self):
        for sentence in ("", "   ", "\t\n ", "。", "！？", "，。；：、", " 。！？ "):
            for budget in (2, 3, 4, 5, 6, 10, 12):
                self.assertEqual(_truncate_clause(sentence, budget), "")

    def test_truncate_all_budgets_period_and_limit(self):
        # budget 2/3/4/5/6/10/12：非空必以 。結尾且不超過 budget
        for sentence in ("一二三四五六七八九十甲乙丙！",
                         "一二三四五六七八九十甲乙丙？",
                         "短句！", "短句。"):
            for budget in (2, 3, 4, 5, 6, 10, 12):
                result = _truncate_clause(sentence, budget)
                self.assertLessEqual(len(result), budget)
                if result:
                    self.assertTrue(result.endswith("。"), result)
                    self.assertFalse(result.endswith(("。。", "！。", "？。")), result)

    def test_truncate_leading_whitespace_overlong(self):
        # 前置空白超長裁切：不保留前置空白，單一句號、不超 budget
        sentence = "   \t 一二三四五六七八九十甲乙丙丁戊己庚辛壬癸，後續還有更多內容需要裁切掉。"
        for budget in (2, 3, 4, 5, 6, 10, 12, 20):
            result = _truncate_clause(sentence, budget)
            self.assertTrue(result, budget)
            self.assertFalse(result[0].isspace(), result)
            self.assertTrue(result.endswith("。"), result)
            self.assertFalse(result.endswith(("。。", "，。", "；。")), result)
            self.assertLessEqual(len(result), budget)
        # 前置空白不佔預算：與無前置空白結果一致
        self.assertEqual(_truncate_clause("   一二三四五六七八九十甲乙丙丁。", 12),
                         _truncate_clause("一二三四五六七八九十甲乙丙丁。", 12))
        # 前置空白短句亦不保留空白
        self.assertEqual(_truncate_clause("  油價凍漲！", 12), "油價凍漲。")

    def test_over_250_no_duplicate_punct_and_consistent(self):
        long_content = "。".join(f"第{i}項市場觀察指出能源與物價變化，影響企業營運成本及民眾消費意願；後續仍須留意" for i in range(20)) + "。"
        s = make_script(story(content=long_content))
        self.assertLessEqual(s["char_count"], 250)
        self.assertGreaterEqual(s["char_count"], 205)
        self.assertEqual("".join(s["lines"]), s["text"])
        for bad in ("。。", "？！。", "，。", "；。", "、。" ):
            self.assertNotIn(bad, s["text"])

    def test_summary_internal_duplicate_removed(self):
        dup = "台股今日上漲，油價維持凍漲，物價壓力趨緩。"
        s = make_script(story(summary=dup + dup))
        self.assertEqual(s["text"].count("台股今日上漲"), 1)
        self.assertEqual("".join(s["lines"]), s["text"])
        self.assertTrue(205 <= s["char_count"] <= 250)

    def test_summary_internal_duplicate_punct_variant(self):
        summary = ("台股今日上漲，油價維持凍漲，物價壓力趨緩。"
                   "台股今日上漲、油價維持凍漲、物價壓力趨緩！")
        s = make_script(story(summary=summary))
        self.assertEqual(s["text"].count("台股今日上漲"), 1)

    def test_summary_distinct_sentences_kept(self):
        summary = "台股今日上漲，油價維持凍漲，物價壓力趨緩。投資人密切留意今日盤勢變化。"
        s = make_script(story(summary=summary))
        self.assertIn("台股今日上漲", s["text"])
        self.assertIn("投資人密切留意今日盤勢變化", s["text"])
        self.assertEqual("".join(s["lines"]), s["text"])
        self.assertTrue(205 <= s["char_count"] <= 250)

    def test_too_short_still_rejected_after_dedup(self):
        # 去重後不足 205 字仍拒絕，不得靠重複句湊字
        dup = "台股今日上漲，油價維持凍漲，物價壓力趨緩。"
        with self.assertRaises(ValueError):
            make_script(story(summary=dup * 5, content=dup * 5))

    # --- _dedup_body 逐句比較 ---
    def test_dedup_body_exact_sentence_removed(self):
        kept = _dedup_body("台股今日上漲，油價維持凍漲。",
                           "台股今日上漲，油價維持凍漲。法人買超百億元。")
        self.assertEqual(kept, ["法人買超百億元。"])

    def test_dedup_body_short_phrase_not_deleted(self):
        # 摘要短句/常見片語被內文長句包含，內文有獨立資訊，不誤刪
        kept = _dedup_body("油價凍漲。",
                           "油價凍漲有助民眾日常支出減輕，企業能源成本也相對穩定。")
        self.assertEqual(len(kept), 1)
        self.assertIn("企業能源成本", kept[0])

    def test_dedup_body_independent_info_kept(self):
        kept = _dedup_body("台股今日上漲，市場氣氛樂觀。",
                           "台股今日上漲，市場氣氛樂觀，半導體族群領漲，法人單日買超逾百億元，成交量同步放大。")
        self.assertEqual(len(kept), 1)
        self.assertIn("半導體族群領漲", kept[0])

    def test_dedup_body_near_duplicate_removed(self):
        # 部分包含但覆蓋比例高（幾乎同一句）仍去重
        kept = _dedup_body("台股今日上漲，油價維持凍漲，物價壓力趨緩。",
                           "台股今日上漲，油價維持凍漲，物價壓力趨緩，後續留意。")
        self.assertEqual(kept, [])

    def test_dedup_body_cross_sentence_not_matched(self):
        # 不以整篇 summary 串接比對：跨摘要句拼接的內文句不因此被刪
        kept = _dedup_body("台股今日上漲。油價維持凍漲，物價壓力趨緩。",
                           "上漲油價維持凍漲，物價壓力趨緩，民眾支出減輕，企業成本穩定，市場秩序良好。")
        self.assertEqual(len(kept), 1)

    # --- _dedup_summary ---
    def test_dedup_summary_exact_duplicate(self):
        kept = _dedup_summary("台股今日上漲，油價凍漲。台股今日上漲，油價凍漲。")
        self.assertEqual(kept, ["台股今日上漲，油價凍漲。"])

    def test_dedup_summary_long_contains_short(self):
        # 短句 18 字、長句 20 字，比例 0.9 >= 0.75 且 >= 12 字：去重
        kept = _dedup_summary("台股今日上漲，油價維持凍漲，物價壓力趨緩。"
                              "台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠。")
        self.assertEqual(kept, ["台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠。"])
        # 反序：先長後短，短句不重複加入
        kept = _dedup_summary("台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠。"
                              "台股今日上漲，油價維持凍漲，物價壓力趨緩。")
        self.assertEqual(kept, ["台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠。"])

    def test_dedup_summary_short_independent_info_kept(self):
        # 短句 < 12 字，即使被長句包含仍具獨立資訊，保留不誤刪
        kept = _dedup_summary("油價凍漲。油價凍漲有助民眾支出減輕，企業成本穩定，市場秩序良好。")
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0], "油價凍漲。")

    def test_dedup_summary_low_ratio_containment_kept(self):
        # 短句 12 字但比例 12/24 = 0.5 < 0.75：長句含大量新資訊，兩句保留
        kept = _dedup_summary("台股今日上漲，油價維持凍漲。"
                              "台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾支出減輕。")
        self.assertEqual(len(kept), 2)

    def test_dedup_summary_distinct_kept(self):
        kept = _dedup_summary("台股今日上漲，油價凍漲。央行維持利率不變，關注通膨。")
        self.assertEqual(len(kept), 2)

    def test_dedup_summary_multi_replacement_no_leftover(self):
        # 新長句（20 字）同時包含兩句既有短句（各 16 字，比例 0.8
        # 達門檻），兩句都應被取代，不留重複
        kept = _dedup_summary("甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳。"
                              "戊己庚辛壬癸子丑寅卯辰巳午未申酉。"
                              "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉。")
        self.assertEqual(kept, ["甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉。"])

    def test_dedup_summary_consecutive_replacement_chain(self):
        # 18 -> 22 -> 26 字連續替換，比例均 >= 0.75，只留最完整句
        kept = _dedup_summary("台股今日上漲，油價維持凍漲，物價壓力趨緩。"
                              "台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠。"
                              "台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠，支出減輕。")
        self.assertEqual(kept, ["台股今日上漲，油價維持凍漲，物價壓力趨緩，民眾受惠，支出減輕。"])

    # --- 六項驗證修正 ---
    def test_norm_casefold(self):
        self.assertEqual(_norm("AI晶片"), _norm("ai晶片"))
        self.assertEqual(_norm("GPU"), _norm("gpu"))

    def test_bad_url_strict(self):
        for bad in ("https://.com/", "https://example..com/",
                    "https://example.com /news", "https://user:pass@example.com/",
                    "https://example.com:99999/", "https://example.com:0/",
                    "https://-example.com/", "https://example-.com/",
                    "https://example.c/", "https://exam ple.com/", 123, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(url=bad))

    def test_good_url_with_port_kept(self):
        s = make_script(story(url="https://news.example.com:8443/a?x=1"))
        self.assertEqual(s["source_url"], "https://news.example.com:8443/a?x=1")

    def test_impact_cross_field_omitted(self):
        # 標題尾+摘要頭串接才成立的句子，逐欄位比對不通過
        s = make_script(story(), taiwan_impact="台股油價新聞標題台股今日上漲")
        self.assertNotIn("新聞標題台股", s["text"])

    def test_impact_partial_phrase_inference_omitted(self):
        # 僅部分片語在原文、整句推論無完整依據，省略
        s = make_script(story(), taiwan_impact="油價維持凍漲將使台灣房價大跌")
        self.assertNotIn("房價大跌", s["text"])

    def test_impact_full_sentence_supported(self):
        sent = "政府部門也說明將持續監測國際能源價格與國內供需情形，必要時啟動穩定措施，確保民生必需品供應無虞，並呼籲業者共同維護市場秩序，減少不必要的囤積與哄抬行為。"
        s = make_script(story(), taiwan_impact=sent)
        self.assertIn("政府部門也說明", s["text"])
        self.assertEqual("".join(s["lines"]), s["text"])

    def test_date_requires_timezone_and_str(self):
        for bad in ("2026-12-22T07:00:00", 123, None, ["2026-12-22T07:00:00+08:00"]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(publishedAt=bad))
        s = make_script(story(publishedAt="2026-12-22T07:00:00Z"))
        self.assertEqual(s["published_at"], "2026-12-22T07:00:00Z")

    def test_source_type_validation(self):
        for bad in ("測試來源", 123, None, [], {"zh": 123}, {"zh": ["x"]},
                    {"name": 5}, {"zh": "  "}, {}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(source=bad))

    # --- 三項最小修正 ---
    def test_source_zh_blank_fallback_to_name(self):
        s = make_script(story(source={"zh": "   ", "name": "  Fallback來源  "}))
        self.assertEqual(s["source_name"], "Fallback來源")

    def test_source_zh_and_name_blank_rejected(self):
        for bad in ({"zh": "  ", "name": " \t "}, {"zh": "", "name": ""},
                    {"zh": "  "}, {"name": "  "}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(source=bad))

    def test_story_id_must_be_nonempty_str(self):
        for bad in (123, 1.5, None, "", "   ", ["n1"], {"x": 1}, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(id=bad))

    def test_story_id_valid_str_kept(self):
        s = make_script(story(id="news-2026-001"))
        self.assertEqual(s["news_id"], "news-2026-001")

    def test_hostname_label_63_ok_64_rejected(self):
        s = make_script(story(url="https://" + "a" * 63 + ".com/news"))
        self.assertIn("a" * 63, s["source_url"])
        with self.assertRaises(ValueError):
            make_script(story(url="https://" + "a" * 64 + ".com/news"))

    def test_hostname_total_253_ok_over_rejected(self):
        host253 = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
        self.assertEqual(len(host253), 253)
        s = make_script(story(url=f"https://{host253}/news"))
        self.assertIn(host253, s["source_url"])
        host254 = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 62])
        self.assertEqual(len(host254), 254)
        with self.assertRaises(ValueError):
            make_script(story(url=f"https://{host254}/news"))

    # --- 三項驗證缺口修正 ---
    def test_blank_port_rejected(self):
        for bad in ("https://example.com:", "https://example.com:/news",
                    "https://example.com:?x=1", "https://example.com:#frag"):
            with self.assertRaises(ValueError, msg=bad):
                make_script(story(url=bad))

    def test_no_port_and_legal_port_pass(self):
        s = make_script(story(url="https://example.com/news/1"))
        self.assertEqual(s["source_url"], "https://example.com/news/1")
        s = make_script(story(url="https://example.com:8443/news/1"))
        self.assertEqual(s["source_url"], "https://example.com:8443/news/1")

    def test_blank_userinfo_rejected(self):
        for bad in ("https://@example.com/", "https://:pass@example.com/",
                    "https://user@example.com/", "https://user:pass@example.com/"):
            with self.assertRaises(ValueError, msg=bad):
                make_script(story(url=bad))

    def test_pure_punct_or_blank_title_rejected(self):
        for bad in ("！！！", "。！？", "   ", "", "---", "…·、；："):
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(title={"zh": bad}))
            with self.assertRaises(ValueError, msg=repr(bad)):
                make_script(story(title=bad))

    def test_normal_titles_pass(self):
        for good in ("台股上漲，油價凍漲！", "AI chip exports rise",
                     "2026年油價凍漲第32次", "Fed升息1碼？市場關注"):
            s = make_script(story(title={"zh": good}))
            self.assertIn(good.rstrip("！？"), s["text"])
            self.assertTrue(205 <= s["char_count"] <= 250)
            self.assertEqual("".join(s["lines"]), s["text"])


if __name__ == "__main__":
    unittest.main()
