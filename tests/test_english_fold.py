"""英文原文收合（2026-12-28 站主核准）：新聞內頁的「英文原文
（本站取得內容）」區塊預設收合——只顯示標題列（原生 ▶），點標題
列才展開全文（▼），比照同頁其他 english-fold 區塊。兩區一致。
"""
import json
import re
import unittest

import build_site


def load_fixture():
    with open("tests/fixtures/news14.json", encoding="utf-8") as f:
        return json.load(f)


class EnglishFoldCollapsed(unittest.TestCase):
    def setUp(self):
        self.data = load_fixture()

    def test_story_page_english_original_collapsed_by_default(self):
        # 台灣區與國際區各取一則渲染，行為必須一致
        items = self.data["newsList"]
        zones = {}
        for idx, item in enumerate(items, start=1):
            zones.setdefault(item.get("region", ""), (idx, item))
        self.assertGreaterEqual(len(zones), 2)
        for _zone, (idx, item) in zones.items():
            html = build_site.render_story(self.data, idx, item)
            folds = re.findall(r'<details class="english-fold"[^>]*>', html)
            self.assertTrue(folds, "內頁應有英文原文區塊")
            for tag in folds:
                self.assertNotIn(" open", tag,
                                 "英文原文區塊不得預設展開")
            self.assertIn("英文原文（本站取得內容）", html)

    def test_template_source_has_no_forced_open(self):
        src = open("build_site.py", encoding="utf-8").read()
        self.assertNotIn('english-fold" lang="en" open', src)


if __name__ == "__main__":
    unittest.main()
