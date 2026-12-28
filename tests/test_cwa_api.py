"""氣象署收錄（2026-12-27 站主交辦）：中央氣象署開放資料 API。

授權查證綠燈（政府資料開放授權條款第 1 版，平臺使用規範確認可商用、
需顯名聲明）。抓取模式 fetch=cwa_api：金鑰只從環境變數 CWA_API_KEY
讀，未設定自動跳過；故事連結一律指向氣象署公開頁面，絕不用 API
網址。本檔全部離線 fixture，不連網、不呼叫 CWA API、不耗額度。
"""
import datetime as dt
import os
import unittest
from unittest import mock

import update_news as un
from redesign_rules import TAIWAN_SOURCE_IDS as RR_TAIWAN_IDS
from validate_news import APPROVED_SOURCE_HOSTS
import check_build
import build_site

FAKE_KEY = "CWA-TESTKEY-0000-FAKE"


def _source():
    return next(s for s in un.SOURCE_CATALOG if s["id"] == "cwa")


def _tpe_now() -> dt.datetime:
    return dt.datetime.now(un.TZ_TPE)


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


def _warning_payload():
    now = _tpe_now()
    fmt = "%Y-%m-%d %H:%M:%S"
    live_end = (now + dt.timedelta(hours=6)).strftime(fmt)
    dead_end = (now - dt.timedelta(hours=1)).strftime(fmt)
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


class CwaCatalogTest(unittest.TestCase):
    def test_cwa_present_green_taiwan(self):
        src = _source()
        self.assertEqual(src["fetch"], "cwa_api")
        self.assertEqual(src["region"], "TW")
        meta = un.license_metadata("cwa")
        self.assertEqual(meta["tier"], "green")
        self.assertEqual(meta["action"], "publish")
        self.assertEqual(meta["license_url"], "https://data.gov.tw/license")

    def test_cwa_taiwan_ids_synced_everywhere(self):
        self.assertIn("cwa", un.TAIWAN_SOURCE_IDS)
        self.assertIn("cwa", RR_TAIWAN_IDS)
        self.assertIn("cwa", check_build._TAIWAN_SOURCE_IDS)
        self.assertIn("cwa", un.SOURCE_FALLBACK_GROUPS["taiwan"])
        self.assertEqual(build_site.REGION_LABELS["cwa"], "台灣")
        self.assertEqual(un.zone_of_story(
            {"sourceId": "cwa", "region": "TW"}), "taiwan")

    def test_catalog_totals(self):
        # 2026-12-28 擴池第三批：boca（台灣）＋jma（國際）加入，
        # 總數 23 -> 25、台灣 14 -> 15、國際 9 -> 10。
        # 同日第二批・批次 A：國際 +7（mlit/mhlw/caa_jp/ecdc/fda/
        # cpsc/fsa），總數 25 -> 32、國際 10 -> 17、台灣維持 15。
        # 同日第二批・批次 B（重打包版）：國際 +3（treasury/mof_jp/
        # ecb），總數 32 -> 35、國際 17 -> 20、台灣維持 15。
        # 同日第二批・批次 C（重打包版）：國際 +7（eea/dfe/dcms/nsf/
        # jp_sports/bunka/bpa），總數 35 -> 42、國際 20 -> 27、台灣維持 15。
        ids = [s["id"] for s in un.SOURCE_CATALOG]
        self.assertEqual(len(ids), 42)
        taiwan = [i for i in ids if i in un.TAIWAN_SOURCE_IDS]
        self.assertEqual(len(taiwan), 15)
        self.assertEqual(len(ids) - len(taiwan), 27)

    def test_public_hosts_whitelisted_api_host_not(self):
        for host in ("www.cwa.gov.tw", "cwa.gov.tw", "scweb.cwa.gov.tw"):
            self.assertIn(host, un.ALLOWED_SOURCE_HOSTS)
        # API 主機只作後台抓取：不得進原文連結白名單／來源網域對照。
        # （validate_news 的 APPROVED_SOURCE_HOSTS 以網域尾綴比對，
        # cwa.gov.tw 是刻意放行的公開頁網域；擋 API 連結的是
        # update_news 的精確主機白名單與 source_host_matches，
        # 下面逐項驗證這兩道門。）
        self.assertNotIn("opendata.cwa.gov.tw", un.ALLOWED_SOURCE_HOSTS)
        self.assertNotIn("opendata.cwa.gov.tw",
                         un.SOURCE_ARTICLE_HOSTS["cwa"])
        self.assertNotIn("opendata.cwa.gov.tw", APPROVED_SOURCE_HOSTS)
        self.assertTrue(any(
            "cwa.gov.tw" == h or "cwa.gov.tw".endswith("." + h)
            for h in APPROVED_SOURCE_HOSTS))
        self.assertTrue(un.source_host_matches(
            "cwa", "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026001"))
        self.assertTrue(un.source_host_matches(
            "cwa", "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html"))
        self.assertFalse(un.source_host_matches(
            "cwa", "https://opendata.cwa.gov.tw/api/v1/rest/datastore/E-A0015-001"))
        self.assertFalse(un.source_host_matches(
            "cwa", "https://www.mof.gov.tw/x"))


