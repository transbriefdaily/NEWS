#!/usr/bin/env python3
"""TransBrief automated news updater with v1beta model discovery and 404 diagnostics."""

from __future__ import annotations

import datetime as dt
import copy
import email.utils
import gzip
import html
import json
import unicodedata
import os
import random
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
MAX_RETRIES = 2
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}
TZ_TPE = dt.timezone(dt.timedelta(hours=8))
DISCOVERED_MODELS: list[str] = []
MAX_FALLBACK_STORIES = 6  # 補位超過 6 則就保留上一版，不降低品質門檻
TAIWAN_SOURCE_IDS = {"tw_ey", "moea", "nstc", "moa", "mol", "mohw", "moe"}
TAIWAN_CANDIDATE_RESERVE = 12  # 台灣候選保留配額，不被 42 則總上限截斷

def zone_of_story(story: dict) -> str:
    """Zone from explicit field, else Taiwan source id / TW region."""
    if story.get("zone") in ("taiwan", "international"):
        return story["zone"]
    if str(story.get("sourceId") or "") in TAIWAN_SOURCE_IDS:
        return "taiwan"
    if str(story.get("region") or "").upper() == "TW":
        return "taiwan"
    return "international"
GEMINI_TIME_BUDGET_SECONDS = 12 * 60
SOURCE_FETCH_BUDGET_SECONDS = 3 * 60
SOURCE_HEALTH: dict[str, dict[str, Any]] = {}

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
NEWS_JSON_PATH = (PUBLIC_DIR / "news.json") if (PUBLIC_DIR / "news.json").exists() else (ROOT_DIR / "news.json")
ARCHIVE_JSON_PATH = (
    (PUBLIC_DIR / "news_archive.json") if (PUBLIC_DIR / "news_archive.json").exists() else (ROOT_DIR / "news_archive.json")
)

# 連結網域白名單：只控制原文連結可指向哪些網域，不代表授權狀態。
# 授權分級見 SOURCE_LICENSE_METADATA；紅燈來源已於 2026-12-24 移除
# （RNZ、BBC、ABC Australia、澳洲衛生部、巴西 gov.br）。
ALLOWED_SOURCE_HOSTS: set[str] = {
    "www.nasa.gov", "nasa.gov",
    "news.un.org",
    "www.state.gov", "state.gov",
    "en.wikinews.org", "zh.wikinews.org",
    "www.ey.gov.tw", "ey.gov.tw",
    "www.moea.gov.tw", "moea.gov.tw",
    "www.nstc.gov.tw", "nstc.gov.tw",
    "www.noaa.gov", "noaa.gov",
    "www.beehive.govt.nz", "beehive.govt.nz",
    "www.moa.gov.tw", "moa.gov.tw",
    "www.mol.gov.tw", "mol.gov.tw",
    "www.mohw.gov.tw", "mohw.gov.tw",
    "www.moe.gov.tw", "moe.gov.tw", "www.edu.tw", "edu.tw",
    "www.dol.gov", "dol.gov",
    "www.gov.uk", "gov.uk",
    "www.voanews.com", "voanews.com",
    "globalvoices.org", "www.globalvoices.org", "zht.globalvoices.org",
}

# 紅燈（禁止公開聚合）來源：發布門檻硬擋，補位也不得再用。
RED_LICENSE_SOURCE_IDS = {
    "bbc_china", "bbc_europe", "bbc_africa", "rnz_oceania",
    "abc_oceania", "au_health_oceania", "br_planalto", "br_mdic",
}
RED_LICENSE_HOSTS = {
    "bbc.com", "bbc.co.uk", "bbci.co.uk", "feeds.bbci.co.uk",
    "rnz.co.nz", "abc.net.au", "health.gov.au", "gov.br",
}

