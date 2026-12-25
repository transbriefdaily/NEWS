import unittest
from redesign_rules import normalize_zh_numbers as n
from update_news import clean_zh_text
class ZhNumberTests(unittest.TestCase):
    def test_year_digits(self):
        self.assertEqual(n("二○二七年元月新制"), "2027年元月新制")
        self.assertEqual(n("自一一六年起全面禁止"), "自116年起全面禁止")
        self.assertEqual(n("２０２７年"), "2027年")
    def test_version_decimal(self):
        self.assertEqual(n("生成式人工智慧著作權指引一。零版"), "生成式人工智慧著作權指引1.0版")
        self.assertEqual(n("一點零版"), "1.0版")
        self.assertEqual(n("1。0版"), "1.0版")
        self.assertEqual(n("成長三點五倍"), "成長3.5倍")
    def test_percent(self):
        self.assertEqual(n("暴增百分之四十七"), "暴增47%")
        self.assertEqual(n("百分之三點五"), "3.5%")
        self.assertEqual(n("調增四個百分點"), "調增4個百分點")
    def test_mixed_zero(self):
        self.assertEqual(n("一0年"), "10年")
        self.assertEqual(n("三0週年"), "30週年")
    def test_natural_chinese_kept(self):
        self.assertEqual(n("普發一萬元"), "普發一萬元")
        self.assertEqual(n("十二月二十五日"), "十二月二十五日")
    def test_clean_zh_text_applies(self):
        self.assertIn("2027年", clean_zh_text("二○二七年新制上路"))
        self.assertIn("1.0版", clean_zh_text("指引一。零版公布"))
if __name__ == "__main__":
    unittest.main()
