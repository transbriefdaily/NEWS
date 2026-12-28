"""氣象署同步（2026-12-28 自新手版 main 同步，PR #40）：中央氣象署
開放資料 API。

授權查證綠燈（政府資料開放授權條款第 1 版，平臺使用規範確認可商用、
需顯名聲明）。v2 來源登錄表沒有 fetch 模式欄位，故以 cwa 模組 +
candidate_pool 的 api_fetchers 註冊表接線；金鑰只從環境變數
CWA_API_KEY 讀，未設定自動跳過；故事連結一律指向氣象署公開頁面，
絕不用 API 網址。本檔全部離線 fixture，不連網、不呼叫 CWA API。
"""
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from transbrief_v2 import cwa
from transbrief_v2.candidate_pool import build_candidate_pool, load_sources

TZ_TPE = timezone(timedelta(hours=8))
SOURCES = load_sources(Path(__file__).parents[1] / "data" / "sources.json")
FAKE_KEY = "CWA-TESTKEY-0000-FAKE"
FETCHED = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


def _source():
    return SOURCES["cwa"]


def _quake(no, content, web, origin, magnitude, areas):
    return {
        "EarthquakeNo": no,
        "ReportType": "地震報告",
        "ReportColor": "綠色",
        "ReportContent": content,
        "Web": web,
        "EarthquakeInfo": {
            "OriginTime": origin,
            "FocalDepth": 10.0,
            "Epicenter": {"Location": "花蓮縣政府東北方 30.0 公里 (位於花蓮縣近海)"},
            "EarthquakeMagnitude": {"MagnitudeType": "芮氏規模",
                                    "MagnitudeValue": magnitude},
        },
        "Intensity": {"ShakingArea": [
            {"AreaDesc": f"{county}地區最大震度 {level}",
             "CountyName": county, "AreaIntensity": level}
            for county, level in areas]},
    }


def _quake_payload():
    return {
        "success": "true",
        "result": {"resource_id": "E-A0015-001"},
        "records": {
            "datasetDescription": "顯著有感地震報告",
            "Earthquake": [
                # 規模 6.4 + 最大震度 5強：雙門檻都過。
                _quake(115001,
                       "01/02-03:04花蓮縣近海發生規模6.4有感地震，最大震度花蓮縣和平5強。",
                       "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026001",
                       "2026-01-02T03:04:05+08:00", 6.4,
                       [("花蓮縣", "5強"), ("宜蘭縣", "4級")]),
                # 規模 4.1 未達 5.0，但最大震度 4級達門檻：收。
                _quake(115002,
                       "01/02-04:10宜蘭縣近海發生規模4.1有感地震，最大震度宜蘭縣南澳4級。",
                       "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026002",
                       "2026-01-02T04:10:00+08:00", 4.1,
                       [("宜蘭縣", "4級"), ("花蓮縣", "3級")]),
                # 規模 4.5、最大震度 3級：兩門檻都未達，不收。
                _quake(115003,
                       "01/02-05:20臺東縣近海發生規模4.5有感地震，最大震度臺東縣3級。",
                       "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026003",
                       "2026-01-02T05:20:00+08:00", 4.5,
                       [("臺東縣", "3級")]),
                # Web 欄位缺失：備援連結指向官網最近地震頁。
                {k: v for k, v in _quake(
                    115004,
                    "01/02-06:00嘉義縣近海發生規模5.2有感地震，最大震度嘉義縣4級。",
                    "", "2026-01-02T06:00:00+08:00", 5.2,
                    [("嘉義縣", "4級")]).items() if k != "Web"},
            ],
        },
    }


def _warning_payload(now=None):
    now = now or datetime.now(TZ_TPE)
    fmt = "%Y-%m-%d %H:%M:%S"
    live_end = (now + timedelta(hours=6)).strftime(fmt)
    dead_end = (now - timedelta(hours=1)).strftime(fmt)
    issue = now.strftime(fmt)

    def warning(name, phenomena, end, content):
        return {
            "datasetDescription": name,
            "datasetLanguage": "zh-TW",
            "issueTime": issue,
            "validTime": {"startTime": issue, "endTime": end},
            "contents": {"content": {"contentLanguage": "zh-TW",
                                     "contentText": content}},
            "hazardConditions": {"hazards": {"hazard": [
                {"info": {"language": "zh-TW", "phenomena": phenomena,
                          "significance": "特報",
                          "areas": {"area": [
                              {"location": {"locationName": "新北市"}},
                              {"location": {"locationName": "基隆市"}}]}}},
            ]}},
        }

    return {
        "success": "true",
        "records": {
            "datasetDescription": "天氣特報-各別天氣警特報之內容及所影響之區域",
            "dataset": [
                warning("低溫特報", "低溫", live_end,
                        "一、概述：今（27日）寒流影響，新北市、基隆市有持續10度左右或以下氣溫發生的機率，請注意保暖。"),
                warning("濃霧特報", "濃霧", dead_end,
                        "一、概述：能見度不足200公尺。（已過期，應被略過）"),
            ],
        },
    }