SOURCE_CATALOG: list[dict[str, str]] = [
    {"id": "tw_ey", "name": "行政院", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3"},
    {"id": "wikinews_zh", "name": "中文維基新聞", "category": "china", "region": "CN", "continent": "Asia", "url": "https://zh.wikinews.org/w/api.php?action=feedrecentchanges&feedformat=atom&namespace=0&limit=20"},
    {"id": "wikinews_oceania", "name": "English Wikinews Oceania", "category": "oceania", "region": "AU", "continent": "Oceania", "url": "https://en.wikinews.org/w/index.php?title=Special:RecentChangesLinked&target=Portal:Oceania&feed=atom&days=30&namespace=0"},
    {"id": "wikinews_europe", "name": "English Wikinews Europe", "category": "europe", "region": "EU", "continent": "Europe", "url": "https://en.wikinews.org/w/index.php?title=Special:RecentChangesLinked&target=Portal:Europe&feed=atom&days=30&namespace=0"},
    {"id": "wikinews_africa", "name": "English Wikinews Africa", "category": "africa", "region": "AF", "continent": "Africa", "url": "https://en.wikinews.org/w/index.php?title=Special:RecentChangesLinked&target=Portal:Africa&feed=atom&days=30&namespace=0"},
    {"id": "wikinews_south_america", "name": "English Wikinews South America", "category": "south_america", "region": "SA", "continent": "South America", "url": "https://en.wikinews.org/w/index.php?title=Special:RecentChangesLinked&target=Portal:South_America&feed=atom&days=30&namespace=0"},
    {"id": "nasa", "name": "NASA", "category": "space", "region": "US", "continent": "North America", "url": "https://www.nasa.gov/news-release/feed/"},
    {"id": "state_dept", "name": "U.S. Department of State", "category": "diplomacy", "region": "US", "continent": "North America", "url": "https://www.state.gov/rss-feed/press-releases/feed/"},
    {"id": "noaa", "name": "NOAA", "category": "science", "region": "US", "continent": "North America", "url": "https://www.noaa.gov/rss.xml"},
    {"id": "dol", "name": "U.S. Department of Labor", "category": "economy", "region": "US", "continent": "North America", "url": "https://www.dol.gov/rss/releases.xml"},
    {"id": "un_news", "name": "UN News", "category": "global", "region": "UN", "continent": "Global", "url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml"},
    {"id": "un_europe", "name": "UN News Europe", "category": "europe", "region": "EU", "continent": "Europe", "url": "https://news.un.org/feed/subscribe/en/news/region/europe/feed/rss.xml"},
    {"id": "un_africa", "name": "UN News Africa", "category": "africa", "region": "AF", "continent": "Africa", "url": "https://news.un.org/feed/subscribe/en/news/region/africa/feed/rss.xml"},
    {"id": "wikinews_en", "name": "English Wikinews", "category": "world", "region": "GLOBAL", "continent": "Global", "url": "https://en.wikinews.org/w/index.php?title=Special:RecentChanges&feed=atom&days=30&namespace=0"},
    {"id": "govuk", "name": "GOV.UK", "category": "europe", "region": "GB", "continent": "Europe", "url": "https://www.gov.uk/search/news-and-communications.atom"},
    {"id": "voa", "name": "Voice of America", "category": "world", "region": "US", "continent": "North America", "url": "https://www.voanews.com/api/"},
    {"id": "global_voices", "name": "Global Voices", "category": "world", "region": "GLOBAL", "continent": "Global", "url": "https://globalvoices.org/feed/"},
    {"id": "beehive", "name": "Beehive (New Zealand Government)", "category": "oceania", "region": "NZ", "continent": "Oceania", "url": "https://www.beehive.govt.nz/rss.xml"},
    {"id": "moea", "name": "經濟部", "category": "economy", "region": "TW", "continent": "Asia", "url": "https://www.moea.gov.tw/Mns/populace/news/NewsRSSdetail.aspx?Kind=1"},
    {"id": "moa", "name": "農業部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.moa.gov.tw/open_data.php?format=rss&func=news_agri"},
    {"id": "nstc", "name": "國家科學及技術委員會", "category": "science", "region": "TW", "continent": "Asia", "url": "https://www.nstc.gov.tw/nstc/rss/news"},
    # Added 2026-12-24: four Taiwan sources could not fill 台灣7 when
    # 經濟部 403s and 國科會 is stale; these three ministry feeds were
    # verified live with fresh (<48h) items the same evening.
    {"id": "mol", "name": "勞動部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.mol.gov.tw/1607/1632/1633/RssList"},
    {"id": "mohw", "name": "衛生福利部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.mohw.gov.tw/rss-16-1.html"},
    {"id": "moe", "name": "教育部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.moe.gov.tw/Rss_News.aspx?n=9E7AC85F1954DDA8"},
]


# 每個編輯區塊都有替補順序；某來源 403、逾時或 XML 失敗，就繼續下一個。
SOURCE_FALLBACK_GROUPS: dict[str, list[str]] = {
    "taiwan": ["tw_ey", "moea", "mol", "mohw", "moe", "nstc", "moa"],
    "china": ["wikinews_zh", "voa", "global_voices"],
    "europe": ["govuk", "un_europe", "wikinews_europe", "wikinews_en", "un_news", "global_voices"],
    "africa": ["un_africa", "wikinews_africa", "un_news", "wikinews_en", "global_voices", "voa"],
    "north_america": ["voa", "state_dept", "noaa", "dol", "nasa"],
    "south_america": ["wikinews_south_america", "global_voices", "un_news", "wikinews_en"],
    "oceania": ["beehive", "wikinews_oceania", "global_voices", "un_news"],
}

# 每來源授權 metadata（2026-12-24 官方條款查證）。
# tier: green=可商用附標示；yellow=有限制（強制自撰摘要、不保留來源摘要原文）；
# red=禁止公開聚合（已移除，發布門檻硬擋）。
_TW_LICENSE = {
    "tier": "green", "license_name": "政府資料開放授權條款－第1版",
    "license_url": "https://data.gov.tw/license", "action": "publish",
}
SOURCE_LICENSE_METADATA: dict[str, dict[str, str]] = {
    "tw_ey": dict(_TW_LICENSE), "moea": dict(_TW_LICENSE),
    "moa": dict(_TW_LICENSE), "nstc": dict(_TW_LICENSE),
    "mohw": dict(_TW_LICENSE), "moe": dict(_TW_LICENSE),
    "mol": {**_TW_LICENSE, "tier": "yellow", "action": "facts_only",
            "note": "RSS 專頁「僅供閱讀」與開放宣告矛盾，只用改寫版"},
    "wikinews_zh": {"tier": "green", "license_name": "CC BY 4.0（2025-01-30 前內容為 CC BY 2.5）",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/deed.zh-hant", "action": "publish"},
    "wikinews_en": {"tier": "green", "license_name": "CC BY 4.0（2024-12-16 前內容為 CC BY 2.5）",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/", "action": "publish"},
    "wikinews_oceania": {"tier": "green", "license_name": "CC BY 4.0（2024-12-16 前內容為 CC BY 2.5）",
                         "license_url": "https://creativecommons.org/licenses/by/4.0/", "action": "publish"},
    "wikinews_europe": {"tier": "green", "license_name": "CC BY 4.0（2024-12-16 前內容為 CC BY 2.5）",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/", "action": "publish"},
    "wikinews_africa": {"tier": "green", "license_name": "CC BY 4.0（2024-12-16 前內容為 CC BY 2.5）",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/", "action": "publish"},
    "wikinews_south_america": {"tier": "green", "license_name": "CC BY 4.0（2024-12-16 前內容為 CC BY 2.5）",
                               "license_url": "https://creativecommons.org/licenses/by/4.0/", "action": "publish"},
    "nasa": {"tier": "green", "license_name": "NASA 公開資料（原則上無著作權，第三方素材除外）",
             "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/", "action": "publish"},
    "noaa": {"tier": "green", "license_name": "NOAA 公有領域（第三方素材除外）",
             "license_url": "https://www.noaa.gov/noaa-collections/photo-library", "action": "publish"},
    "state_dept": {"tier": "green", "license_name": "美國國務院公有領域（未標示著作權者；第三方照片除外）",
                   "license_url": "https://www.state.gov/copyright-information", "action": "publish"},
    "dol": {"tier": "green", "license_name": "美國勞工部公有領域（第三方內容除外）",
            "license_url": "https://www.dol.gov/general/aboutdol/copyright", "action": "publish"},
    "un_news": {"tier": "yellow", "license_name": "UN News 新聞素材（適當標示＋通知聯合國）",
                "license_url": "https://media.un.org/en/copyright_use", "action": "facts_only"},
    "un_europe": {"tier": "yellow", "license_name": "UN News 新聞素材（適當標示＋通知聯合國）",
                  "license_url": "https://media.un.org/en/copyright_use", "action": "facts_only"},
    "un_africa": {"tier": "yellow", "license_name": "UN News 新聞素材（適當標示＋通知聯合國）",
                  "license_url": "https://media.un.org/en/copyright_use", "action": "facts_only"},
    "govuk": {"tier": "green", "license_name": "Open Government Licence v3.0",
              "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", "action": "publish"},
    "voa": {"tier": "green", "license_name": "VOA 自製內容公有領域（AP 等第三方內容除外，逐篇排除）",
            "license_url": "https://www.insidevoa.com/a/1686739.html", "action": "publish"},
    "global_voices": {"tier": "green", "license_name": "CC BY（Global Voices）",
                      "license_url": "https://globalvoices.org/about/global-voices-attribution-policy/", "action": "publish"},
    "beehive": {"tier": "green", "license_name": "Beehive Crown copyright（免費重製含翻譯，準確＋註明來源）",
                "license_url": "https://www.beehive.govt.nz/copyright", "action": "publish"},
}

def license_metadata(source_id: str) -> dict[str, str]:
    return SOURCE_LICENSE_METADATA.get(str(source_id or ""), {
        "tier": "red", "license_name": "未查證授權", "license_url": "", "action": "disabled",
    })

def license_tier(source_id: str) -> str:
    return license_metadata(source_id)["tier"]


def ordered_source_catalog() -> list[dict[str, str]]:
    by_id = {source["id"]: source for source in SOURCE_CATALOG}
    ordered: list[dict[str, str]] = []
    seen: set[str] = set()
    for group, source_ids in SOURCE_FALLBACK_GROUPS.items():
        for source_id in source_ids:
            source = by_id.get(source_id)
            if source and source_id not in seen:
                ordered.append(source)
                seen.add(source_id)
    for source in SOURCE_CATALOG:
        if source["id"] not in seen:
            ordered.append(source)
            seen.add(source["id"])
    return ordered


def _is_allowed_https_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw.startswith("https://"):
        return False
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_SOURCE_HOSTS


_FEED_PATH_RE = re.compile(r"(?:\.xml$|/feed/?$|/rss(?:/|$)|rss\.xml$|feedformat=|format=rss)", re.I)

def _normalize_article_url(url: str) -> str:
    """Return a single-article https URL, or '' for feed/invalid URLs.

    Some feeds (e.g. U.S. Department of Labor) give http:// article
    links; those must be upgraded, not replaced with the RSS feed URL.
    """
    raw = (url or "").strip()
    if raw.startswith("http://"):
        raw = "https://" + raw[len("http://"):]
    if not _is_allowed_https_url(raw):
        return ""
    parsed = urllib.parse.urlparse(raw)
    if _FEED_PATH_RE.search(parsed.path or "") or _FEED_PATH_RE.search(parsed.query or ""):
        return ""
    return raw


def _strip_html(raw: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(value: str) -> dt.datetime:
    val = (value or "").strip()
    if val:
        try:
            parsed = email.utils.parsedate_to_datetime(val)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(TZ_TPE)
        except Exception:
            pass
        try:
            iso = val.replace("Z", "+00:00")
            parsed = dt.datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(TZ_TPE)
        except Exception:
            pass
    return dt.datetime.now(TZ_TPE)


def _request_json(request: urllib.request.Request, timeout: int = 30) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = _read_http_error_detail(exc)
        raise RuntimeError(detail) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"網路請求逾時或失敗：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON 解析失敗：{exc}") from exc


def _read_http_error_detail(exc: urllib.error.HTTPError) -> str:
    """Read and print HTTP error body safely without truncating key JSON fields."""
    body = ""
    try:
        raw = exc.read()
        body = raw.decode("utf-8", errors="replace").strip()
    except Exception as read_exc:
        body = f"<failed to read error body: {read_exc}>"
    headers_info = {
        k: v
        for k, v in (exc.headers.items() if exc.headers else [])
        if k.lower() in {"content-type", "x-goog-api-format-version", "retry-after"}
    }
    return (
        f"HTTP {exc.code} {exc.reason} | url={exc.geturl()} | "
        f"headers={headers_info} | body={body[:2000]}"
    )


def _is_daily_token_quota_exhausted(detail: str) -> bool:
    """Return True only for an explicit daily Gemini token quota exhaustion."""
    normalized = re.sub(r"\s+", " ", str(detail).lower())
    markers = (
        "input tokens per day limit exceeded",
        "output tokens per day limit exceeded",
        "tokens per day limit exceeded",
        "daily token limit exceeded",
        "daily quota exceeded",
        "quota exceeded for quota metric",
    )
    return any(marker in normalized for marker in markers)


def fetch_feed_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBriefBot/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
        },
    )
    xml_bytes = b""
    last_error = ""
    for fetch_attempt in range(1, 3):
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_bytes = resp.read()
                # Some feeds (e.g. UN News) return gzip even without
                # Accept-Encoding; urllib does not decompress for us.
                if xml_bytes[:2] == b"\x1f\x8b" or "gzip" in (resp.headers.get("Content-Encoding") or ""):
                    xml_bytes = gzip.decompress(xml_bytes)
            break
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code < 500 and exc.code != 429:
                break  # 4xx 重抓也一樣，直接用替補來源
        except Exception as exc:
            last_error = str(exc)
        if fetch_attempt < 2:
            print(f"RETRY: {source['name']} 第 {fetch_attempt}/2 次失敗（{last_error}），繼續重試")
            time.sleep(2)
    if not xml_bytes:
        print(f"SKIP: {source['name']} 重試後仍失敗（{last_error}），自動改用下一個替補來源")
        return []

    # Some government feeds return a UTF-8 BOM or the literal escaped text \ufeff before XML.
    xml_bytes = xml_bytes.lstrip(b"\xef\xbb\xbf\r\n\t ")
    for prefix in (b"\\ufeff", b"\\uFEFF"):
        if xml_bytes.startswith(prefix):
            xml_bytes = xml_bytes[len(prefix):].lstrip()
    stripped_prefix = xml_bytes[:120]
    if not stripped_prefix.startswith(b"<"):
        preview = stripped_prefix.decode("utf-8", errors="replace")
        print(f"SKIP: {source['name']} 回傳非 XML 內容（{preview!r}），自動改用下一個替補來源")
        return []

    try:
        # 容忍少數 RSS 內文未跳脫的 &，但不改動網址與新聞文字本身。
        xml_text = xml_bytes.decode("utf-8", errors="replace")
        xml_text = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9A-Fa-f]+;)", "&amp;", xml_text)
        xml_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", xml_text)
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        print(f"SKIP: {source['name']} XML 解析失敗（{exc}），自動改用下一個替補來源")
        return []

    items: list[dict[str, Any]] = []
    rss_items = root.findall(".//item")
    atom_entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    entries = rss_items if rss_items else atom_entries

    for entry in entries[:max_items]:
        title = _strip_html(
            entry.findtext("title")
            or entry.findtext("{http://www.w3.org/2005/Atom}title")
            or ""
        )
        link = (
            entry.findtext("link")
            or (entry.find("{http://www.w3.org/2005/Atom}link").attrib.get("href") if entry.find("{http://www.w3.org/2005/Atom}link") is not None else "")
            or entry.findtext("guid")
            or ""
        ).strip()
        # Never substitute the RSS feed URL for a missing article link:
        # 閱讀原文 must open the single article.
        safe_url = _normalize_article_url(link)
        if not safe_url:
            continue
        desc = _strip_html(
            entry.findtext("description")
            or entry.findtext("summary")
            or entry.findtext("{http://www.w3.org/2005/Atom}summary")
            or ""
        )
        pub = (
            entry.findtext("pubDate")
            or entry.findtext("updated")
            or entry.findtext("{http://www.w3.org/2005/Atom}updated")
            or ""
        )
        if not title:
            continue
        author = _strip_html(
            entry.findtext("{http://purl.org/dc/elements/1.1/}creator")
            or entry.findtext("author")
            or entry.findtext("{http://www.w3.org/2005/Atom}author/{http://www.w3.org/2005/Atom}name")
            or ""
        )
        # VOA 自製內容才是公有領域；AP/Reuters 等第三方稿逐篇排除。
        if source["id"] == "voa" and re.search(
            r"associated press|\bAP\b|reuters|afp", f"{author} {desc}", re.I
        ):
            continue
        items.append(
            {
                "sourceId": source["id"],
                "sourceName": source["name"],
                "category": source["category"],
                "region": source["region"],
                "continentHint": source.get("continent", ""),
                "title": title,
                "url": safe_url,
                "description": desc[:600],
                "author": author,
                "publishedAt": _parse_date(pub).isoformat(),
            }
        )
    return items


def _log_candidate_pool(collected: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = {}
    for entry in collected:
        key = str(entry.get("continentHint") or entry.get("category") or "?")
        counts[key] = counts.get(key, 0) + 1
    print(f"INFO: 候選池 {len(collected)} 則，洲別分布 {counts}", flush=True)


def source_health_summary(health: dict[str, dict[str, Any]]) -> str:
    ok = [f"{name}:{info.get('count', 0)}" for name, info in health.items() if info.get("ok")]
    bad = [name for name, info in health.items() if not info.get("ok")]
    return f"來源健康摘要：成功 {len(ok)} 個（{'、'.join(ok) or '無'}）；失敗/略過 {len(bad)} 個（{'、'.join(bad) or '無'}）"


def collect_diverse_articles() -> list[dict[str, Any]]:
    """Build a geographically balanced candidate pool.

    Every source is fetched once (cached), then candidates are taken
    round-robin across editorial groups so no region can fill the pool
    before the others are even fetched. The old version took up to 7
    Oceania plus 8+ Taiwan items into an 18-item pool and returned before
    China, Europe, Africa, North America or South America were fetched,
    which made the six-continent requirement almost impossible to meet.
    """
    by_id = {source["id"]: source for source in SOURCE_CATALOG}
    cache: dict[str, list[dict[str, Any]]] = {}
    deadline = time.monotonic() + SOURCE_FETCH_BUDGET_SECONDS
    SOURCE_HEALTH.clear()

    def entries_for(source_id: str) -> list[dict[str, Any]]:
        if source_id not in cache:
            source = by_id.get(source_id)
            if source is None:
                cache[source_id] = []
            elif time.monotonic() > deadline:
                print(f"WARN: 來源抓取超過總預算 {SOURCE_FETCH_BUDGET_SECONDS} 秒，略過 {source['name']}，用已抓到的候選池繼續")
                SOURCE_HEALTH[source["name"]] = {"ok": False, "count": 0, "reason": "budget"}
                cache[source_id] = []
            else:
                cache[source_id] = fetch_feed_articles(source, max_items=8)
                SOURCE_HEALTH[source["name"]] = {
                    "ok": bool(cache[source_id]),
                    "count": len(cache[source_id]),
                }
        return cache[source_id]

    def finish() -> list[dict[str, Any]]:
        _log_candidate_pool(collected)
        tw_n = sum(1 for e in collected if zone_of_story(e) == "taiwan")
        print(f"INFO: 候選池分區 台灣 {tw_n} 則、國際 {len(collected) - tw_n} 則", flush=True)
        if tw_n < 7:
            print(f"WARN: 台灣候選只有 {tw_n} 則（<7），本版可能需要台灣存檔補位或保留上一版", flush=True)
        print(f"INFO: {source_health_summary(SOURCE_HEALTH)}", flush=True)
        if len(collected) < 14:
            print(f"WARN: 候選池只有 {len(collected)} 則（低於 14），本版可能需要補位或保留上一版", flush=True)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if summary_path:
            try:
                with open(summary_path, "a", encoding="utf-8") as fh:
                    fh.write(f"- 候選池 {len(collected)} 則\n- {source_health_summary(SOURCE_HEALTH)}\n")
            except OSError:
                pass
        return collected

    # Taiwan first with a reserved quota: the old order put Taiwan sixth
    # and the 42-item cap filled up before Taiwan sources were visited,
    # capping Taiwan candidates at 4 and making 台灣7 impossible.
    group_order = [
        "china", "europe", "africa", "south_america",
        "oceania", "north_america",
    ]
    target_candidates = 42
    collected: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    # Do not re-publish stories from the last two editions.
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
        for edition in (archive[:2] if isinstance(archive, list) else []):
            for old_story in (edition.get("newsList") or []):
                old_url = str(old_story.get("url") or "").strip().lower()
                if old_url:
                    seen_titles.add("url:" + old_url)
    except (OSError, json.JSONDecodeError):
        pass
    per_source: dict[str, int] = {}

    def try_add(entry: dict[str, Any]) -> bool:
        title_key = str(entry.get("title") or "").strip().lower()
        url_key = "url:" + str(entry.get("url") or "").strip().lower()
        if not title_key or title_key in seen_titles or url_key in seen_titles:
            return False
        try:
            published = dt.datetime.fromisoformat(str(entry.get("publishedAt") or ""))
            if published.tzinfo is None:
                published = published.replace(tzinfo=TZ_TPE)
            if (dt.datetime.now(TZ_TPE) - published).total_seconds() > 48 * 3600:
                return False
        except ValueError:
            pass
        source_id = str(entry.get("sourceId") or "")
        # NASA is capped at one story per edition; cap it in the pool too.
        if source_id == "nasa" and per_source.get("nasa", 0) >= 1:
            return False
        if per_source.get(source_id, 0) >= 4:
            return False
        entry = dict(entry)
        entry["sourceIndex"] = len(collected)
        collected.append(entry)
        seen_titles.add(title_key)
        seen_titles.add(url_key)
        per_source[source_id] = per_source.get(source_id, 0) + 1
        return True

    # Phase 1: reserve Taiwan candidates (round-robin over the four
    # Taiwan sources, per-source cap 4) up to TAIWAN_CANDIDATE_RESERVE.
    for round_index in range(4):
        for source_id in SOURCE_FALLBACK_GROUPS["taiwan"]:
            entries = entries_for(source_id)
            ordered = entries[round_index:] + entries[:round_index]
            for entry in ordered:
                if try_add(entry):
                    break
            if sum(1 for e in collected if zone_of_story(e) == "taiwan") >= TAIWAN_CANDIDATE_RESERVE:
                break
        if sum(1 for e in collected if zone_of_story(e) == "taiwan") >= TAIWAN_CANDIDATE_RESERVE:
            break
    # Phase 2: round-robin the international groups into the rest of
    # the 42-item pool (at least 30 slots remain for international).
    for round_index in range(4):
        added_this_round: set[str] = set()
        for group in group_order:
            for source_id in SOURCE_FALLBACK_GROUPS.get(group, []):
                if source_id in added_this_round:
                    continue
                entries = entries_for(source_id)
                # Prefer the round-th item, then any unused item from this source.
                ordered = entries[round_index:] + entries[:round_index]
                for entry in ordered:
                    if try_add(entry):
                        added_this_round.add(source_id)
                        break
                if len(collected) >= target_candidates:
                    return finish()
    # Fill any remaining space from global sources not in a group above.
    for source in SOURCE_CATALOG:
        for entry in entries_for(source["id"]):
            try_add(entry)
            if len(collected) >= target_candidates:
                return finish()
    return finish()


def clean_zh_text(value: object) -> str:
    text = str(value or "").strip()
    # validate_news.py rejects Cyrillic/Hebrew/Arabic script in zh fields;
    # drop those characters here so one foreign name cannot kill the edition.
    text = re.sub(r"[\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff]+", "", text)
    # Strip Latin diacritics (Ōpōtiki -> Opotiki): macrons read as garbled
    # text to readers and break TTS pronunciation.
    text = "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )
    text = re.sub(r"([一二三四五六七八九])0(?=[週周年歲])", r"\1十", text)
    # Half-width punctuation inside Chinese text (e.g. "凍漲,政府") reads
    # as a typo; convert it when it touches a CJK character. Decimals and
    # English phrases keep their half-width marks.
    for half, full in {",": "，", ";": "；", ":": "：",
                       "?": "？", "!": "！"}.items():
        text = re.sub(rf"(?<=[\u4e00-\u9fff』」）。])\{half}(?=[\u4e00-\u9fff『「（\s]|$)",
                      full, text)
    text = re.sub(r"(?<=[\u4e00-\u9fff』」）])\.(?=[\u4e00-\u9fff『「（\s]|$)", "。", text)
    # Half-width parentheses around Chinese text -> full-width
    text = re.sub(r"\((?=[^)]*[\u4e00-\u9fff])", "（", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff。])\)", "）", text)
    text = text.replace("。），", "），").replace("。),", "），")
    text = re.sub(r"(?<=[\u4e00-\u9fff]),(?=（)", "，", text)
    text = re.sub(r"\s+", " ", text).strip()
    for source, target in {"奈洛بي": "奈洛比", "奈洛بى": "奈洛比"}.items():
        text = text.replace(source, target)
    return text


