import pathlib
import unittest

DOC = pathlib.Path(__file__).resolve().parents[1] / "docs" / "external-evaluation-five-items.md"


class ExternalEvaluationTest(unittest.TestCase):
    def test_five_items_present(self):
        text = DOC.read_text(encoding="utf-8")
        for keyword in [
            "真實來源健康", "真實 Gemini 壓力", "原子切換與回退",
            "下游冪等去重", "真機 TTS", "受眾", "傳導鏈",
            "降級優先級", "回訪率", "前 3 秒留存", "人工介入次數",
        ]:
            self.assertIn(keyword, text)


if __name__ == "__main__":
    unittest.main()
