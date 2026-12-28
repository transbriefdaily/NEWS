"""Offline regression tests for Taiwan 7 + international 7 accumulation.

No network and no real Gemini: urlopen/discover/sleep are mocked.
"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_build  # noqa: E402
import redesign_rules  # noqa: E402
import update_news as un  # noqa: E402
import validate_news  # noqa: E402

TOPIC_CODES = list(un.TOPIC_LABELS)
TOPIC_ZH = [label[0] for label in un.TOPIC_LABELS.values()]
CONTINENTS = ["Asia", "Europe", "Africa", "North America", "South America", "Oceania", "Asia"]


def candidate(index, zone, source_id=None, category=None):
    taiwan = zone == "taiwan"
    return {
        "sourceIndex": index,
        "sourceId": source_id or (f"tw_src{index}" if taiwan else f"intl_src{index}"),
        "sourceName": f"Source {index}",
        "category": category or TOPIC_CODES[index % len(TOPIC_CODES)],
        "region": "TW" if taiwan else "US",
        "continentHint": "Asia" if taiwan else CONTINENTS[index % len(CONTINENTS)],
        "title": f"Candidate {index}",
        "url": f"https://example.com/{index}",
        "description": f"Description {index}",
        "author": "",
        "publishedAt": "2026-12-25T06:00:00+08:00",
    }


def candidates(taiwan_count=10, international_count=10):
    return (
        [candidate(i, "taiwan") for i in range(taiwan_count)]
        + [candidate(100 + i, "international") for i in range(international_count)]
    )


def model_story(article, category=None, impact=None, **overrides):
    zone = un._derived_zone(article)
    story = {
        "sourceIndex": article["sourceIndex"],
        "sourceId": article["sourceId"],
        "zone": zone,
        "importance": 3,
        "impact": impact or {
            "kind": "local" if zone == "taiwan" else "indirect",
            "zh": "在地影響完整說明" if zone == "taiwan" else "透過供應鏈傳導到台灣",
            "en": "Complete local impact" if zone == "taiwan" else "Transmitted to Taiwan through supply chains",
            "relevant": True,
        },
        "continent": article["continentHint"],
        "country": "Taiwan" if zone == "taiwan" else "United States",
        "category": category or article["category"],
        # 2026-12-28 起 Gemini 輸出必帶與台灣關係分數（fixture 比照
        # 真實輸出：台灣區填 0 佔位、國際區依 impact kind 給分）。
        "taiwanScore": (
            0 if zone == "taiwan"
            else {"none": 0, "indirect": 2, "direct": 3}.get(
                (impact or {}).get("kind", "indirect"), 2)
        ),
        "title": f"中文標題{article['sourceIndex']}",
        "summary": "中文摘要",
        "enTitle": f"Title {article['sourceIndex']}",
        "enSummary": "English summary",
        "zhContent": "中文內文第一段。中文內文第二段。",
        "enContent": "English body text.",
    }
    story.update(overrides)
    return story


def gemini_payload(stories):
    body = {
        "hook": "本版重點",
        "stories": stories,
        "taiwanImpact": {k: "【間接影響】測試" for k in ("security", "energy", "finance", "tech", "conclusion")},
        "taiwanImpactEn": {k: "[Indirect impact] Test" for k in ("security", "energy", "finance", "tech", "conclusion")},
    }
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(body, ensure_ascii=False)}]}}]}


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def request_zone(request):
    body = json.loads(request.data.decode("utf-8"))
    prompt = json.loads(body["contents"][0]["parts"][0]["text"])
    return prompt["zone"], prompt, body


class CallModelZoneTests(unittest.TestCase):
    def run_call(self, articles, handler):
        requests = []

        def fake_urlopen(request, timeout=45):
            zone, prompt, body = request_zone(request)
            requests.append((zone, prompt, body, request.full_url))
            result = handler(zone, prompt, body, request, len(requests))
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)

        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}),
            mock.patch.object(un, "discover_model_v1beta", return_value="model-a"),
            mock.patch.object(un, "DISCOVERED_MODELS", ["model-a", "model-b"]),
            mock.patch.object(un.urllib.request, "urlopen", side_effect=fake_urlopen),
            mock.patch.object(un.time, "sleep", return_value=None),
        ):
            result = un.call_model(articles, "2026-12-25")
        return result, requests

    def test_normal_7_plus_7_and_zone_only_prompts(self):
        articles = candidates()
        by_zone = {
            "taiwan": articles[:7],
            "international": articles[10:17],
        }
        result, requests = self.run_call(
            articles,
            lambda zone, *_: gemini_payload([model_story(a) for a in by_zone[zone]]),
        )
        self.assertEqual(len(requests), 2)
        self.assertEqual([r[0] for r in requests], ["taiwan", "international"])
        for zone, prompt, body, _url in requests:
            self.assertTrue(all(a["derivedZone"] == zone for a in prompt["articles"]))
            schema = body["generationConfig"]["responseSchema"]
            story_schema = schema["properties"]["stories"]["items"]
            self.assertIn("impact", story_schema["required"])
            self.assertEqual(
                story_schema["properties"]["impact"]["required"],
                ["kind", "zh", "en", "relevant"],
            )
        zones = [s["zone"] for s in result["stories"]]
        self.assertEqual((zones.count("taiwan"), zones.count("international")), (7, 7))

    def test_taiwan_short_one_keeps_partial_and_international(self):
        articles = candidates()

        def handler(zone, *_):
            selected = articles[:6] if zone == "taiwan" else articles[10:17]
            return gemini_payload([model_story(a) for a in selected])

        result, _ = self.run_call(articles, handler)
        zones = [s["zone"] for s in result["stories"]]
        self.assertEqual((zones.count("taiwan"), zones.count("international")), (6, 7))

    def test_international_short_one_keeps_partial_and_taiwan(self):
        articles = candidates()

        def handler(zone, *_):
            selected = articles[:7] if zone == "taiwan" else articles[10:16]
            return gemini_payload([model_story(a) for a in selected])

        result, _ = self.run_call(articles, handler)
        zones = [s["zone"] for s in result["stories"]]
        self.assertEqual((zones.count("taiwan"), zones.count("international")), (7, 6))

    def test_duplicate_forged_and_missing_impact_are_rejected(self):
        articles = candidates()
        taiwan = articles[:10]
        bad = [
            model_story(taiwan[0]),
            model_story(taiwan[0]),  # duplicate sourceIndex
            model_story(taiwan[1], sourceId="forged"),
            model_story(taiwan[2], zone="international"),
            model_story(taiwan[3], impact={"kind": "local", "zh": "", "en": "", "relevant": True}),
            model_story(taiwan[4], impact={"kind": "direct", "zh": "影響", "en": "Impact", "relevant": True}),
        ]
        good = [model_story(a) for a in taiwan[5:10]]

        def handler(zone, *_):
            if zone == "taiwan":
                return gemini_payload(bad + good)
            return gemini_payload([model_story(a) for a in articles[10:17]])

        result, _ = self.run_call(articles, handler)
        taiwan_indices = [s["sourceIndex"] for s in result["stories"] if s["zone"] == "taiwan"]
        self.assertEqual(taiwan_indices, [0, 5, 6, 7, 8, 9])

    def test_non_json_retries_same_zone(self):
        articles = candidates()
        calls = {"taiwan": 0}

        def handler(zone, *_):
            if zone == "taiwan":
                calls["taiwan"] += 1
                if calls["taiwan"] == 1:
                    return {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
                return gemini_payload([model_story(a) for a in articles[:7]])
            return gemini_payload([model_story(a) for a in articles[10:17]])

        result, requests = self.run_call(articles, handler)
        self.assertEqual([r[0] for r in requests], ["taiwan", "taiwan", "international"])
        self.assertEqual(len(result["stories"]), 14)

    def test_single_zone_503_failure_preserves_other_zone(self):
        articles = candidates()

        def handler(zone, *_):
            if zone == "taiwan":
                return urllib.error.HTTPError(
                    "https://example.invalid", 503, "overloaded", hdrs=None,
                    fp=io.BytesIO(b"overloaded"),
                )
            return gemini_payload([model_story(a) for a in articles[10:17]])

        result, requests = self.run_call(articles, handler)
        self.assertEqual(
            [r[0] for r in requests],
            ["taiwan"] * un.GEMINI_ATTEMPTS_PER_ZONE + ["international"],
        )
        zones = [s["zone"] for s in result["stories"]]
        self.assertEqual((zones.count("taiwan"), zones.count("international")), (0, 7))

    def test_source_and_category_caps(self):
        taiwan = [candidate(i, "taiwan", source_id="same_source", category="security") for i in range(7)]
        taiwan += [candidate(7 + i, "taiwan", source_id=f"other{i}", category="security") for i in range(3)]
        international = [candidate(100 + i, "international") for i in range(7)]
        articles = taiwan + international

        def handler(zone, *_):
            selected = taiwan if zone == "taiwan" else international
            return gemini_payload([model_story(a) for a in selected])

        result, _ = self.run_call(articles, handler)
        taiwan_stories = [s for s in result["stories"] if s["zone"] == "taiwan"]
        # 每區單一來源上限 2、單一分類上限 2（2026-12-26 起分類上限由 3
        # 收緊為 2，與出刊門檻一致；斷言隨新上限語意遷移，擋下行為不變）：
        # 7 則同來源同分類候選只收 2 則，其餘同分類候選也被分類上限擋下。
        self.assertEqual(len(taiwan_stories), 2)
        self.assertEqual(sum(s["sourceId"] == "same_source" for s in taiwan_stories), 2)


def edition_story(index, zone):
    taiwan = zone == "taiwan"
    return {
        "id": f"s{index}",
        "sourceId": f"src{index}",
        "zone": zone,
        "region": "TW" if taiwan else "US",
        "url": f"https://www.nasa.gov/news/{index}",
        "category": {"zh": TOPIC_ZH[index % 7], "en": "Category"},
        "continent": "Asia" if taiwan else CONTINENTS[index % 7],
        "country": "Taiwan" if taiwan else "United States",
        "impact": {
            "kind": "local" if taiwan else "indirect",
            "zh": "在地影響完整說明" if taiwan else "透過供應鏈傳導到台灣",
            "en": "Complete local impact" if taiwan else "Transmitted to Taiwan through supply chains",
            "relevant": True,
        },
        "title": {"zh": f"標題{index}", "en": f"Title {index}"},
        "summary": {"zh": "摘要", "en": "Summary"},
        "content": {"zh": "內容", "en": "Body"},
        "source": {
            "id": f"src{index}",
            "name": f"Source {index}",
            "url": f"https://www.nasa.gov/news/{index}",
            "publishedAt": "2026-12-25T06:00:00+08:00",
            "accessedAt": "2026-12-25T06:30:00+08:00",
            "status": "verified",
            "license": "Test licence",
            "licenseUrl": "https://www.nasa.gov/",
            "attribution": "Source",
        },
        "editorial": {"verified": True},
    }


def edition(taiwan_count, international_count):
    stories = [edition_story(i, "taiwan") for i in range(taiwan_count)]
    stories += [
        edition_story(100 + i, "international")
        for i in range(international_count)
    ]
    return {
        "editionDate": "2026-12-25",
        "updatedAt": "2026-12-25T07:00:00+08:00",
        "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "hook": "本版重點",
        "newsList": stories,
        "taiwanImpact": {k: "【間接影響】測試" for k in ("security", "energy", "finance", "tech", "conclusion")},
        "fallbackCount": 0,
    }


class GateTests(unittest.TestCase):
    def test_publish_gate_and_validate_7_plus_7(self):
        good = edition(7, 7)
        self.assertEqual(redesign_rules.publish_gate(good["newsList"]), [])
        self.assertEqual(validate_news.validate(good), [])

    def test_publish_gate_and_validate_reject_8_plus_6(self):
        # 2026-12-26 彈性門檻：國際 6 則已在重點版 4–7 範圍內，8+6 被擋是因
        # 台灣 8 則超過每區上限 7；斷言隨新門檻語意遷移，拒絕行為不變。
        bad = edition(8, 6)
        self.assertTrue(any("台灣區必須7則" in e for e in redesign_rules.publish_gate(bad["newsList"])))
        self.assertTrue(any("台灣區必須7則" in e for e in validate_news.validate(bad)))

    def test_forged_zone_and_missing_impact_fail_gate(self):
        data = edition(7, 7)
        data["newsList"][0]["zone"] = "international"
        data["newsList"][1]["impact"] = {"kind": "local", "zh": "", "en": "", "relevant": True}
        errors = redesign_rules.publish_gate(data["newsList"])
        self.assertTrue(any("zone 與來源推導不一致" in e for e in errors))
        self.assertTrue(any("impact 缺失" in e for e in errors))

    def test_check_build_rejects_8_plus_6(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            dist.mkdir()
            for name in check_build.REQUIRED_FILES:
                if name.endswith(".html"):
                    (dist / name).write_text(
                        "<title>t</title><div class='watermark'></div>"
                        "<a href=\"yesterday.html\">昨日短片</a>"
                        + "".join(f'<a href="https://{m}">x</a>' for m in check_build.SOCIAL_MARKERS),
                        encoding="utf-8",
                    )
                elif name != "news.json":
                    (dist / name).write_text("x", encoding="utf-8")
            payload = edition(8, 6)
            (dist / "news.json").write_text(json.dumps(payload), encoding="utf-8")
            (root / "news.json").write_text(json.dumps(payload), encoding="utf-8")
            errors, _warnings = check_build.check(dist, root / "news.json")
            self.assertTrue(any("台灣7+國際7" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
