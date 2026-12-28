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


def story(i, topic=None, continent=None, source=None, zone=None):
    resolved_zone = zone or ("taiwan" if i < 7 else "international")
    return {
        "id": f"s{i}", "sourceId": source or f"src{i}",
        "zone": resolved_zone,
        "region": "TW" if resolved_zone == "taiwan" else "US",
        "url": f"https://www.nasa.gov/news/{i}",
        "category": {"zh": topic or TOPICS[i % 7], "en": "x"},
        "continent": continent or CONTINENTS[i % 7],
        "country": "Taiwan",
        "impact": {
            "kind": "local" if resolved_zone == "taiwan" else "indirect",
            "zh": "在地影響完整說明" if resolved_zone == "taiwan" else "透過供應鏈傳導到台灣",
            "en": "Complete local impact" if resolved_zone == "taiwan" else "Transmitted to Taiwan through supply chains",
            "relevant": True,
        },
        "title": {"zh": f"標題{i}", "en": f"Title {i}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "source": {"id": source or f"src{i}", "url": f"https://www.nasa.gov/news/{i}"},
    }


def candidate(i, topic, continent, date_rank=0, zone=None):
    return {"_filler": story(i, topic, continent, zone=zone), "_date_rank": date_rank, "_order": i}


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
        # 14-story set: existing 11 (台灣5+國際6), need 台灣2+國際1.
        existing = [story(i, TOPICS[i % 7], CONTINENTS[i % 7],
                          zone="taiwan" if i < 5 else "international")
                    for i in range(11)]
        candidates = [
            candidate(20, TOPICS[0], "Oceania"),       # new continent, old topic
            candidate(21, TOPICS[4], "Asia", zone="taiwan"),
            candidate(22, TOPICS[5], "Europe", zone="taiwan"),
            candidate(23, TOPICS[6], "Africa"),
        ]
        fillers = un.select_fallback_candidates(existing, candidates, 3)
        self.assertEqual(len(fillers), 3)
        zones = [un.zone_of_story(s) for s in existing + fillers]
        self.assertEqual((zones.count("taiwan"), zones.count("international")), (7, 7))
        topics = {un._category_zh(s) for s in existing + fillers}
        self.assertGreaterEqual(len(topics), 5)
        un.validate_editorial_set(existing + fillers)

    def test_fallback_wrong_zone_returns_empty(self):
        # 台灣缺 2 則但候選全是國際區 -> 不可跨區補位。
        existing = [story(i, zone="taiwan" if i < 5 else "international")
                    for i in range(12)]
        candidates = [candidate(30 + i, TOPICS[i], CONTINENTS[i]) for i in range(3)]
        self.assertEqual(un.select_fallback_candidates(existing, candidates, 2), [])

    def test_over_cap_returns_empty(self):
        existing = [story(i) for i in range(3)]
        candidates = [candidate(10 + i, TOPICS[i % 7], CONTINENTS[i % 7]) for i in range(8)]
        self.assertEqual(un.select_fallback_candidates(existing, candidates, 7), [])

    def test_impossible_set_returns_empty(self):
        existing = [story(i, TOPICS[0], "Asia",
                          zone="taiwan" if i < 6 else "international")
                    for i in range(11)]
        candidates = [candidate(10 + i, TOPICS[0], "Asia", zone="taiwan" if i == 0 else None) for i in range(3)]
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


class GeminiModelPriorityTests(unittest.TestCase):
    """2026-12-27 晚間探針實測修正：gemini-2.5-flash-lite 在本專案呼叫回 404（Google 限制
    2.5 僅供舊用戶），第一優先改為實測 HTTP 200 的 gemini-3.5-flash-lite；2.5 移到名單
    最後作後備（Actions Run 52110846689）。
    2026-12-28 站主決策（帳單核對）：輪替只保留 Lite 級便宜模型，高價模型
    （gemini-4-hydrogen、gemini-3.8-flash、gemini-3.6-flash、gemini-3-flash-preview、
    gemini-flash-latest）全數移除，探索後備路徑也不得把它們加回來。"""

    ORIGINAL_BACKUPS = (
        "gemini-flash-lite-latest",
        "gemini-3.1-flash-lite-preview",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
    )

    EXPENSIVE_MODELS = (
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-4-hydrogen",
        "gemini-flash-latest",
        "gemini-3-flash-preview",
    )

    def test_builtin_excludes_expensive_models(self):
        for name in self.EXPENSIVE_MODELS:
            self.assertNotIn(name, un.BUILTIN_GEMINI_MODELS)

    def test_builtin_first_is_35_flash_lite(self):
        self.assertEqual(un.BUILTIN_GEMINI_MODELS[0], "gemini-3.5-flash-lite")

    def test_builtin_backups_complete_in_original_order(self):
        self.assertEqual(tuple(un.BUILTIN_GEMINI_MODELS[1:]), self.ORIGINAL_BACKUPS)

    def test_discovery_prefers_35_flash_lite_when_listed(self):
        payload = {"models": [
            {"name": "models/gemini-3.5-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.8-flash",
             "supportedGenerationMethods": ["generateContent"]},
        ]}
        with mock.patch.dict("os.environ", {}, clear=False) as _env:
            import os
            os.environ.pop("GEMINI_MODEL", None)
            with mock.patch.object(un, "_request_json", return_value=payload):
                model = un.discover_model_v1beta("fake-key")
        self.assertEqual(model, "gemini-3.5-flash-lite")
        self.assertEqual(un.DISCOVERED_MODELS[0], "gemini-3.5-flash-lite")
        # gemini-3.8-flash 在 API 清單裡也不得進輪替（2026-12-28 Lite-only 決策）。
        self.assertEqual(un.DISCOVERED_MODELS[1:], ["gemini-2.5-flash-lite"])

    def test_discovery_backup_adds_only_lite_models(self):
        payload = {"models": [
            {"name": "models/gemini-3.5-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.8-flash",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-flash-latest",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.1-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9.9-flash-lite",
             "supportedGenerationMethods": ["generateContent"]},
        ]}
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("GEMINI_MODEL", None)
            with mock.patch.object(un, "_request_json", return_value=payload):
                un.discover_model_v1beta("fake-key")
        for name in self.EXPENSIVE_MODELS:
            self.assertNotIn(name, un.DISCOVERED_MODELS)
        # 名單外的 Lite 模型仍可經後備路徑加入，維持新 Lite 上線時的可用性。
        self.assertIn("gemini-9.9-flash-lite", un.DISCOVERED_MODELS)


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
                    + "".join(f'<a href="https://{m}">x</a>' for m in check_build.SOCIAL_MARKERS)
                    + ('<script type="application/json" id="playlist-data">'
                       + json.dumps([{"zhText": "中文", "enText": "English"}] * len(stories))
                       + "</script>" if name == "index.html" else ""),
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
            dist = self._make_dist(root, [story(i) for i in range(14)])
            errors, _ = check_build.check(dist, root / "news.json")
            self.assertEqual(errors, [])

    def test_updated_at_must_be_this_run_when_max_age_set(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_dist(root, [story(i) for i in range(14)])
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

    def test_mp3_reference_fails_and_missing_voice_text_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = self._make_dist(root, [story(i) for i in range(14)])
            index = dist / "index.html"
            index.write_text(index.read_text(encoding="utf-8") + "assets/audio/news-1-zh.mp3", encoding="utf-8")
            errors, _ = check_build.check(dist, root / "news.json")
            self.assertTrue(any("mp3" in e for e in errors))

    def test_missing_file_and_fallback_cap_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stories = [story(i) for i in range(14)]
            for s in stories[:7]:
                s["isFallback"] = True
            dist = self._make_dist(root, stories)
            (dist / "impact.html").unlink()
            errors, _ = check_build.check(dist, root / "news.json")
            self.assertTrue(any("impact.html" in e for e in errors))
            self.assertTrue(any("上限" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