class CwaEarthquakeParseTest(unittest.TestCase):
    def test_threshold_and_fields(self):
        items = un.parse_cwa_earthquakes(_source(), _quake_payload(), max_items=8)
        self.assertEqual(len(items), 3)
        first = items[0]
        self.assertEqual(first["sourceId"], "cwa")
        self.assertEqual(first["title"],
                         "花蓮縣近海發生規模6.4有感地震，最大震度花蓮縣和平5強")
        self.assertEqual(first["url"],
                         "https://scweb.cwa.gov.tw/zh-tw/earthquake/details/2026001")
        self.assertTrue(first["publishedAt"].startswith("2026-01-02T03:04:05"))
        self.assertIn("規模6.4", first["description"])

    def test_intensity_only_pass_and_double_fail(self):
        items = un.parse_cwa_earthquakes(_source(), _quake_payload(), max_items=8)
        titles = [i["title"] for i in items]
        self.assertTrue(any("宜蘭縣近海發生規模4.1" in t for t in titles))
        self.assertFalse(any("臺東縣近海" in t for t in titles))

    def test_missing_web_falls_back_to_public_index(self):
        items = un.parse_cwa_earthquakes(_source(), _quake_payload(), max_items=8)
        fallback = [i for i in items if "嘉義縣近海" in i["title"]]
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["url"], un.CWA_EARTHQUAKE_PAGE)


class CwaWarningParseTest(unittest.TestCase):
    def test_warning_fields_and_expired_skipped(self):
        items = un.parse_cwa_warnings(_source(), _warning_payload(), max_items=8)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["title"], "中央氣象署發布低溫特報")
        self.assertEqual(item["url"], un.CWA_WARNING_PAGE)
        self.assertIn("寒流影響", item["description"])
        self.assertEqual(item["sourceName"], "中央氣象署")


class CwaTyphoonParseTest(unittest.TestCase):
    def test_typhoon_fields(self):
        items = un.parse_cwa_typhoon(_source(), _typhoon_payload(), max_items=8)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["title"], "測試颱風：海上陸上颱風警報")
        self.assertEqual(item["url"],
                         "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html")
        self.assertIn("警戒區域：臺東縣、屏東縣", item["description"])
        self.assertTrue(item["publishedAt"].startswith("2026-12-27T08:30:00"))


class CwaFetchGateTest(unittest.TestCase):
    def test_no_key_skips_without_network(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(un, "_fetch_cwa_json",
                                   side_effect=AssertionError("network!")):
                self.assertEqual(un.fetch_source_articles(_source()), [])

    def test_empty_key_skips(self):
        with mock.patch.dict(os.environ, {"CWA_API_KEY": "  "}):
            self.assertEqual(un.fetch_cwa_api_articles(_source()), [])

    def test_fetch_merges_three_datasets_with_fake_key(self):
        payloads = {"W-C0033-002": _warning_payload(),
                    "W-C0034-001": _typhoon_payload(),
                    "E-A0015-001": _quake_payload()}
        requested = []

        def fake_fetch(dataset_id, api_key):
            requested.append((dataset_id, api_key))
            return payloads[dataset_id]

        with mock.patch.dict(os.environ, {"CWA_API_KEY": FAKE_KEY}):
            with mock.patch.object(un, "_fetch_cwa_json", side_effect=fake_fetch):
                items = un.fetch_cwa_api_articles(_source(), max_items=8)
        self.assertEqual({d for d, _ in requested},
                         {"W-C0033-002", "W-C0034-001", "E-A0015-001"})
        self.assertTrue(all(k == FAKE_KEY for _, k in requested))
        # 警特報 1 + 颱風 1 + 地震 3（門檻後）= 5
        self.assertEqual(len(items), 5)
        for item in items:
            # 故事連結不得含 API 主機、金鑰或 Authorization 參數。
            self.assertNotIn("opendata.cwa.gov.tw", item["url"])
            self.assertNotIn(FAKE_KEY, item["url"])
            self.assertNotIn("Authorization", item["url"])
            self.assertEqual(item["region"], "TW")

    def test_dataset_url_carries_key_as_parameter(self):
        url = un._cwa_dataset_url("E-A0015-001", FAKE_KEY)
        self.assertIn(f"Authorization={FAKE_KEY}", url)
        self.assertTrue(url.startswith(
            "https://opendata.cwa.gov.tw/api/v1/rest/datastore/E-A0015-001?"))


if __name__ == "__main__":
    unittest.main()