def _is_zh_text(value: object) -> bool:
    """True when text is predominantly Chinese (not English original)."""
    text = str(value or "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return cjk >= 4 and cjk >= latin


def _zh_summary_from(body: str, title: str) -> str:
    """Derive a Chinese summary from Chinese body text."""
    first = re.split(r"。", str(body or ""))[0].strip()
    if _is_zh_text(first):
        return first + "。" if len(first) <= 110 else first[:110].rstrip("，、；：") + "。"
    return (title + "。") if _is_zh_text(title) else "本則新聞重點請看內文。"


def source_license(source: dict[str, Any]) -> tuple[str, str]:
    """具標示效力的授權文字＋授權條款連結（不是原文連結）。

    source 是候選 dict（sourceId/sourceName/title/publishedAt/author）
    或 catalog dict（id/name）。台灣來源顯名＋第1版聲明；維基新聞
    CC BY 三要素（標示＋授權連結＋標明改寫）；美國來源事實標示。
    """
    sid = str(source.get("sourceId") or source.get("id") or "")
    meta = license_metadata(sid)
    name = str(source.get("sourceName") or source.get("name") or sid).strip()
    title = str(source.get("title") or "").strip()
    author = str(source.get("author") or "").strip()
    year = str(source.get("publishedAt") or "")[:4]
    title_part = f"〈{title}〉" if title else ""
    if sid in TAIWAN_SOURCE_IDS:
        text = (f"資料來源：{name}" + (f"（{year}）" if year.isdigit() else "")
                + f"{title_part}，依政府資料開放授權條款－第1版利用；"
                  "本頁為 TransBrief 摘要改寫")
        return text, meta["license_url"]
    if sid.startswith("wikinews"):
        return (f"來源：{name}{title_part}，{meta['license_name']}，經摘要改寫",
                meta["license_url"])
    if sid == "global_voices":
        who = f"{author}／" if author else ""
        return (f"來源：{who}Global Voices{title_part}，CC BY，經摘要改寫",
                meta["license_url"])
    if sid.startswith("un_"):
        return (f"來源：UN News{title_part}；本頁為 TransBrief 自撰摘要，"
                "原文見連結", meta["license_url"])
    if sid == "govuk":
        return (f"Source: GOV.UK{title_part}, Open Government Licence v3.0; "
                "summarised by TransBrief", meta["license_url"])
    if sid == "beehive":
        return (f"Source: Beehive, New Zealand Government{title_part}; "
                "summarised by TransBrief", meta["license_url"])
    if sid == "voa":
        return (f"Source: Voice of America{title_part} (VOA-produced material, "
                "public domain); summarised by TransBrief", meta["license_url"])
    # 美國聯邦來源：事實性標示，不暗示背書。
    return (f"Source: {name}{title_part}; summarised by TransBrief, "
            f"not endorsed by {name}", meta["license_url"])

BUILTIN_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
)


