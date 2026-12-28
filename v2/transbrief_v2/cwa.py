"""中央氣象署開放資料 API 抓取（2026-12-28 自新手版 main 同步，PR #40）。

新手版以 update_news.py 的 fetch=cwa_api 模式實作；v2 來源登錄表
（sources.json）沒有 fetch 模式欄位（schema additionalProperties=false），
故改以獨立模組 + candidate_pool 的 api_fetchers 註冊表接線，抓取能力
與新手版等價：

- 不是 RSS：opendata.cwa.gov.tw 的 REST datastore（JSON），授權碼以
  Authorization 查詢參數帶入。金鑰只從環境變數 CWA_API_KEY 讀
  （GitHub Secrets 注入 workflow），未設定時自動跳過、不報錯、不打網路。
- 金鑰不得寫進程式、fixture 或紀錄；錯誤訊息只印資料集代碼＋HTTP
  狀態／例外類型，絕不印出請求網址（網址含金鑰）。
- 收三組資料集：天氣警特報 W-C0033-002、颱風警報 W-C0034-001、
  顯著有感地震 E-A0015-001（地震門檻：規模 5.0 以上或最大震度 4 級
  以上，站主定案）。
- 故事的公開連結一律指向氣象署公開頁面（警特報頁／地震報告各自的
  Web 欄位），絕不使用 API 網址；本模組另在候選建立時硬擋
  opendata.cwa.gov.tw 主機（v2 的 allowedHosts 單一清單同時含抓取
  主機與公開主機，故在此補上新手版「精確主機白名單」的等價防線）。
- CWA 時間戳是無時區的台北時間，解析時補 +08:00（新手版同）。
- 內容只轉述氣象署發布的警特報、颱風警報與地震報告，不自行發布
  預報（氣象法界線）。

授權：政府資料開放授權條款第 1 版，綠燈（2026-12-27 查證，見
transbrief-sources-licenses.md）。
"""
from __future__ import annotations

import hashlib
import html as html_module
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from .candidate_pool import USER_AGENT, dedupe_key, normalize_url

TZ_TPE = timezone(timedelta(hours=8))

CWA_API_BASE = "https://opendata.cwa.gov.tw/api/v1/rest/datastore"
# 氣象署官網「天氣警特報」公開頁（警特報與颱風警報的故事連結）。
CWA_WARNING_PAGE = "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html"
# 氣象署官網「最近地震」公開頁（地震報告 Web 欄位缺失時的備援連結）。
CWA_EARTHQUAKE_PAGE = "https://www.cwa.gov.tw/V8/C/E/index.html"
# 顯著有感地震收錄門檻：規模 5.0 以上，或最大震度 4 級以上（站主定案）。
CWA_QUAKE_MIN_MAGNITUDE = 5.0
CWA_QUAKE_MIN_INTENSITY = 4
# 故事連結只准落在這三個公開主機；API 主機只作後台抓取，永不入列。
CWA_PUBLIC_HOSTS = {"www.cwa.gov.tw", "cwa.gov.tw", "scweb.cwa.gov.tw"}
CWA_API_HOST = "opendata.cwa.gov.tw"


def _cwa_api_key() -> str:
    return (os.environ.get("CWA_API_KEY") or "").strip()


def _cwa_dataset_url(dataset_id: str, api_key: str) -> str:
    query = urllib.parse.urlencode({"Authorization": api_key, "format": "JSON"})
    return f"{CWA_API_BASE}/{dataset_id}?{query}"


def _fetch_cwa_json(dataset_id: str, api_key: str) -> dict[str, Any]:
    """Fetch one CWA dataset as JSON; {} on any failure (never raises).

    Error output names only the dataset and the HTTP status / exception
    type — the request URL carries the API key and is never printed.
    """
    req = urllib.request.Request(
        _cwa_dataset_url(dataset_id, api_key),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"SKIP: 中央氣象署 {dataset_id} 抓取失敗（HTTP {exc.code}），略過此資料集")
    except Exception as exc:  # network / JSON errors
        print(f"SKIP: 中央氣象署 {dataset_id} 抓取失敗（{type(exc).__name__}），略過此資料集")
    return {}


def _cwa_datetime(value: Any) -> datetime:
    """Parse a CWA timestamp as Taipei time.

    CWA timestamps are Taipei local time and often carry no offset;
    treating offset-less values as UTC would shift them 8 hours, so an
    explicit +08:00 is appended first when no offset is present.
    """
    text = str(value or "").strip()
    if not text:
        return datetime.now(TZ_TPE)
    iso = text.replace(" ", "T")
    if not re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", iso):
        iso += "+08:00"
    try:
        parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(TZ_TPE)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ_TPE)
    return parsed


def _strip_html(text: str) -> str:
    return html_module.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def _as_list(value: Any) -> list:
    """XML->JSON conversions emit a dict for a single element, a list
    for repeated ones; normalise both to a list."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _walk_dicts(node: Any):
    """Yield every dict in a nested JSON structure, depth-first."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_dicts(value)


