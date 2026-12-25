import copy, json, unittest
from pathlib import Path
from transbrief_v2.shorts import *

BUNDLE = json.loads((Path(__file__).parents[1] / "examples/preview-bundle.json").read_text(encoding="utf-8"))
# preview importance may be low; raise for selection tests
for s in BUNDLE["stories"]:
    s["importance"] = 5

def pkg():
    plan = plan_day(BUNDLE)
    script = plan["videos"][0]["script"]
    bg = [{"bright": True, "topicMatched": True, "realScene": True, "commercialUse": True,
           "licenseUrl": "https://example.com/license", "textContrastOk": True}] * 2
    return {"script": script, "cover": cover_spec(script), "cues": make_subtitle_cues(script),
            "voice": {"gender": "male", "accent": "taiwan", "commercialUse": True, "licenseVerified": True},
            "backgrounds": bg, "probe": {"width": 1080, "height": 1920, "durationSeconds": 38,
            "hasAudio": True, "firstFrameIsCover": True, "blackOpening": False}, "usedTitles": []}

class ShortsTest(unittest.TestCase):
    def test_plan_4_videos_6_posts_schedule(self):
        p = plan_day(BUNDLE)
        self.assertEqual((p["videoCount"], p["postCount"]), (4, 6))
        self.assertEqual([v["publishAt"] for v in p["videos"]], ["19:00", "19:00", "20:00", "20:00"])
        self.assertEqual(p["videos"][0]["platforms"], ["youtube"])
        self.assertEqual(p["videos"][1]["platforms"], ["facebook", "instagram"])
    def test_scoring_and_no_padding(self):
        s = copy.deepcopy(BUNDLE["stories"][0]); s["importance"] = 2
        self.assertLess(score_story(s), 6)
        with self.assertRaises(ShortBlocked):
            select_zone([s] * 3)
    def test_dedup_used_title(self):
        stories = [s for s in BUNDLE["stories"] if s["zone"] == "taiwan"]
        picked = select_zone(stories, used_titles=[stories[0]["title"]["zh"]])
        self.assertNotIn(stories[0]["storyId"], [p["storyId"] for p in picked])
    def test_scripts_no_banned_terms(self):
        p = plan_day(BUNDLE)
        for v in p["videos"]:
            text = "".join(s["zh"] for s in v["script"]["segments"])
            for term in BANNED_TERMS:
                self.assertNotIn(term, text)
        self.assertEqual(len(p["videos"][0]["script"]["storyIds"]), 3)
        self.assertEqual(len(p["videos"][1]["script"]["storyIds"]), 1)
    def test_subtitle_safe_zone(self):
        for cue in make_subtitle_cues(plan_day(BUNDLE)["videos"][0]["script"]):
            self.assertEqual((cue["fontPx"], cue["safeZoneTopPct"], cue["safeZoneBottomPct"]), (52, 65, 77))
    def test_voice_rules(self):
        self.assertTrue(validate_voice({"gender": "female", "accent": "taiwan", "commercialUse": True, "licenseVerified": True}))
        self.assertTrue(validate_voice({"gender": "male", "accent": "mainland", "commercialUse": True, "licenseVerified": True}))
    def test_background_and_render_checks(self):
        self.assertTrue(check_backgrounds([{"bright": False}]))
        self.assertTrue(check_render({"width": 720, "height": 1280, "durationSeconds": 20}))
        cmd = ffmpeg_command("v.mp4", "a.wav", "s.ass", "c.png", "o.mp4")
        self.assertIn("1080:1920", " ".join(cmd))
    def test_check_twice_and_ledger(self):
        a, b = check_twice(pkg())
        self.assertEqual((a, b), ([], []))
        bad = pkg(); bad["usedTitles"] = [bad["script"]["title"]]
        self.assertTrue(check_package(bad))
        led = ShortLedger()
        r = led.record("2026-12-26", "taiwan", "full", "標題甲", ["s1"])
        self.assertTrue(led.record("2026-12-26", "taiwan", "full", "標題甲", ["s1"])["duplicate"])
        led.record_performance(r["key"], 0.6, 28.0, "cover")
        self.assertEqual(led.records[r["key"]]["performance"]["checkAfterDays"], 2)
        with self.assertRaises(ShortBlocked):
            led.record("2026-12-27", "taiwan", "full", "標題甲", ["s2"])

if __name__ == "__main__":
    unittest.main()
