import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_build  # noqa: E402


class InstagramLinkTests(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(check_build._has_valid_instagram_link("https://instagram.com/transbrief"))
        self.assertTrue(check_build._has_valid_instagram_link("https://www.instagram.com/transbrief/"))

    def test_invalid(self):
        for bad in [
            "https://instagram.com/transbriefdaily",
            "https://instagram.com/transbriefXYZ",
            "https://instagram.com.evil.com/transbrief",
            "https://example.com/transbrief",
            "https://instagram.com/transbrief!",
        ]:
            self.assertFalse(check_build._has_valid_instagram_link(bad), bad)


if __name__ == "__main__":
    unittest.main()
