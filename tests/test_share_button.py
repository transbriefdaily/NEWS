"""分享按鈕無聲失敗迴歸測試（2026-12-28）。

實機點測發現民生指南三頁的分享按鈕在 App 內嵌瀏覽器裡「按了沒反應」：
navigator.share 在分享面板沒出現時立刻 AbortError、或永遠不回應，
舊處理兩種情況都靜默返回。修法：canShare 先驗、即時 AbortError 與
逾時改走複製連結＋按鈕文字回饋。這些斷言鎖住修法不被改回去。

同日復驗補充：新版上線後 App 內瀏覽器裡分享面板仍不出現、且
clipboard.writeText 被拒——舊鏈條在「API 存在但被拒」時直接宣告失敗，
沒落到傳統 textarea 複製法。備援鏈補完：writeText 被拒必須再試
legacyCopy（execCommand），兩者皆敗才顯示失敗訊息。
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ShareButtonFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "app.js").read_text(encoding="utf-8")

    def test_share_handler_still_bound(self):
        self.assertIn("querySelectorAll('.share-button')", self.js)
        self.assertIn("navigator.share", self.js)

    def test_canshare_guard_present(self):
        self.assertIn("navigator.canShare", self.js)

    def test_instant_abort_falls_back(self):
        # 300ms 內的 AbortError 視為面板沒出現，必須落到複製回饋路徑，
        # 不得像舊版一樣任何 AbortError 都靜默返回。
        self.assertIn("Date.now() - started > 300", self.js)

    def test_share_timeout_falls_back(self):
        self.assertIn("share-timeout", self.js)
        self.assertIn("1500", self.js)

    def test_feedback_messages_present(self):
        self.assertIn("連結已複製", self.js)
        self.assertIn("複製失敗，請複製網址", self.js)

    def test_clipboard_rejection_falls_to_legacy_copy(self):
        # writeText 被拒絕時必須落到傳統複製法，不得直接宣告失敗
        # （2026-12-28 復驗實測：App 內瀏覽器 writeText 被拒）。
        self.assertIn("const legacyCopy", self.js)
        self.assertIn("catch { copied = legacyCopy(); }", self.js)

    def test_legacy_copy_used_when_clipboard_absent(self):
        # API 不存在與被拒絕兩條路都要匯入 legacyCopy（至少兩處呼叫）。
        self.assertGreaterEqual(self.js.count("legacyCopy()"), 2)

    def test_legacy_copy_reports_execcommand_result(self):
        self.assertIn("ok = document.execCommand('copy')", self.js)
        self.assertIn("setSelectionRange", self.js)

    def test_feedback_driven_by_copied_flag(self):
        self.assertIn(
            "feedback(copied ? '連結已複製' : '複製失敗，請複製網址')", self.js)

    def test_min_copy_in_sync(self):
        self.assertEqual(self.js, (ROOT / "app.min.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
