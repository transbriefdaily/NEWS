import pathlib, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
SHORT_IDS = ("qzRLuAj0mD0", "bKO4sTUqrYM", "mnFTATeRemY", "1UdwUUKDS-o")

class YesterdayShortsTest(unittest.TestCase):
    def test_embeds_latest_shorts_new_to_old(self):
        s = (ROOT / "build_site.py").read_text()
        positions = [s.index(vid) for vid in SHORT_IDS]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("youtube-nocookie.com/embed/", s)
        self.assertIn("yesterday_shorts_html()", s)

    def test_subscribe_shortcut_kept(self):
        s = (ROOT / "build_site.py").read_text()
        self.assertIn("@TransBriefDaily?sub_confirmation=1", s)
        self.assertIn("@TransBriefDaily/shorts", s)

    def test_generated_page_has_four_embeds(self):
        y = (ROOT / "yesterday.html").read_text()
        self.assertEqual(y.count("youtube-nocookie.com/embed/"), 4)
        for vid in SHORT_IDS:
            self.assertIn(f"youtube.com/shorts/{vid}", y)
        self.assertIn("sub_confirmation=1", y)

    def test_shorts_css_responsive(self):
        for name in ("styles.css", "styles.min.css"):
            css = (ROOT / name).read_text()
            self.assertIn(".shorts-grid", css)
            self.assertIn("aspect-ratio:9/16", css)
            self.assertIn("@media(max-width:520px){.shorts-grid{grid-template-columns:1fr}", css)

if __name__ == "__main__":
    unittest.main()
