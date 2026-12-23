"""Offline tests: no network, no real Gemini, no quota spent."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_build  # noqa: E402
import update_news as un  # noqa: E402

TOPICS = [label[0] for label in un.TOPIC_LABELS.values()]
CONTINENTS = ["Asia", "Europe", "Africa", "North America", "South America", "Oceania", "Asia"]


def story(i, topic=None, continent=None, source=None):
    return {
        "id": f"s{i}", "sourceId": source or f"src{i}",
        "url": f"https://www.nasa.gov/news/{i}",
        "category": {"zh": topic or TOPICS[i % 7], "en": "x"},
        "continent": continent or CONTINENTS[i % 7],
        "country": "Taiwan",
        "title": {"zh": f"標題{i}", "en": f"Title {i}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "source": {"id": source or f"src{i}", "url": f"https://www.nasa.gov/news/{i}"},
    }


def candidate(i, topic, continent, date_rank=0):
    return {"_filler": story(i, topic, continent), "_date_rank": date_rank, "_order": i}


class BackoffTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(un.classify_http_error(429), "quota")
        self.assertEqual(un.classify_http_error(404), "dead")
        self.assertEqual(un.classify_http_error(503), "overload")
        self.assertEqual(un.classify_http_error(400), "other")

    def test_backoff_grows_and_caps(self):
        self.assertEqual(un.backoff_seconds(0, jitter=0), 5)
        self.assertEqual(un.backoff_seconds(1, jitter=0), 15)
        self.assertEqual(un.backoff_seconds(9, jitter=0), 60)
        self.assertEqual(un.backoff_seconds(0, retry_after=30), 30)
        self.assertEqual(un.backoff_seconds(0, retry_after=999), 90)

    def test_retry_after_parse(self):
        self.assertEqual(un.parse_retry_after("headers={'retry-after': '42'}"), 42)
        self.assertIsNone(un.parse_retry_after("no hint"))


class FallbackTests(unittest.TestCase):
    def test_topic_first_beats_continent(self):
        # Existing 4 stories cover 4 topics / 3 continents; the 12-21
        # failure filled continents and ended with only 4 topics.
        existing = [story(i, TOPICS[i], CONTINENTS[i]) for i in range(4)]
        candidates = [
            candidate(10, TOPICS[0], "Oceania"),       # new continent, old topic
            candidate(11, TOPICS[4], "Asia"),
            candidate(12, TOPICS[5], "Europe"),
            candidate(13, TOPICS[6], "Africa"),
        ]
        fillers = un.select_fallback_candidates(existing, candidates, 3)
        self.assertEqual(len(fillers), 3)
        topics = {un._category_zh(s) for s in existing + fillers}
        self.assertGreaterEqual(len(topics), 5)
        un.validate_editorial_set(existing + fillers)

    def test_over_cap_returns_empty(self):
        existing = [story(i) for i in range(3)]
        candidates = [candidate(10 + i, TOPICS[i], CONTINENTS[i]) for i in range(4)]
        self.assertEqual(un.select_fallback_candidates(existing, candidates, 4), [])

    def test_impossible_set_returns_empty(self):
        existing = [story(i, TOPICS[0], "Asia") for i in range(4)]
        candidates = [candidate(10 + i, TOPICS[0], "Asia") for i in range(3)]
        self.assertEqual(un.select_fallback_candidates(existing, candidates, 3), [])


class SourceHealthTests(unittest.TestCase):
    def test_summary(self):
        text = un.source_health_summary({"A": {"ok": True, "count": 3}, "B": {"ok": False, "count": 0}})
        self.assertIn("成功 1", text)
        self.assertIn("B", text)


class DiscoverFallbackTests(unittest.TestCase):
    def test_listmodels_failure_uses_builtin(self):
        with mock.patch.object(un, "_request_json", side_effect=RuntimeError("503")):
            model = un.discover_model_v1beta("fake-key")
        self.assertEqual(model, un.BUILTIN_GEMINI_MODELS[0])
        self.assertEqual(un.DISCOVERED_MODELS, list(un.BUILTIN_GEMINI_MODELS))


class CheckBuildTests(unittest.TestCase):
    def _make_dist(self, root: Path, stories):
        dist = root / "dist"
        dist.mkdir()
        for name in check_build.REQUIRED_FILES:
            if name.endswith(".html"):
                (dist / name).write_text(
                    "<title>t</title>"
                    "<script async src=\"https://www.googletagmanager.com/gtag/js?id=G-5TQD846Z7R\"></script>"
                    "<div class='watermark'></div>"
                    "<a href=\"yesterday.html\">昨日短片</a>"
                    + "".join(f'<a href="https://{m}">x</a>' for m in check_build.SOCIAL_MARKERS),
                    encoding="utf-8")
            elif name != "news.json":
                (dist / name).write_text("x", encoding="utf-8")
        payload = {"newsList": stories, "updatedAt": "2026-12-22T07:00:00+08:00",
                   "fallbackCount": sum(1 for s in stories if s.get("isFallback"))}
        (dist / "news.json").write_text(json.dumps(payload), encoding="utf-8")
        (root / "news.json").write_text(json.dumps(payload), encoding="utf-8")
        return dist

    def test_good_build_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_dist(root, [story(i) for i in range(7)])
            errors, _ = check_build.check(dist, root / "news.json")
            self.assertEqual(errors, [])

    def test_updated_at_must_be_this_run_when_max_age_set(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_dist(root, [story(i) for i in range(7)])
            now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)  # 20:00 Taipei
            errors, _ = check_build.check(dist, root / "news.json", now=now,
                                          max_age_minutes=180)
            self.assertTrue(any("不是本次更新" in e for e in errors))
            errors, _ = check_build.check(dist, root / "news.json", now=now)
            self.assertEqual(errors, [])  # deploy of older edition not blocked
            fresh = datetime(2026, 12, 22, 0, 30, tzinfo=timezone.utc)  # 08:30 Taipei, 90 min after updatedAt
            errors, _ = check_build.check(dist, root / "news.json", now=fresh,
                                          max_age_minutes=180)
            self.assertEqual(errors, [])  # valid this-run news passes

    def test_per_story_audio_warnings_name_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_dist(root, [story(i) for i in range(7)])
            audio = dist / "assets" / "audio"
            audio.mkdir(parents=True)
            for name in check_build.EXPECTED_AUDIO:
                if name not in ("news-3-en.mp3", "impact-zh.mp3"):
                    (audio / name).write_bytes(b"x")
            (audio / "impact-zh.mp3").write_bytes(b"")  # empty counts as missing
            errors, warnings = check_build.check(dist, root / "news.json")
            self.assertEqual(errors, [])
            joined = " ".join(warnings)
            self.assertIn("news-3-en.mp3", joined)
            self.assertIn("impact-zh.mp3", joined)
            self.assertNotIn("news-1-zh.mp3", joined)

    def test_missing_file_and_fallback_cap_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stories = [story(i) for i in range(7)]
            for s in stories[:4]:
                s["isFallback"] = True
            dist = self._make_dist(root, stories)
            (dist / "impact.html").unlink()
            errors, _ = check_build.check(dist, root / "news.json")
            self.assertTrue(any("impact.html" in e for e in errors))
            self.assertTrue(any("上限" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