def classify_http_error(code: int) -> str:
    """429=quota (switch model), 404=dead model, 5xx/408=overload (back off)."""
    if code == 429:
        return "quota"
    if code == 404:
        return "dead"
    if code in (408, 500, 502, 503, 504):
        return "overload"
    return "other"


def parse_retry_after(detail: str) -> float | None:
    match = re.search(r"retry-after['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)", str(detail), re.I)
    if not match:
        match = re.search(r"retry in (\d+(?:\.\d+)?)s", str(detail), re.I)
    return float(match.group(1)) if match else None


def backoff_seconds(step: int, retry_after: float | None = None, jitter: float | None = None) -> float:
    """Exponential backoff 5->15->30->60s; Retry-After wins (capped 90s)."""
    if retry_after is not None and retry_after > 0:
        return min(retry_after, 90.0)
    base = (5.0, 15.0, 30.0, 60.0)[min(max(step, 0), 3)]
    return base + (random.uniform(0, 5) if jitter is None else jitter)



def discover_model_v1beta(api_key: str) -> str:
    """Query v1beta and return only a currently listed text-generation model."""
    global DISCOVERED_MODELS
    api_version = "v1beta"
    list_url = f"{GEMINI_BASE_URL}/{api_version}/models?pageSize=1000"
    request = urllib.request.Request(
        list_url,
        headers={"x-goog-api-key": api_key},
    )
    try:
        payload = _request_json(request)
    except RuntimeError as exc:
        # ListModels failing must not abandon the edition: fall back to
        # the built-in known model list (dead ones are excluded on 404).
        print(f"WARN: v1beta ListModels 失敗，改用內建模型清單：{exc}")
        DISCOVERED_MODELS = list(BUILTIN_GEMINI_MODELS)
        preferred = os.environ.get("GEMINI_MODEL", "").strip()
        return preferred if preferred in DISCOVERED_MODELS else DISCOVERED_MODELS[0]

    models = payload.get("models", [])
    supported: list[str] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue
        name = str(item.get("name", "")).removeprefix("models/").strip()
        lowered = name.lower()
        # 只保留文字模型；排除圖片、嵌入、影片、TTS 與 2.5 舊模型。
        if name and not any(
            tag in lowered for tag in ("embedding", "imagen", "veo", "tts", "audio", "image")
        ):
            supported.append(name)

    DISCOVERED_MODELS = supported[:]
    print(f"INFO: v1beta 可用 generateContent 模型數={len(supported)} -> {supported[:15]}")

    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    if preferred and preferred in supported:
        return preferred

    # 只從本次 API 實際回傳的清單挑選，不呼叫猜測或過時 ID。
    preferred_order = BUILTIN_GEMINI_MODELS
    ordered = [name for name in preferred_order if name in supported]
    # Backup: other flash models except known 404/429 omni and 2.5 series.
    ordered.extend(name for name in supported if name not in ordered and "flash" in name.lower() and "omni" not in name.lower() and "2.5" not in name)
    if not ordered:
        raise RuntimeError("v1beta 沒有可用的 Gemini 文字生成模型")
    DISCOVERED_MODELS[:] = ordered
    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    if preferred and preferred in ordered:
        return preferred
    if preferred and preferred not in ordered:
        print(f"WARN: GEMINI_MODEL={preferred} 不在本次 API 清單，忽略並改用 {ordered[0]}")
    return ordered[0]


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.IGNORECASE | re.MULTILINE)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise json.JSONDecodeError("No JSON object found", cleaned, 0)
    return json.loads(cleaned[start : end + 1])


_TAIWAN_SOURCE_IDS = {"tw_ey", "moea", "nstc", "moa"}
_CHINA_EVIDENCE = r"中國|china|香港|hong kong|澳門|macau|北京|上海|廣州|深圳|習近平|大陸"
_OCEANIA_EVIDENCE = r"澳洲|澳大利亞|紐西蘭|新西蘭|太平洋|斐濟|薩摩亞|東加|巴布亞|australia|new zealand|pacific|fiji|samoa|tonga|papua"
# Edition is selected by TOPIC, not by region. Regions/continents are
# only where stories are fetched from; they are labelled for readers but
# no longer quota'd. The first four topics mirror the Taiwan-impact
# angles so the closing analysis follows from the stories themselves.
TOPIC_LABELS = {
    "security": ("安全與外交", "Security & diplomacy"),
    "energy": ("能源與物價", "Energy & prices"),
    "finance": ("金融與貿易", "Finance & trade"),
    "tech": ("科技與供應鏈", "Tech & supply chains"),
    "climate": ("氣候與災害", "Climate & disasters"),
    "health": ("健康與社會", "Health & society"),
    "culture": ("文化與生活", "Culture & life"),
}
_REQUIRED_SLOTS = tuple(TOPIC_LABELS)
_TOPIC_ALIASES = {
    "diplomacy": "security", "defense": "security", "defence": "security",
    "military": "security", "politics": "security", "world": "security",
    "economy": "finance", "business": "finance", "trade": "finance",
    "markets": "finance", "labor": "finance", "labour": "finance",
    "science": "tech", "space": "tech", "technology": "tech",
    "environment": "climate", "weather": "climate", "disaster": "climate",
    "society": "health", "education": "health",
    "arts": "culture", "sport": "culture", "sports": "culture",
    "taiwan": "security", "china": "security", "europe": "security",
    "africa": "security", "oceania": "culture", "south_america": "finance",
    "global": "security",
}
_TOPIC_KEYWORDS = {
    "security": r"外交|軍事|國防|戰爭|衝突|攻擊|襲擊|爆炸|入侵|停火|和談|軍隊|武器|制裁|北約|nato|軍演|飛彈|missile|war|military|defen[cs]e|sanction|diplomat|summit|峰會|難民|refugee|attack|explosion|invasion|ceasefire|troops|weapon|bombing",
    "energy": r"能源|油價|天然氣|電力|電價|石油|再生能源|核能|energy|oil|gas price|electricity|renewable|nuclear|fuel",
    "finance": r"金融|股市|匯率|貿易|關稅|通膨|物價|就業|失業|罷工|航空|貨運|market|stock|trade|tariff|inflation|jobs|strike|airline|cargo|econom",
    "tech": r"半導體|晶片|供應鏈|人工智慧|\bAI\b|科技|太空|衛星|semiconductor|chip|supply chain|artificial intelligence|satellite|space|nasa|technology",
    "climate": r"氣候|颱風|地震|洪水|乾旱|野火|暴雨|climate|typhoon|earthquake|flood|drought|wildfire|storm|hurricane",
    "health": r"健康|醫療|疫情|病毒|疫苗|醫院|health|medical|virus|vaccine|hospital|disease|outbreak",
    "culture": r"文化|藝術|電影|音樂|體育|奧運|教育|culture|film|music|sport|olympic|education|festival",
}


def _story_slot(src: dict[str, Any], item: dict[str, Any]) -> str:
    """Map a story to one of the seven topic slots.

    Keyword evidence in the story itself wins over the model's category
    label, which wins over the source's default category.
    """
    text = " ".join(str(item.get(k) or "") for k in ("title", "summary", "enTitle", "enSummary")) \
        + " " + str(src.get("title") or "") + " " + str(src.get("description") or "")
    best, best_hits = "", 0
    for topic, pattern in _TOPIC_KEYWORDS.items():
        hits = len(re.findall(pattern, text, re.I))
        if hits > best_hits:
            best, best_hits = topic, hits
    if best:
        return best
    cat = str(item.get("category") or src.get("category") or "").strip().lower()
    if cat in TOPIC_LABELS:
        return cat
    return _TOPIC_ALIASES.get(cat, "culture")