def _typhoon_payload():
    return {
        "success": "true",
        "records": {
            "alert": {
                "identifier": "CWA-Weather_typhoon-warning_202612270830000000",
                "sender": "weather@cwa.gov.tw",
                "sent": "2026-12-27T08:30:00+08:00",
                "status": "Actual", "msgType": "Alert", "scope": "Public",
                "info": {
                    "language": "zh-TW", "category": "Met", "event": "颱風",
                    "urgency": "Immediate", "severity": "Severe",
                    "certainty": "Observed",
                    "effective": "2026-12-27T08:30:00+08:00",
                    "onset": "2026-12-27T08:30:00+08:00",
                    "expires": "2026-12-27T11:30:00+08:00",
                    "senderName": "中央氣象署",
                    "headline": "海上陸上颱風警報",
                    "description": "中度颱風 測試（國際命名 TEST）27日8時的中心位置在北緯 22.0 度，東經 122.0 度，即在臺東的東南東方約 200 公里之海面上。",
                    "web": "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html",
                    "area": {"areaDesc": "臺東縣、屏東縣"},
                    "typhoon-info": {
                        "typhoon_name": "TEST",
                        "cwa_typhoon_name": "測試",
                    },
                    "parameter": [
                        {"valueName": "profile:CAP-TWP:Event:1.0",
                         "value": "typhoon"},
                    ],
                },
            },
        },
    }


class CwaCatalogTests(unittest.TestCase):
    def test_cwa_present_green_taiwan(self):
        src = _source()
        self.assertEqual(src["zone"], "taiwan")
        self.assertEqual(src["license"]["level"], "green")
        self.assertEqual(src["license"]["usage"], "summary")
        self.assertEqual(src["license"]["url"], "https://data.gov.tw/license")
        self.assertTrue(src["enabled"])
        # feedUrl 是 API 基底（只作抓取），公開故事主機都在 allowedHosts。
        self.assertEqual(src["feedUrl"],
                         "https://opendata.cwa.gov.tw/api/v1/rest/datastore")
        for host in ("www.cwa.gov.tw", "cwa.gov.tw", "scweb.cwa.gov.tw"):
            self.assertIn(host, src["allowedHosts"])

    def test_api_host_never_a_story_link(self):
        # 即使 payload 把 web 指向 API 主機，候選建立也要擋下。
        payload = _typhoon_payload()
        payload["records"]["alert"]["info"]["web"] = (
            "https://opendata.cwa.gov.tw/api/v1/rest/datastore/W-C0034-001")
        items = cwa.parse_cwa_typhoon(_source(), payload, fetched_at=FETCHED)
        self.assertEqual(items, [])


class CwaEarthquakeParseTests(unittest.TestCase):
    def test_threshold_and_fields(self):
        items = cwa.parse_cwa_earthquakes(
            _source(), _quake_payload(), fetched_at=FETCHED, max_items=8)
        self.assertEqual(len(items), 3)
        first = items[0]
        self.assertEqual(first["sourceId"], "cwa")
        self.assertEqual(first["zone"], "taiwan")
        self.assertEqual(first["licenseLevel"], "green")
        self.assertEqual(first["originalTitle"],
                         "花蓮縣近海發生規模6.4有感地震，最大震度花蓮縣和平5強")
        self.assertEqual(first["originalUrl"],
                         "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026001")
        # publishedAt 以 UTC ISO 儲存，時刻與 +08:00 原始值相同。
        self.assertEqual(datetime.fromisoformat(first["publishedAt"]),
                         datetime(2026, 1, 2, 3, 4, 5, tzinfo=TZ_TPE))
        self.assertIn("規模6.4", first["originalSummary"])

    def test_intensity_only_pass_and_double_fail(self):
        items = cwa.parse_cwa_earthquakes(
            _source(), _quake_payload(), fetched_at=FETCHED, max_items=8)
        titles = [i["originalTitle"] for i in items]
        self.assertTrue(any("宜蘭縣近海發生規模4.1" in t for t in titles))
        self.assertFalse(any("臺東縣近海" in t for t in titles))

    def test_missing_web_falls_back_to_public_index(self):
        items = cwa.parse_cwa_earthquakes(
            _source(), _quake_payload(), fetched_at=FETCHED, max_items=8)
        fallback = [i for i in items if "嘉義縣近海" in i["originalTitle"]]
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["originalUrl"], cwa.CWA_EARTHQUAKE_PAGE)


class CwaWarningParseTests(unittest.TestCase):
    def test_warning_fields_and_expired_skipped(self):
        items = cwa.parse_cwa_warnings(
            _source(), _warning_payload(), fetched_at=FETCHED, max_items=8)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["originalTitle"], "中央氣象署發布低溫特報")
        self.assertEqual(item["originalUrl"], cwa.CWA_WARNING_PAGE)
        self.assertIn("寒流影響", item["originalSummary"])


