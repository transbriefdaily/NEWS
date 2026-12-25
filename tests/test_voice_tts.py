import pathlib, unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
class VoiceTtsTest(unittest.TestCase):
    def test_no_mp3_fallback(self):
        for name in ("app.js","app.min.js"):
            s=(ROOT/name).read_text()
            self.assertNotIn("assets/audio",s);self.assertNotIn(".mp3",s);self.assertNotIn("new Audio",s)
            self.assertIn("speechSynthesis",s);self.assertIn("EN_RATE_FACTOR=0.75",s)
            self.assertIn("zh-tw",s);self.assertIn("localService",s);self.assertIn("voiceScore",s)
    def test_single_toggle_handler(self):
        s=(ROOT/"app.js").read_text()
        self.assertEqual(s.count("toggleBtn?.addEventListener"),1)
    def test_generate_audio_retired(self):
        s=(ROOT/"generate_audio.py").read_text()
        self.assertIn("Retired",s);self.assertNotIn("edge_tts",s)
    def test_license_collapsed(self):
        s=(ROOT/"build_site.py").read_text();css=(ROOT/"styles.css").read_text()
        self.assertIn('class="license-wrap"',s);self.assertIn('class="license-label">授權</span>',s)
        self.assertIn(".license-wrap:hover .license-note",css)
        self.assertIn(".license-wrap.is-open .license-note",css)
        self.assertIn("width:100%;max-width:100%",css);self.assertIn("overflow-wrap:anywhere",css)
        self.assertNotIn("position:absolute;right:0;bottom:calc(100%",css)
        self.assertLess(s.index("{lic}<p"),s.index('class="row-actions"'))
    def test_play_ranges_and_brief_titles(self):
        s=(ROOT/"build_site.py").read_text()
        self.assertIn("data-play-end",s);self.assertIn('"zhText":f"{x',s)
if __name__=="__main__":unittest.main()
