import copy
import json
import unittest
from pathlib import Path

from transbrief_v2.distribution import (
    SITE_URL, DistributionBlocked, DistributionLedger,
    build_report_or_notify, check_links, generate_facebook_post,
    generate_instagram_post, generate_substack_post,
)

BUNDLE = json.loads((Path(__file__).parent.parent / "examples" / "preview-bundle.json")
                    .read_text(encoding="utf-8"))


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.bundle = copy.deepcopy(BUNDLE)

    def test_facebook_format_brand_link_in_body(self):
        post = generate_facebook_post(self.bundle)
        self.assertIn("譯界簡報 TransBrief", post)
        self.assertIn(SITE_URL, post)
        self.assertIn("#TransBrief", post)

    def test_instagram_no_bare_link(self):
        post = generate_instagram_post(self.bundle)
        self.assertNotIn("http", post)
        self.assertIn("連結在簡介", post)

    def test_substack_fourteen_stories(self):
        post = generate_substack_post(self.bundle)
        self.assertIn("台灣7＋國際7", post["title"])
        self.assertEqual(post["body"].count("### "), 14)
        self.assertIn("## 台灣區", post["body"])
        self.assertIn("## 國際區", post["body"])

    def test_failed_website_blocks_distribution(self):
        self.bundle["publicationRecord"]["status"] = "failed"
        with self.assertRaises(DistributionBlocked):
            generate_facebook_post(self.bundle)

    def test_old_edition_not_reposted(self):
        self.bundle["publicationRecord"]["editionId"] = "2026-12-24-1800"
        with self.assertRaises(DistributionBlocked):
            DistributionLedger().prepare(self.bundle, "facebook")

    def test_duplicate_prevention(self):
        ledger = DistributionLedger()
        first = ledger.prepare(self.bundle, "instagram")
        second = ledger.prepare(self.bundle, "instagram")
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["contentHash"], second["contentHash"])

    def test_link_check(self):
        self.assertEqual(check_links(f"看 {SITE_URL}"), [])
        self.assertTrue(check_links("http://insecure.example/"))
        self.assertTrue(check_links(SITE_URL, fetcher=lambda url: 404))

    def test_report_failure_notifies(self):
        notes = []
        self.assertIsNone(build_report_or_notify("daily", None, notes.append))
        self.assertEqual(len(notes), 1)
        report = build_report_or_notify(
            "daily", {"date": "2026-12-24", "activeUsers": 9, "views": 208,
                      "topPages": [{"page": "today.html", "views": 48}]}, notes.append)
        self.assertIn("571155574", report)
        self.assertIn("活躍使用者：9", report)


if __name__ == "__main__":
    unittest.main()