def _first_text(node: Any, key: str) -> str:
    for sub in _walk_dicts(node):
        value = sub.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _all_texts(node: Any, key: str) -> list[str]:
    out: list[str] = []
    for sub in _walk_dicts(node):
        value = sub.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in out:
            out.append(value.strip())
    return out


def _cwa_candidate(source: Mapping[str, Any], title: str, url: str,
                   description: str, published: datetime,
                   fetched_at: datetime) -> dict[str, Any] | None:
    """Build one v2 candidate with the same URL gates as新手版 _cwa_item.

    與 parse_feed 的候選同格式；candidateId 把標題一併雜湊，因為多則
    警特報共用同一公開頁網址，只雜湊網址會撞號。
    """
    url = (url or "").strip()
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if not title or not url.startswith("https://"):
        return None
    if host == CWA_API_HOST or host not in CWA_PUBLIC_HOSTS:
        return None
    normalized = normalize_url(url)
    return {
        "schemaVersion": "2.0",
        "candidateId": f"cwa-{hashlib.sha256(f'{normalized}|{title}'.encode()).hexdigest()[:16]}",
        "sourceId": source["sourceId"], "sourceIndex": 0, "zone": source["zone"],
        "originalTitle": title, "originalUrl": url,
        "publishedAt": published.astimezone(timezone.utc).isoformat(),
        "fetchedAt": fetched_at.astimezone(timezone.utc).isoformat(),
        "licenseLevel": source["license"]["level"],
        "dedupeKey": dedupe_key(title, url),
        # 綠燈來源保留摘要（仍是不可信外部文字，與 parse_feed 同）。
        "originalSummary": (description or "")[:2000],
    }


def parse_cwa_warnings(source: Mapping[str, Any], payload: dict[str, Any],
                       *, fetched_at: datetime, max_items: int = 5,
                       now: datetime | None = None) -> list[dict[str, Any]]:
    """Parse W-C0033-002（天氣警特報：各別警特報內容及影響區域）.

    The JSON mirrors the product XML: one dataset node per warning type
    carrying datasetDescription + issueTime + contents/contentText +
    hazardConditions (phenomena/significance/locationName).  The walk
    tolerates the CAP-style envelope some deliveries wrap it in.  A
    warning whose valid end time has passed is skipped.
    """
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    now = now or datetime.now(TZ_TPE)
    for node in _walk_dicts(payload.get("records") or {}):
        name = str(node.get("datasetDescription") or "").strip()
        issue = str(node.get("issueTime") or "").strip()
        if not name or not issue:
            continue
        if not (_first_text(node, "contentText") or "hazardConditions" in node):
            continue
        end_text = str(node.get("endTime") or "").strip()
        valid = node.get("validTime")
        if not end_text and isinstance(valid, dict):
            end_text = str(valid.get("endTime") or "").strip()
        if end_text and _cwa_datetime(end_text) < now:
            continue  # 特報有效期已過，不再是新聞
        phenomena = _first_text(node, "phenomena")
        significance = _first_text(node, "significance")
        base = f"{phenomena}{significance}" if phenomena else name
        key = (base, issue)
        if key in seen:
            continue
        seen.add(key)
        content = _strip_html(_first_text(node, "contentText"))
        item = _cwa_candidate(source, f"中央氣象署發布{base}", CWA_WARNING_PAGE,
                              content, _cwa_datetime(issue), fetched_at)
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


def parse_cwa_typhoon(source: Mapping[str, Any], payload: dict[str, Any],
                      *, fetched_at: datetime,
                      max_items: int = 5) -> list[dict[str, Any]]:
    """Parse W-C0034-001（颱風警報，CAP 格式）.

    Each CAP info block carries headline / description / effective /
    areaDesc and usually a web element pointing at the public warning
    page; the typhoon name rides in cwa_typhoon_name.  Only info blocks
    about typhoons are taken.
    """
    items: list[dict[str, Any]] = []
    sent = _first_text(payload, "sent")
    for node in _walk_dicts(payload.get("records") or {}):
        headline = str(node.get("headline") or "").strip()
        if not headline:
            continue
        event = str(node.get("event") or "")
        if "颱風" not in headline and "颱風" not in event:
            continue
        # 颱風中文名在 <typhoon-info> 區塊是元素鍵；在 CAP parameter
        # 形式則是 valueName/value 配對，兩種都收。
        typhoon_name = _first_text(node, "cwa_typhoon_name")
        if not typhoon_name:
            for sub in _walk_dicts(node):
                if "cwa_typhoon_name" in str(sub.get("valueName") or ""):
                    typhoon_name = str(sub.get("value") or "").strip()
                    if typhoon_name:
                        break
        title = headline
        if typhoon_name and typhoon_name not in headline:
            title = f"{typhoon_name}颱風：{headline}"
        description = _strip_html(str(node.get("description") or ""))
        areas = _all_texts(node, "areaDesc")
        if areas:
            area_line = f"警戒區域：{'、'.join(areas)}"
            if area_line not in description:
                description = f"{description}（{area_line}）" if description else area_line
        url = str(node.get("web") or "").strip() or CWA_WARNING_PAGE
        published = _cwa_datetime(node.get("effective") or node.get("onset") or sent)
        item = _cwa_candidate(source, title, url, description, published, fetched_at)
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