class CwaTyphoonParseTests(unittest.TestCase):
    def test_typhoon_fields(self):
        items = cwa.parse_cwa_typhoon(
            _source(), _typhoon_payload(), fetched_at=FETCHED, max_items=8)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["originalTitle"], "測試颱風：海上陸上颱風警報")
        self.assertEqual(item["originalUrl"],
                         "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html")
        self.assertIn("警戒區域：臺東縣、屏東縣", item["originalSummary"])
        self.assertEqual(datetime.fromisoformat(item["publishedAt"]),
                         datetime(2026, 12, 27, 8, 30, tzinfo=TZ_TPE))


class CwaFetchGateTests(unittest.TestCase):
    def test_no_key_skips_without_network(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            items = cwa.fetch_cwa_candidates(
                _source(),
                fetch_json=lambda d, k: (_ for _ in ()).throw(
                    AssertionError("network!")))
        self.assertEqual(items, [])

    def test_empty_key_skips(self):
        with mock.patch.dict(os.environ, {"CWA_API_KEY": "  "}):
            self.assertEqual(cwa.fetch_cwa_candidates(_source()), [])

    def test_fetch_merges_three_datasets_with_fake_key(self):
        payloads = {"W-C0033-002": _warning_payload(),
                    "W-C0034-001": _typhoon_payload(),
                    "E-A0015-001": _quake_payload()}
        requested = []

        def fake_fetch(dataset_id, api_key):
            requested.append((dataset_id, api_key))
            return payloads[dataset_id]

        with mock.patch.dict(os.environ, {"CWA_API_KEY": FAKE_KEY}):
            items = cwa.fetch_cwa_candidates(
                _source(), max_items=8, fetch_json=fake_fetch)
        self.assertEqual({d for d, _ in requested},
                         {"W-C0033-002", "W-C0034-001", "E-A0015-001"})
        self.assertTrue(all(k == FAKE_KEY for _, k in requested))
        # 警特報 1 + 颱風 1 + 地震 3（門檻後）= 5
        self.assertEqual(len(items), 5)
        for item in items:
            # 故事連結不得含 API 主機、金鑰或 Authorization 參數。
            self.assertNotIn("opendata.cwa.gov.tw", item["originalUrl"])
            self.assertNotIn(FAKE_KEY, item["originalUrl"])
            self.assertNotIn("Authorization", item["originalUrl"])
            self.assertEqual(item["zone"], "taiwan")

    def test_dataset_url_carries_key_as_parameter(self):
        url = cwa._cwa_dataset_url("E-A0015-001", FAKE_KEY)
        self.assertIn(f"Authorization={FAKE_KEY}", url)
        self.assertTrue(url.startswith(
            "https://opendata.cwa.gov.tw/api/v1/rest/datastore/E-A0015-001?"))


class CwaPoolIntegrationTests(unittest.TestCase):
    def test_pool_routes_cwa_through_api_fetcher(self):
        now_utc = datetime.now(timezone.utc)
        now_tpe = now_utc.astimezone(TZ_TPE)
        origin = (now_tpe - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        quakes = {"success": "true", "records": {"Earthquake": [
            _quake(1, "花蓮縣近海發生規模6.4有感地震，最大震度花蓮縣和平5強。",
                   "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/pool1",
                   origin, 6.4, [("花蓮縣", "5強")]),
            _quake(2, "宜蘭縣近海發生規模4.1有感地震，最大震度宜蘭縣南澳4級。",
                   "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/pool2",
                   origin, 4.1, [("宜蘭縣", "4級")]),
            _quake(3, "臺東縣近海發生規模4.5有感地震，最大震度臺東縣3級。",
                   "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/pool3",
                   origin, 4.5, [("臺東縣", "3級")]),
        ]}}
        payloads = {"W-C0033-002": _warning_payload(now_tpe),
                    "W-C0034-001": {},
                    "E-A0015-001": quakes}

        def fake_fetch_json(dataset_id, api_key):
            return payloads[dataset_id]

        def forbidden_fetch(source):
            raise AssertionError("cwa 不應走 RSS fetch")

        subset = {"cwa": _source()}
        with mock.patch.dict(os.environ, {"CWA_API_KEY": FAKE_KEY}):
            with mock.patch.object(cwa, "_fetch_cwa_json",
                                   side_effect=fake_fetch_json):
                result = build_candidate_pool(subset, forbidden_fetch,
                                              now=now_utc)
        # 現行警特報 1 + 過門檻地震 2 = 3（未達門檻的臺東地震在解析器就擋下）
        self.assertEqual(result["counts"], {"taiwan": 3, "international": 0})
        health = result["health"][0]
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["rejected"], [])
        for entry in result["candidates"]:
            self.assertEqual(entry["candidate"]["sourceId"], "cwa")
            self.assertNotIn("opendata.cwa.gov.tw",
                             entry["candidate"]["originalUrl"])


if __name__ == "__main__":
    unittest.main()