def call_model(articles: list[dict[str, Any]], today: str) -> dict[str, Any]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GEMINI_API_KEY；金鑰只能放在 GitHub Secrets，本次更新停止")

    api_version = "v1beta"
    model = discover_model_v1beta(api_key)
    endpoint = f"{GEMINI_BASE_URL}/{api_version}/models/{model}:generateContent"
    print(f"INFO: 呼叫 Gemini API -> {endpoint}")

    prompt = {
        "date": today,
        "articles": articles[:42],
        "instructions": (
            "只可使用提供的 sourceIndex 與其事實，不得自行產生網址、時間、來源或數字。"
            "選出十四則不同的新聞：台灣區7則（台灣來源）＋國際區7則（其他來源）。分類只能七類，不硬湊每類一則，分類必須符合標題：security安全與外交、energy能源與物價、finance金融與貿易、tech科技與供應鏈、climate氣候與災害、health健康與社會、culture文化與生活。category必須填這七個主題代碼之一。"
            "NASA最多一則，歸入tech主題。"
            "每個sourceIndex只能使用一次。熱門關鍵字優先（2026-12-24 21:00更新）：台股反彈、台積電、元旦新制、最低工資、軍公教加薪、普發一萬、成長津貼、產假、寒流、低溫特報、晶片出口管制、強迫勞動清單、移工、全社會防衛韌性、無償配給、桃園機場、連假交通、工安、火警、減稅、防詐、輝達、半導體、川普、台海、油價、電價、關稅、匯率。含熱門關鍵字者優先選。選稿先看重要性：影響範圍大、牽動政策/市場/安全/民生的新聞優先；例行公告類小新聞（商品抽查、局部停電、表揚頒獎、活動宣傳、會議花絮）除非沒有其他候選，否則不要選。同主題候選重要性接近時，再優先選與台灣有關聯者（貿易、半導體與供應鏈、區域安全、能源進口、航運與旅遊）；台灣政府來源不自動加分，內容重要才選。地區只是新聞來源地，盡量讓來源地分散，但不要為了湊地區而選無關新聞。同一來源一版最多一則。"
            "continent依新聞實際發生地正確標示即可，沒有配額；不要把沒有明確地理關聯的新聞硬標成某一洲，優先遵循每篇文章提供的 continentHint。"
            "用自己的文字撰寫繁體中文與英文標題、摘要與內文，不要逐字複製或逐句翻譯title或description。中文標題與hook盡量全中文，不得出現英文縮寫：機構、疾病、技術等縮寫一律展開為中文名稱，例如NOAA寫美國國家海洋暨大氣總署、NASA寫美國太空總署、MERS寫中東呼吸症候群、AI在自然時寫人工智慧；英文標題enTitle不受此限。摘要一句話不超過60字；zhContent寫兩段共180到300字（發生什麼事、為什麼重要）；enContent寫90到140個英文單字。hook要具體點出本版最重要的兩三件事，不要寫空泛口號。"
            "保留sourceIndex與sourceId；每則給importance重要度1到5、zone(taiwan/international)、impact{kind,zh,en,relevant}：台灣區kind=local寫在地影響（影響誰、何時、做什麼）；國際區kind=direct/indirect寫台灣影響與傳導路徑，無關kind=none、relevant=false。台灣區依台灣相關與重要排序，國際區依分類切合與台灣影響大小排序。舊版taiwanImpact仍須提供且只能根據本版十四則推論：security/energy/finance/tech四段分別對應同主題新聞。每段開頭必須標關聯強度，三選一：【直接影響】（事件直接作用於台灣，如台灣政策、物價、產業）、【間接影響】（透過進口成本、供應鏈、航運、匯率等路徑傳導，必須寫明傳導路徑）、【無直接關聯】（與台灣無具體傳導路徑時就這樣標，一句話說明即可，不要硬湊分析、不要寫空泛套話）。taiwanImpactEn同樣以[Direct impact]/[Indirect impact]/[No direct link]開頭。每段開頭寫法要自然多變，不要每段都用「因為本版」開頭；必須先引用該主題新聞的標題關鍵詞（讓讀者知道在分析哪一則），再寫出關聯原因，用一句話講清楚因果：因為發生了什麼，透過什麼路徑，所以對台灣的什麼（物價、產業、供應鏈、安全、匯率、旅遊）造成什麼影響；標【無直接關聯】時也要寫原因，說明為什麼沒有傳導路徑。只寫結論不寫原因不合格。必須寫具體數字、價格、產業或路徑，禁止空話如牽動局勢、有關動向；無具體影響就標無直接關聯。"
            "回傳純JSON（不要加說明文字）：盡量回傳 14 個 stories（台灣7+國際7）；不足也要回傳已找到的，不要捏造，不要捏造資料。不可重複 sourceIndex：hook, stories[{sourceIndex,sourceId,zone,importance,impact,continent,country,category,title,summary,enTitle,enSummary,zhContent,enContent}], "
            "taiwanImpact{security,energy,finance,tech,conclusion}，taiwanImpactEn{security,energy,finance,tech,conclusion}。"
            "continent只能使用Asia、Europe、Africa、North America、South America、Oceania。"
        )
    }
    def build_body(missing_slots: list[str], used_indices: set[int]) -> bytes:
        dynamic = dict(prompt)
        dynamic["instructions"] = (
            prompt["instructions"]
            + f" 本次尚缺的位置：{', '.join(missing_slots) if missing_slots else '無'}。"
            + "請優先只回傳能補上尚缺位置的新聞；"
            + f"不可使用已選用的 sourceIndex：{sorted(used_indices)}。"
        )
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
            "temperature": 0.2,
        }
        if schema_enabled:
            # Structured output lowers malformed-JSON failures; a model
            # that rejects the schema (HTTP 400) turns this off below.
            generation_config["responseSchema"] = {
                "type": "OBJECT",
                "properties": {
                    "hook": {"type": "STRING"},
                    "stories": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
                        "sourceIndex": {"type": "INTEGER"},
                        "sourceId": {"type": "STRING"},
                        "continent": {"type": "STRING"},
                        "country": {"type": "STRING"},
                        "category": {"type": "STRING"},
                        "title": {"type": "STRING"},
                        "summary": {"type": "STRING"},
                        "enTitle": {"type": "STRING"},
                        "enSummary": {"type": "STRING"},
                        "zhContent": {"type": "STRING"},
                        "enContent": {"type": "STRING"}, "zone": {"type": "STRING"}, "importance": {"type": "INTEGER"},
                    }}},
                    "taiwanImpact": {"type": "OBJECT"},
                    "taiwanImpactEn": {"type": "OBJECT"},
                },
            }
        return json.dumps(
            {
                "contents": [{"parts": [{"text": json.dumps(dynamic, ensure_ascii=False)}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    # 只在本次 ListModels 實際回傳的文字模型中輪替；每個時段最多嘗試 25 次。
    candidates = list(dict.fromkeys([model] + DISCOVERED_MODELS))
    if not candidates:
        raise RuntimeError("沒有可供 generateContent 使用的已驗證模型")

    last_detail = ""
    source_map_for_model = {int(a["sourceIndex"]): a for a in articles if "sourceIndex" in a}
    collected_stories: list[dict[str, Any]] = []
    collected_indices: set[int] = set()
    collected_sources: dict[str, int] = {}
    collected_categories: dict[str, int] = {}
    filled_slots: set[str] = set()
    payload: dict[str, Any] = {}
    # 每個時段最多嘗試 12 次；每次的有效部分都保留，直到累積滿 7 則。
    max_attempts = 12
    exhausted_models: set[str] = set()
    dead_models: set[str] = set()
    overload_retried: set[str] = set()
    schema_enabled = True
    backoff_step = 0
    attempt_log: list[str] = []
    deadline = time.monotonic() + GEMINI_TIME_BUDGET_SECONDS
    model_pointer = 0
    for attempt in range(max_attempts):
        available = [name for name in candidates if name not in exhausted_models and name not in dead_models]
        if not available:
            print("WARN: 所有 Gemini 模型額度皆已耗盡或不存在，本時段改用歷史補位", flush=True)
            break
        if time.monotonic() > deadline:
            print(f"WARN: Gemini 階段超過總預算 {GEMINI_TIME_BUDGET_SECONDS} 秒，停止重試，改用補位/保留上一版", flush=True)
            break
        current_model = available[model_pointer % len(available)]
        model_pointer += 1
        current_endpoint = f"{GEMINI_BASE_URL}/{api_version}/models/{current_model}:generateContent"
        missing_slots = [slot for slot in _REQUIRED_SLOTS if slot not in filled_slots]
        current_request = urllib.request.Request(
            current_endpoint,
            data=build_body(missing_slots, collected_indices),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": api_key,
            },
        )
        print(f"INFO: Gemini 第 {attempt + 1}/{max_attempts} 次，嘗試模型 {current_model}")
        try:
            with urllib.request.urlopen(current_request, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
            try:
                response_text = payload["candidates"][0]["content"]["parts"][0]["text"]
                parsed = extract_json_object(response_text)
                returned_stories = parsed.get("stories")
                if not isinstance(returned_stories, list):
                    raise ValueError("stories 不是清單")
                added_this_round = 0
                for item in returned_stories:
                    if not isinstance(item, dict):
                        continue
                    try:
                        source_index = int(item.get("sourceIndex"))
                    except (TypeError, ValueError):
                        continue
                    src = source_map_for_model.get(source_index)
                    if not src or source_index in collected_indices:
                        continue
                    sid = str(item.get("sourceId") or src.get("sourceId") or "").strip()
                    cat = str(item.get("category") or src.get("category") or "").strip().lower()
                    if not sid or collected_sources.get(sid, 0) >= 2 or collected_categories.get(cat, 0) >= 2:
                        continue
                    if sid == "nasa" and collected_sources.get("nasa", 0) >= 1:
                        continue
                    slot = _story_slot(src, item)
                    if not slot or slot in filled_slots:
                        continue
                    filled_slots.add(slot)
                    collected_stories.append(item)
                    collected_indices.add(source_index)
                    collected_sources[sid] = collected_sources.get(sid, 0) + 1
                    collected_categories[cat] = collected_categories.get(cat, 0) + 1
                    added_this_round += 1
                    if len(collected_stories) >= 7:
                        parsed["stories"] = collected_stories[:7]
                        return parsed
                if added_this_round:
                    still_missing = [slot for slot in _REQUIRED_SLOTS if slot not in filled_slots]
                    last_detail = f"本次新增 {added_this_round} 則，累積 {len(collected_stories)}/7，尚缺 {still_missing}"
                    print(f"INFO: 模型 {current_model} 有效新聞累積 {len(collected_stories)}/7，尚缺位置 {still_missing}，繼續補抓", flush=True)
                else:
                    last_detail = f"本次沒有新增有效新聞，累積 {len(collected_stories)}/7"
                    print(f"WARN: 模型 {current_model} 本次沒有新增有效新聞，繼續下一次")
                continue
            except Exception as exc:
                last_detail = repr(exc)
                print(f"WARN: 模型 {current_model} 回應無法使用（第 {attempt + 1}/{max_attempts} 次）：{exc}，保留其他有效結果並換下一個模型")
                continue
        except urllib.error.HTTPError as exc:
            try:
                detail = _read_http_error_detail(exc)
            except Exception:
                detail = repr(exc)
            last_detail = detail
            kind = classify_http_error(exc.code)
            attempt_log.append(f"{current_model}:HTTP{exc.code}/{kind}")
            if exc.code == 400 and schema_enabled:
                schema_enabled = False
                model_pointer -= 1
                print(f"WARN: 模型 {current_model} 不支援結構化輸出（HTTP 400），關閉 responseSchema 重試", flush=True)
                continue
            if kind == "quota":
                # Quota is per model; one exhausted model must not
                # abandon the edition while others may still work.
                exhausted_models.add(current_model)
                print(
                    f"WARN: 模型 {current_model} 額度耗盡（HTTP 429），"
                    f"改用其他模型繼續補抓尚缺位置；已耗盡 {sorted(exhausted_models)}",
                    flush=True,
                )
                continue
            if kind == "dead":
                dead_models.add(current_model)
                print(f"WARN: 模型 {current_model} 不存在（HTTP 404），本時段永久排除", flush=True)
                continue
            if kind == "overload":
                wait = backoff_seconds(backoff_step, parse_retry_after(detail))
                backoff_step += 1
                retry_same = current_model not in overload_retried
                if retry_same:
                    overload_retried.add(current_model)
                    model_pointer -= 1
                print(f"WARN: 模型 {current_model} 塞車（HTTP {exc.code}），退避 {wait:.0f} 秒後{'重試同模型' if retry_same else '換模型'}", flush=True)
                time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
                continue
            print(f"WARN: 模型 {current_model} 失敗（第 {attempt + 1}/{max_attempts} 次）：HTTP {exc.code}，換下一個模型")
            continue
        except (urllib.error.URLError, TimeoutError) as exc:
            last_detail = str(exc)
            print(f"WARN: 模型 {current_model} 網路錯誤（第 {attempt + 1}/{max_attempts} 次），退避後換下一個模型：{exc}")
            attempt_log.append(f"{current_model}:network")
            time.sleep(min(backoff_seconds(backoff_step), max(0.0, deadline - time.monotonic())))
            backoff_step += 1
            continue
        except json.JSONDecodeError as exc:
            last_detail = str(exc)
            print(f"WARN: 模型 {current_model} 回傳 JSON 錯誤（第 {attempt + 1}/{max_attempts} 次），換下一個模型")
            continue
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            last_detail = repr(exc)
            print(f"WARN: 模型 {current_model} 發生未預期錯誤（第 {attempt + 1}/{max_attempts} 次），換下一個模型：{exc}")
            try:
                time.sleep(min(backoff_seconds(backoff_step), max(0.0, deadline - time.monotonic())))
                backoff_step += 1
            except Exception:
                pass
            continue
    if len(collected_stories) < 7:
        # 嘗試次數用完或額度耗盡仍不足 7 則時，不要寫入不完整版本。
        # 將已累積結果交回 main()；main() 會保留上一版，等待下一時段重試。
        print(f"INFO: Gemini 嘗試摘要：{' '.join(attempt_log) or '無失敗紀錄'}；耗盡={sorted(exhausted_models)} 不存在={sorted(dead_models)}", flush=True)
        print(
            f"WARN: Gemini 已嘗試 {max_attempts} 次，仍只累積 "
            f"{len(collected_stories)}/7 則；本時段不發布，保留上一版。最後狀態：{last_detail}"
        )
        return {
            "stories": collected_stories,
            "hook": "",
            "taiwanImpact": {},
            "taiwanImpactEn": {},
        }

    try:
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        return extract_json_object(text)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"AI 解析輸出失敗：{exc} | raw={str(payload)[:1200]}") from exc


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise



_VALID_CONTINENTS = {"Asia", "Europe", "Africa", "North America", "South America", "Oceania"}


def _resolve_continent(src: dict[str, str], item: dict[str, Any], zh_title: str, zh_summary: str) -> str:
    """Pick the story continent from content evidence, not only the source home.

    A U.S. State Department release about Iran is an Asia story; labelling it
    North America used to make the whole edition fail geographic validation.
    """
    text = f"{zh_title} {zh_summary} {item.get('country', '')}".lower()
    if re.search(r"伊朗|iran", text):
        return "Asia"
    if re.search(r"古巴|cuba", text):
        return "North America"
    if str(src.get("sourceId")) in {"tw_ey", "moea", "nstc", "moa", "wikinews_zh"}:
        return "Asia"
    ai_continent = str(item.get("continent") or "").strip()
    if ai_continent in _VALID_CONTINENTS:
        return ai_continent
    source_continent = str(src.get("continentHint") or src.get("continent") or "").strip()
    return source_continent if source_continent in _VALID_CONTINENTS else "Asia"


def _fill_impact(value: object, fallback_text: str) -> dict[str, str]:
    """Ensure the five taiwanImpact fields exist so validation cannot fail
    only because the model omitted one field."""
    impact = value if isinstance(value, dict) else {}
    return {
        key: str(impact.get(key) or "").strip() or fallback_text
        for key in ("security", "energy", "finance", "tech", "conclusion")
    }


def validate_editorial_set(stories: list[dict[str, Any]]) -> None:
    """Topic-based edition checks.

    Regions are only where stories are fetched from, so there is no
    continent/Taiwan/China/Oceania quota any more. What must hold:
    seven stories, at least five distinct topics, no topic or source
    dominating, and stories from at least three continents so the
    edition stays global. Geography labels must still be truthful.
    """
    if len(stories) != 14:
        raise RuntimeError(f"本版必須是 14 則新聞（台灣7+國際7），目前 {len(stories)} 則")
    tw_n = sum(1 for s in stories if zone_of_story(s) == "taiwan")
    if tw_n != 7:
        raise RuntimeError(f"分區必須台灣7+國際7，目前台灣 {tw_n} 則、國際 {14 - tw_n} 則")
    for item in stories:
        sid0 = str(item.get("sourceId", "")).strip()
        host0 = (urllib.parse.urlparse(str(item.get("url") or "")).hostname or "").lower()
        if sid0 in RED_LICENSE_SOURCE_IDS or any(
            host0 == h or host0.endswith("." + h) for h in RED_LICENSE_HOSTS
        ):
            raise RuntimeError(f"授權門檻：紅燈來源不得發布（{sid0 or host0}）")
    source_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    continents: set[str] = set()
    for item in stories:
        sid = str(item.get("sourceId", "")).strip()
        cat = str(item.get("category", {}).get("zh", item.get("category", ""))).strip()
        source_counts[sid] = source_counts.get(sid, 0) + 1
        category_counts[cat] = category_counts.get(cat, 0) + 1
        continent = str(item.get("continent", "")).strip()
        if continent:
            continents.add(continent)
        text = " ".join([
            str(item.get("country", "")),
            str(item.get("title", {}).get("zh", "")),
            str(item.get("title", {}).get("en", "")),
            str(item.get("summary", {}).get("zh", "")),
            str(item.get("content", {}).get("zh", "")),
        ]).lower()
        if re.search(r"伊朗|iran", text) and continent != "Asia":
            raise RuntimeError("地理驗證失敗：伊朗新聞必須歸入 Asia，不可標成 Europe")
        if re.search(r"古巴|cuba", text) and continent != "North America":
            raise RuntimeError("地理驗證失敗：古巴新聞必須歸入 North America")
    if len(category_counts) < 5:
        raise RuntimeError(f"主題太集中：14 則至少要涵蓋 5 個主題（{category_counts}）")
    if any(count > 3 for count in source_counts.values()):
        raise RuntimeError(f"來源集中度過高：單一來源最多 3 則（{source_counts}）")
    if any(count > 4 for count in category_counts.values()):
        raise RuntimeError(f"主題集中度過高：單一主題最多 4 則（{category_counts}）")
    if len(continents) < 3:
        raise RuntimeError(f"來源地太集中：至少要來自 3 個洲（{sorted(continents)}）")

def _category_zh(item: dict[str, Any]) -> str:
    category = item.get("category", {})
    return str(category.get("zh", category) if isinstance(category, dict) else category).strip()


def select_fallback_candidates(
    existing_stories: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    needed: int,
) -> list[dict[str, Any]]:
    """Greedy topic-first fallback selection with validation pre-check.

    Candidates are pre-filtered dicts carrying ``_filler`` (the story to
    publish), ``_date_rank`` (0 = newest) and ``_order``.  Missing topics
    outrank missing continents, which outrank recency.  Several greedy
    orderings are simulated; the first whose completed set passes
    ``validate_editorial_set`` wins.  If none can pass, return [] so the
    caller keeps the previous edition instead of publishing a set that
    validation would reject anyway.
    """
    if needed <= 0 or needed > MAX_FALLBACK_STORIES:
        return []
    # Zone quotas: fillers may only fill their own zone's shortfall
    # (台灣缺補台灣、國際缺補國際). An imbalanced full set cannot be fixed.
    zone_needed = {
        zone: max(0, 7 - sum(1 for s in existing_stories if zone_of_story(s) == zone))
        for zone in ("taiwan", "international")
    }
    if sum(zone_needed.values()) != needed:
        return []
    all_topics = {label[0] for label in TOPIC_LABELS.values()}

    def greedy(topic_weight: int, continent_weight: int) -> list[dict[str, Any]]:
        picked: list[dict[str, Any]] = []
        used_keys = {
            (str(i.get("sourceId", "")), str(i.get("url", "")))
            for i in existing_stories
        }
        pool = list(candidates)
        while len(picked) < needed and pool:
            current = existing_stories + [c["_filler"] for c in picked]
            topics = {_category_zh(i) for i in current}
            continents = {str(i.get("continent", "")).strip() for i in current}
            source_counts: dict[str, int] = {}
            category_counts: dict[str, int] = {}
            for i in current:
                source_counts[str(i.get("sourceId", ""))] = source_counts.get(str(i.get("sourceId", "")), 0) + 1
                category_counts[_category_zh(i)] = category_counts.get(_category_zh(i), 0) + 1

            def score(c: dict[str, Any]) -> tuple:
                filler = c["_filler"]
                cat = _category_zh(filler)
                cont = str(filler.get("continent", "")).strip()
                return (
                    topic_weight if cat in (all_topics - topics) else 0,
                    continent_weight if cont and cont not in continents else 0,
                    -category_counts.get(cat, 0),
                    -int(c.get("_date_rank", 0)),
                    -int(c.get("_order", 0)),
                )

            picked_zone_counts = {
                zone: sum(1 for p in picked if zone_of_story(p["_filler"]) == zone)
                for zone in ("taiwan", "international")
            }
            best = None
            for c in pool:
                filler = c["_filler"]
                if picked_zone_counts[zone_of_story(filler)] >= zone_needed[zone_of_story(filler)]:
                    continue
                key = (str(filler.get("sourceId", "")), str(filler.get("url", "")))
                if key in used_keys:
                    continue
                if source_counts.get(key[0], 0) >= 3:
                    continue
                if category_counts.get(_category_zh(filler), 0) >= 4:
                    continue
                if best is None or score(c) > score(best):
                    best = c
            if best is None:
                break
            picked.append(best)
            pool.remove(best)
            used_keys.add((str(best["_filler"].get("sourceId", "")), str(best["_filler"].get("url", ""))))
        return [c["_filler"] for c in picked]

    for topic_weight, continent_weight in ((100, 10), (100, 0), (10, 100), (0, 0)):
        fillers = greedy(topic_weight, continent_weight)
        if len(fillers) < needed:
            continue
        try:
            validate_editorial_set(existing_stories + fillers)
        except RuntimeError:
            continue
        return fillers
    return []


def load_recent_fallback_stories(
    today: str,
    existing_stories: list[dict[str, Any]],
    needed: int,
    prioritize_missing_continents: bool = True,
) -> list[dict[str, Any]]:
    """Use recent verified archive stories only as transparent last-resort fillers.

    Topic-first: fillers first cover topics missing from the new stories,
    then missing continents, then recency (48 hours, newest first).  At
    most MAX_FALLBACK_STORIES fillers; more than that keeps the previous
    edition.  A pre-check simulates the completed set against
    ``validate_editorial_set`` before anything is published.
    """
    if needed <= 0 or needed > MAX_FALLBACK_STORIES or not ARCHIVE_JSON_PATH.exists():
        if needed > MAX_FALLBACK_STORIES:
            print(f"WARN: 需要補位 {needed} 則，超過上限 {MAX_FALLBACK_STORIES} 則，保留上一版")
        return []
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(archive, list):
        return []
    fallback_hosts = {
        "en.wikinews.org", "zh.wikinews.org", "news.un.org", "nstc.gov.tw",
        "ey.gov.tw", "moea.gov.tw", "moa.gov.tw", "mol.gov.tw",
        "mohw.gov.tw", "moe.gov.tw", "edu.tw", "nasa.gov", "noaa.gov",
        "state.gov", "dol.gov", "beehive.govt.nz", "gov.uk",
        "voanews.com", "globalvoices.org",
    }
    used_keys = {
        (str(item.get("sourceId", "")), str(item.get("url", "")))
        for item in existing_stories
    }
    fallback_use_counts: dict[tuple[str, str], int] = {}
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        for archived in (edition.get("newsList") or edition.get("stories") or []):
            if not isinstance(archived, dict):
                continue
            archived_source = archived.get("source") if isinstance(archived.get("source"), dict) else {}
            archived_key = (
                str(archived.get("sourceId") or archived_source.get("id") or "").strip(),
                str(archived.get("url") or archived_source.get("url") or "").strip(),
            )
            if archived_key[0] and archived_key[1] and archived.get("isFallback"):
                fallback_use_counts[archived_key] = fallback_use_counts.get(archived_key, 0) + 1
    try:
        current_date = dt.date.fromisoformat(today)
    except ValueError:
        return []
    archive_dates: set[str] = set()
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        edition_date = str(edition.get("editionDate", "")).strip()
        try:
            if current_date - dt.timedelta(days=2) <= dt.date.fromisoformat(edition_date) <= current_date:
                archive_dates.add(edition_date)
        except ValueError:
            continue
    ordered_dates = sorted(
        archive_dates,
        key=lambda value: current_date - dt.date.fromisoformat(value),
    )
    date_rank = {value: index for index, value in enumerate(ordered_dates)}

    candidates: list[dict[str, Any]] = []
    order = 0
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        allowed_date = str(edition.get("editionDate", ""))
        if allowed_date not in date_rank:
            continue
        archived_stories = edition.get("newsList") or edition.get("stories") or []
        if not isinstance(archived_stories, list):
            continue
        for archived in archived_stories:
            order += 1
            if not isinstance(archived, dict):
                continue
            source = archived.get("source") if isinstance(archived.get("source"), dict) else {}
            source_url = _normalize_article_url(str(archived.get("url") or source.get("url") or "").strip())
            if not source_url:
                continue
            parsed_host = (urllib.parse.urlparse(source_url).hostname or "").lower()
            if not any(parsed_host == host or parsed_host.endswith("." + host) for host in fallback_hosts):
                continue
            source_id = str(archived.get("sourceId") or source.get("id") or "").strip()
            key = (source_id, source_url)
            if not source_id or key in used_keys:
                continue
            if fallback_use_counts.get(key, 0) >= 3:
                continue
            filler = copy.deepcopy(archived)
            filler_text = json.dumps(filler, ensure_ascii=False).lower()
            if re.search(r"伊朗|iran", filler_text):
                filler["continent"] = "Asia"
            elif re.search(r"古巴|cuba", filler_text):
                filler["continent"] = "North America"
            elif str(filler.get("continent") or "") not in _VALID_CONTINENTS:
                continue
            # 48-hour rule on the story's own publish time, not just
            # the archive edition date.
            published_raw = str(archived.get("publishedAt") or source.get("publishedAt") or "").strip()
            try:
                published_at = dt.datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=TZ_TPE)
                if (dt.datetime.now(TZ_TPE) - published_at).total_seconds() > 48 * 3600:
                    continue
            except ValueError:
                pass
            filler["zone"] = zone_of_story({**archived, "sourceId": source_id})
            filler.setdefault("importance", 3)
            if not isinstance(filler.get("impact"), dict):
                filler["impact"] = {
                    "kind": "local" if filler["zone"] == "taiwan" else "none",
                    "zh": "", "en": "", "relevant": filler["zone"] == "taiwan",
                }
            filler["isFallback"] = True
            filler["fallbackFromEditionDate"] = allowed_date
            filler["fallbackReason"] = "本時段新來源不足，依缺主題優先、日期由近到遠使用歷史新聞補位"
            filler["sourceId"] = source_id
            filler["url"] = source_url
            filler_source = filler.get("source") if isinstance(filler.get("source"), dict) else {}
            filler_source["url"] = source_url
            filler_source["status"] = "verified"
            filler["source"] = filler_source
            editorial = filler.get("editorial") if isinstance(filler.get("editorial"), dict) else {}
            editorial["verified"] = True
            editorial["note"] = "編輯備註：本則為歷史新聞補位，依缺主題優先選取，非本時段新抓取新聞。"
            filler["editorial"] = editorial
            candidates.append({"_filler": filler, "_date_rank": date_rank[allowed_date], "_order": order})

    fillers = select_fallback_candidates(existing_stories, candidates, needed)
    if not fillers:
        print("WARN: 補位預檢無法通過編輯驗證（主題/來源/洲別），保留上一版")
        return []
    for index, filler in enumerate(fillers):
        filler["id"] = f"{today}-fallback-{len(existing_stories)+index+1}-{filler.get('sourceId','')}"
    topics = sorted({_category_zh(i) for i in existing_stories + fillers})
    print(f"INFO: 補位 {len(fillers)} 則（主題優先），補完主題 {topics}")
    return fillers

def load_latest_archive_context() -> dict[str, Any]:
    """Load the newest archive edition's generated context for fallback-only runs."""
    if not ARCHIVE_JSON_PATH.exists():
        return {}
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(archive, list):
        return {}
    for edition in archive:
        if isinstance(edition, dict) and isinstance(edition.get("taiwanImpact"), dict):
            return edition
    return {}


def main() -> int:
    now = dt.datetime.now(TZ_TPE)
    today_str = now.strftime("%Y-%m-%d")
    articles = collect_diverse_articles()
    if len(articles) < 14:
        print(
            f"INFO: 可用白名單來源只有 {len(articles)}/14 則；"
            "由昨天開始依日期往更早歷史新聞補位。"
        )
        generated = {}
        stories = []
    else:
        try:
            generated = call_model(articles, today_str)
        except Exception as exc:
            print(f"WARN: Gemini 本時段未能完成 14 則新聞：{exc}")
            generated = {}
            stories = []
        else:
            stories = generated.get("stories", [])
            if not isinstance(stories, list):
                print("WARN: AI 回傳 stories 格式錯誤，改用歷史新聞補位")
                stories = []
    if len(stories) < 14:
        print(
            f"INFO: AI 本次回傳／累積 {len(stories)}/14 則，"
            "不足 7 則，由昨天開始依日期往更早且尚未補位過的歷史新聞補位。"
        )

    source_map = {a["sourceIndex"]: a for a in articles}
    enriched_stories: list[dict[str, Any]] = []
    used_indices: set[int] = set()
    used_sources: set[str] = set()
    used_categories: set[str] = set()
    used_titles: set[str] = set()
    source_use_counts: dict[str, int] = {}
    category_use_counts: dict[str, int] = {}
    zone_use_counts: dict[str, int] = {"taiwan": 0, "international": 0}

    for pass_mode in ("strict", "relax_category", "allow_same_source"):
        for item in stories:
            if not isinstance(item, dict):
                continue
            idx = item.get("sourceIndex")
            src = source_map.get(idx)
            if not src or not isinstance(idx, int) or idx in used_indices:
                continue
            sid = str(item.get("sourceId") or src["sourceId"]).strip()
            cat = _story_slot(src, item)
            # 選稿階段就硬性限制：單一來源最多 2 則、單一類別最多 2 則。
            if source_use_counts.get(sid, 0) >= 3:
                continue
            if category_use_counts.get(cat, 0) >= 4:
                continue
            story_zone = "taiwan" if src.get("region") == "TW" else "international"
            if zone_use_counts[story_zone] >= 7:
                continue

            story_id = f"{today_str}-{len(enriched_stories) + 1}"
            zh_title = clean_zh_text(item.get("title") or src["title"])
            en_title = str(item.get("enTitle") or src["title"]).strip()
            dedupe_key = f"{sid}:{zh_title}"
            if dedupe_key in used_titles:
                continue
            used_titles.add(dedupe_key)

            # Never let the English source description fill a zh field:
            # the model sometimes returns summary in English (or omits
            # it), which previously published English text as the
            # Chinese summary on the home/today/impact pages.
            zh_body = clean_zh_text(item.get("zhContent") or "")
            zh_summary = clean_zh_text(item.get("summary") or "")
            if not _is_zh_text(zh_summary):
                zh_summary = _zh_summary_from(zh_body, zh_title)
            if not _is_zh_text(zh_body):
                zh_body = zh_summary
            en_summary = str(item.get("enSummary") or "").strip()
            # 黃燈來源強制自撰摘要：不得保留來源摘要原文，
            # 模型沒給或照抄 description 時只用英文標題組句。
            _desc_norm = re.sub(r"\s+", " ", str(src.get("description") or "")).strip().lower()
            _sum_norm = re.sub(r"\s+", " ", en_summary).strip().lower()
            if license_tier(sid) == "yellow" and (
                not en_summary or _is_zh_text(en_summary)
                or (_desc_norm and _sum_norm and (_sum_norm in _desc_norm or _desc_norm in _sum_norm))
            ):
                en_summary = en_title.rstrip(".") + "."
            elif not en_summary or _is_zh_text(en_summary):
                en_summary = str(src["description"] or en_title).strip()
            en_body = str(item.get("enContent") or "").strip()
            if not en_body or _is_zh_text(en_body):
                en_body = en_summary
            source_name = str(src["sourceName"]).strip()
            raw_url = str(src.get("url") or "").strip()
            source_url = _normalize_article_url(raw_url) or raw_url
            accessed_at = now.isoformat(timespec="seconds")
            published_at = str(src.get("publishedAt") or accessed_at).strip()

            used_indices.add(idx)
            used_sources.add(sid)
            used_categories.add(cat)
            source_use_counts[sid] = source_use_counts.get(sid, 0) + 1
            category_use_counts[cat] = category_use_counts.get(cat, 0) + 1
            zone_use_counts[story_zone] += 1

            license_text, license_url = source_license(src)
            enriched_stories.append(
                {
                    "id": story_id,
                    "sourceIndex": idx,
                    "sourceId": sid,
                    "region": src["region"],
                    "continent": _resolve_continent(src, item, zh_title, zh_summary),
                    "country": (
                        str(item.get("country") or "").strip()
                        or {"TW": "Taiwan", "CN": "China", "AU": "Australia", "NZ": "New Zealand", "EU": "Europe", "BR": "Brazil", "AF": "Africa", "SA": "South America", "US": "United States"}.get(src.get("region", ""), "")
                    ),
                    "url": source_url,
                    "zone": "taiwan" if src.get("region") == "TW" else "international",
                    "importance": max(1, min(5, int(item.get("importance") or 3))) if str(item.get("importance") or "").isdigit() else 3,
                    "impact": item.get("impact") if isinstance(item.get("impact"), dict) else {"kind": "local" if src.get("region") == "TW" else "none", "zh": "", "en": "", "relevant": src.get("region") == "TW"},
                    "publishedAt": published_at,
                    "category": {"zh": TOPIC_LABELS[cat][0], "en": TOPIC_LABELS[cat][1]},
                    "title": {"zh": zh_title, "en": en_title},
                    "summary": {"zh": zh_summary, "en": en_summary},
                    "content": {"zh": zh_body, "en": en_body},
                    "source": {
                        "id": sid,
                        "name": source_name,
                        "zh": source_name,
                        "en": source_name,
                        "url": source_url,
                        "publishedAt": published_at,
                        "accessedAt": accessed_at,
                        "status": "verified",
                        "license": license_text,
                        "licenseUrl": license_url,
                        "attribution": license_text,
                    },
                    "editorial": {
                        "verified": True,
                        "note": "編輯分析：依公開來源整理，供雙語閱讀參考。",
                        "license": license_text,
                    },
                }
            )
            if len(enriched_stories) == 14:
                break
        if len(enriched_stories) == 14:
            break

    seen_source_names: set[str] = set()
    deduped_stories: list[dict[str, Any]] = []
    for story in enriched_stories:
        name = str(story.get("source", {}).get("name", "")).strip().lower()
        if name and list(seen_source_names).count(name) >= 3:
            continue
        seen_source_names.add(name)
        deduped_stories.append(story)
    enriched_stories = deduped_stories

    fallback_stories: list[dict[str, Any]] = []
    if len(enriched_stories) < 14 - MAX_FALLBACK_STORIES:
        print(
            f"WARN: 新新聞只有 {len(enriched_stories)}/14 則，補位需超過上限 "
            f"{MAX_FALLBACK_STORIES} 則，本時段保留上一版，不降低品質門檻。"
        )
        return 1
    if len(enriched_stories) < 14:
        fallback_stories = load_recent_fallback_stories(
            today_str,
            enriched_stories,
            14 - len(enriched_stories),
        )
        enriched_stories.extend(fallback_stories)
        if fallback_stories:
            print(
                f"WARN: 已從昨天開始往更早日期，使用尚未補位過的新聞補位 "
                f"{len(fallback_stories)} 則"
            )
    if len(enriched_stories) < 14:
        print(
            f"INFO: 新抓取與昨日／前日歷史補位後只有 {len(enriched_stories)}/14 則；"
            "本時段保留上一版，等待下個時段重新嘗試。"
        )
        return 1

    try:
        validate_editorial_set(enriched_stories)
    except RuntimeError as exc:
        print(f"WARN: 14 則新抓取新聞未通過完整編輯驗證：{exc}")
        print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
        return 1

    try:
        from redesign_rules import publish_gate
        gate_errors = publish_gate(enriched_stories)
    except Exception as exc:  # pragma: no cover
        gate_errors = [f"發布門檻檢查失敗：{exc}"]
    if gate_errors:
        print(f"WARN: 未通過發布門檻：{gate_errors}")
        print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
        return 1

    nasa_count = sum(
        1 for item in enriched_stories
        if item.get("sourceId") == "nasa"
    )
    if nasa_count > 1:
        print("WARN: 本次 14 則新聞超過 NASA 每版最多一則的限制")
        print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
        return 1

    # Hook and Taiwan-impact must describe THIS edition. The model
    # sometimes writes them from unselected candidates, and the old code
    # reused the previous edition's analysis; both produced analysis
    # about stories that are not on the page. Rebuild any section that
    # does not reference its topic story.
    def _references(section: str, story: dict[str, Any] | None) -> bool:
        if not section or not story:
            return False
        title = str(story.get("title", {}).get("zh", ""))
        grams = {title[i:i + 3] for i in range(max(0, len(title) - 2))}
        return any(g in section for g in grams if len(g) == 3)

    by_topic = {}
    for story in enriched_stories:
        by_topic.setdefault(str(story.get("category", {}).get("zh", "")), story)
    topic_for = {"security": "安全與外交", "energy": "能源與物價",
                 "finance": "金融與貿易", "tech": "科技與供應鏈"}
    impact = generated.get("taiwanImpact") if isinstance(generated.get("taiwanImpact"), dict) else {}
    for key, label in topic_for.items():
        story = by_topic.get(label)
        section = str(impact.get(key) or "")
        causal = any(w in section for w in ("因為", "透過", "導致", "影響", "傳導", "無直接"))
        if not (_references(section, story) and causal and len(section) >= 30 and _is_zh_text(section)):
            if story:
                summary = str(story.get("summary", {}).get("zh", "")).strip()
                if not _is_zh_text(summary):
                    summary = ""
                openings = {
                    "security": "【間接影響】「{title}」影響區域安全與供應鏈風險，",
                    "energy": "【間接影響】「{title}」與能源供應和物價有關，",
                    "finance": "【間接影響】「{title}」涉及貿易與市場動向，",
                    "tech": "【間接影響】「{title}」關係到科技與供應鏈布局，",
                }
                impact[key] = (
                    openings.get(key, "【間接影響】「{title}」，").format(title=story['title']['zh'])
                    + (f"（{summary}）" if summary else "")
                    + "後續可能透過國際市場與供應鏈傳導到台灣，"
                    "實際影響程度請以原始來源的最新說明為準。"
                )
            else:
                impact[key] = f"【無直接關聯】本版沒有{label}主題新聞，因此沒有傳導路徑，對台灣無直接影響。"
    if not str(impact.get("conclusion") or "").strip():
        impact["conclusion"] = "以上為本版新聞的台灣視角整理，實際影響請以原始來源與後續發展為準。"
    for key in list(impact):
        impact[key] = clean_zh_text(impact.get(key) or "")
    # Enforce a strength label on every section so readers can tell a
    # real transmission path from a forced connection.
    for key, label in topic_for.items():
        section = str(impact.get(key) or "")
        if section.startswith(("【直接影響】", "【間接影響】", "【無直接關聯】")):
            continue
        story = by_topic.get(label)
        if "無直接" in section or not story:
            impact[key] = "【無直接關聯】" + section
        elif story.get("continent") == "Asia" and "台灣" in str(story.get("title", {}).get("zh", "")):
            impact[key] = "【直接影響】" + section
        else:
            impact[key] = "【間接影響】" + section
    generated["taiwanImpact"] = impact
    # Same check for the English analysis: each section must reference
    # its topic story's English title, otherwise rebuild it from that
    # story instead of publishing analysis about another topic.
    def _references_en(section: str, story: dict[str, Any] | None) -> bool:
        if not section or not story:
            return False
        title = str(story.get("title", {}).get("en", "")).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", title)]
        lowered = section.lower()
        return sum(1 for w in words if w in lowered) >= 2

    impact_en = generated.get("taiwanImpactEn") if isinstance(generated.get("taiwanImpactEn"), dict) else {}
    for key, label in topic_for.items():
        story = by_topic.get(label)
        if not _references_en(str(impact_en.get(key) or ""), story):
            if story:
                impact_en[key] = (
                    f"This edition's story \"{story['title']['en']}\" is the "
                    "one to watch for Taiwan; follow the original source "
                    "for the latest developments."
                )
            else:
                impact_en[key] = (
                    "This edition has no story on this topic, so there is "
                    "no direct impact on Taiwan."
                )
    if not str(impact_en.get("conclusion") or "").strip():
        impact_en["conclusion"] = (
            "This is this edition's Taiwan-focused summary; see the "
            "original sources for the authoritative details."
        )
    label_en = {"【直接影響】": "[Direct impact] ", "【間接影響】": "[Indirect impact] ",
                "【無直接關聯】": "[No direct link] "}
    for key in topic_for:
        zh_section = str(impact.get(key) or "")
        for zh_label, en_label in label_en.items():
            if zh_section.startswith(zh_label):
                section_en = str(impact_en.get(key) or "")
                for other in label_en.values():
                    section_en = section_en.replace(other.strip(), "").strip()
                impact_en[key] = en_label + section_en
                break
    generated["taiwanImpactEn"] = impact_en
    hook = clean_zh_text(generated.get("hook") or "")
    if sum(1 for s in enriched_stories if _references(hook, s)) < 2:
        hook = "本版重點：" + "；".join(s["title"]["zh"] for s in enriched_stories[:3]) + "。"
    generated["hook"] = hook

    news_payload = {
        "editionDate": today_str,
        "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "updatedAt": now.isoformat(timespec="seconds"),
        "date": today_str,
        "hook": str(generated.get("hook") or "").strip() or f"{today_str} 全球七則新聞與台灣影響速覽",
        "newsList": enriched_stories,
        "stories": enriched_stories,
        "taiwanImpact": _fill_impact(generated.get("taiwanImpact"), "本時段分析資料不足，請以原始來源為準。"),
        "taiwanImpactEn": _fill_impact(generated.get("taiwanImpactEn"), "Analysis is limited this edition; please consult the original sources."),
        "fallbackUsed": bool(fallback_stories),
        "fallbackCount": len(fallback_stories),
        "fallbackNote": (
            "本版部分新聞因新來源不足或 Gemini 每日額度耗盡，已由昨天開始往更早日期，使用尚未補位過的歷史新聞透明補位。"
            if fallback_stories else "本版 7 則新聞均為本次時段新抓取並通過完整驗證。"
        ),
    }
    atomic_write_json(NEWS_JSON_PATH, news_payload)

    archive_payload: list[dict[str, Any]] = []
    if ARCHIVE_JSON_PATH.exists():
        try:
            existing = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
            if isinstance(existing, list):
                archive_payload = existing
        except Exception:
            archive_payload = []
    archive_payload.insert(0, news_payload)
    atomic_write_json(ARCHIVE_JSON_PATH, archive_payload[:60])

    print(f"PASS: 已更新 {NEWS_JSON_PATH}（{len(enriched_stories)} 則，時間 {news_payload['updatedAt']}）")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