def _cwa_max_intensity(quake: dict[str, Any]) -> tuple[int, str]:
    """Highest AreaIntensity in a quake record ('5強' -> (5, '5強'))."""
    best, best_text = 0, ""
    intensity = quake.get("Intensity")
    areas = intensity.get("ShakingArea") if isinstance(intensity, dict) else None
    for area in _as_list(areas):
        if not isinstance(area, dict):
            continue
        text = str(area.get("AreaIntensity") or "").strip()
        match = re.match(r"(\d+)", text)
        if match and int(match.group(1)) > best:
            best, best_text = int(match.group(1)), text
    return best, best_text


def parse_cwa_earthquakes(source: Mapping[str, Any], payload: dict[str, Any],
                          *, fetched_at: datetime,
                          max_items: int = 5) -> list[dict[str, Any]]:
    """Parse E-A0015-001（顯著有感地震報告）with the站主門檻.

    A report enters the pool only at magnitude >= 5.0 or maximum
    intensity >= 4 （級）; smaller reports are dropped here, not later.
    The public link is the record's own Web field (地震測報中心 report
    page); the API URL is never used as a story link.
    """
    items: list[dict[str, Any]] = []
    records = payload.get("records") or {}
    quakes = records.get("Earthquake") if isinstance(records, dict) else None
    for quake in _as_list(quakes):
        if not isinstance(quake, dict):
            continue
        info = quake.get("EarthquakeInfo") or {}
        magnitude_info = info.get("EarthquakeMagnitude") or {}
        try:
            magnitude = float(magnitude_info.get("MagnitudeValue"))
        except (TypeError, ValueError):
            continue
        max_intensity, max_intensity_text = _cwa_max_intensity(quake)
        if magnitude < CWA_QUAKE_MIN_MAGNITUDE and max_intensity < CWA_QUAKE_MIN_INTENSITY:
            continue
        content = _strip_html(str(quake.get("ReportContent") or ""))
        title = re.sub(r"^\d{1,2}/\d{1,2}-\d{1,2}:\d{2}", "", content).strip().rstrip("。")
        if not title:
            epicenter = info.get("Epicenter") or {}
            location = str(epicenter.get("Location") or "").strip()
            title = f"{location}發生規模 {magnitude:g} 有感地震"
            if max_intensity_text:
                title += f"，最大震度{max_intensity_text}"
        url = str(quake.get("Web") or "").strip() or CWA_EARTHQUAKE_PAGE
        published = _cwa_datetime(
            info.get("OriginTime") or quake.get("OriginTime") or "")
        item = _cwa_candidate(source, title, url, content, published, fetched_at)
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


# 資料集 -> 解析器（順序即合併優先序：警特報、颱風、地震）。
CWA_DATASET_PARSERS = (
    ("W-C0033-002", parse_cwa_warnings),
    ("W-C0034-001", parse_cwa_typhoon),
    ("E-A0015-001", parse_cwa_earthquakes),
)


def fetch_cwa_candidates(
    source: Mapping[str, Any],
    *,
    now: datetime | None = None,
    max_items: int = 5,
    fetch_json: Callable[[str, str], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """candidate_pool 的 api_fetchers 介面：回傳 v2 候選清單。

    未設定 CWA_API_KEY 時回空清單（不打網路、不報錯），與新手版
    fetch_cwa_api_articles 的略過行為一致。
    """
    key = _cwa_api_key()
    if not key:
        print(f"SKIP: {source['name']['zh']} 未設定 CWA_API_KEY，自動略過（不影響其他來源）")
        return []
    fetch_json = fetch_json or _fetch_cwa_json
    fetched_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    per_dataset = max(2, max_items // 2)
    warnings: list[dict[str, Any]] = []
    typhoons: list[dict[str, Any]] = []
    quakes: list[dict[str, Any]] = []
    buckets = {"W-C0033-002": warnings, "W-C0034-001": typhoons,
               "E-A0015-001": quakes}
    for dataset_id, parser in CWA_DATASET_PARSERS:
        payload = fetch_json(dataset_id, key)
        if payload:
            buckets[dataset_id].extend(
                parser(source, payload, fetched_at=fetched_at,
                       max_items=per_dataset))
    # W-C0033-002 也含颱風警報條目；已有專屬 CAP 颱風警報時，
    # 丟掉警特報那邊的泛用颱風條目，避免同一事件兩則候選。
    if typhoons:
        warnings = [w for w in warnings
                    if w["originalTitle"] != "中央氣象署發布颱風警報"]
    items = warnings + typhoons + quakes
    items.sort(key=lambda entry: entry["publishedAt"], reverse=True)
    items = items[:max_items]
    for index, item in enumerate(items):
        item["sourceIndex"] = index
    if not items:
        print(f"SKIP: {source['name']['zh']} 三組資料集目前無符合門檻的內容，自動略過")
    return items
