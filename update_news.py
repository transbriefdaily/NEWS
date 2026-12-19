#!/usr/bin/env python3
"""TransBrief automated news updater with v1beta model discovery and 404 diagnostics."""

from __future__ import annotations

import datetime as dt
import email.utils
import html
import json
import os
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

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
NEWS_JSON_PATH = (PUBLIC_DIR / "news.json") if (PUBLIC_DIR / "news.json").exists() else (ROOT_DIR / "news.json")
ARCHIVE_JSON_PATH = (
    (PUBLIC_DIR / "news_archive.json") if (PUBLIC_DIR / "news_archive.json").exists() else (ROOT_DIR / "news_archive.json")
)

SOURCE_CATALOG: list[dict[str, str]] = [
    {"id": "nasa", "name": "NASA", "category": "space", "region": "US", "url": "https://www.nasa.gov/news-release/feed/"},
    {"id": "un_news", "name": "UN News", "category": "global", "region": "UN", "url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml"},
    {"id": "who_news", "name": "WHO", "category": "health", "region": "INTL", "url": "https://www.who.int/rss-feeds/news-english.xml"},
    {"id": "state_dept", "name": "U.S. Department of State", "category": "diplomacy", "region": "US", "url": "https://www.state.gov/rss-feed/press-releases/feed/"},
    {"id": "bbc_world", "name": "BBC World", "category": "world", "region": "UK", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"id": "bbc_tech", "name": "BBC Technology", "category": "tech", "region": "UK", "url": "https://feeds.bbci.co.uk/news/technology/rss.xml"},
    {"id": "bbc_business", "name": "BBC Business", "category": "economy", "region": "UK", "url": "https://feeds.bbci.co.uk/news/business/rss.xml"},
]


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


def fetch_feed_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBriefBot/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            xml_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        print(f"SKIP: {source['name']} HTTP {exc.code}，改用其他白名單來源")
        return []
    except Exception as exc:
        print(f"SKIP: {source['name']} 抓取失敗（{exc}），改用其他白名單來源")
        return []

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        print(f"SKIP: {source['name']} XML 解析失敗（{exc}）")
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
            or ""
        ).strip()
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
        items.append(
            {
                "sourceId": source["id"],
                "sourceName": source["name"],
                "category": source["category"],
                "region": source["region"],
                "title": title,
                "url": link,
                "description": desc[:600],
                "publishedAt": _parse_date(pub).isoformat(),
            }
        )
    return items


def collect_diverse_articles() -> list[dict[str, Any]]:
    seen_sources: set[str] = set()
    seen_categories: set[str] = set()
    collected: list[dict[str, Any]] = []

    for source in SOURCE_CATALOG:
        entries = fetch_feed_articles(source, max_items=3)
        for entry in entries:
            if source["id"] in seen_sources or source["category"] in seen_categories:
                continue
            entry["sourceIndex"] = len(collected)
            collected.append(entry)
            seen_sources.add(source["id"])
            seen_categories.add(source["category"])
            break

    if len(collected) < 5:
        for source in SOURCE_CATALOG:
            if source["id"] in seen_sources:
                continue
            entries = fetch_feed_articles(source, max_items=2)
            for entry in entries:
                entry["sourceIndex"] = len(collected)
                collected.append(entry)
                seen_sources.add(source["id"])
                break
            if len(collected) >= 8:
                break

    return collected


def discover_model_v1beta(api_key: str) -> str:
    """Query v1beta models list and pick a supported generateContent model."""
    api_version = "v1beta"
    list_url = f"{GEMINI_BASE_URL}/{api_version}/models?pageSize=1000"
    request = urllib.request.Request(
        list_url,
        headers={"x-goog-api-key": api_key},
    )
    try:
        payload = _request_json(request)
    except RuntimeError as exc:
        print(f"ERROR: v1beta ListModels 失敗：{exc}")
        raise

    models = payload.get("models", [])
    supported: list[str] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue
        name = str(item.get("name", "")).removeprefix("models/").strip()
        if name:
            supported.append(name)

    print(f"INFO: v1beta 可用 generateContent 模型數={len(supported)} -> {supported[:15]}")

    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    if preferred and preferred in supported:
        return preferred

    preferred_order = (
        "gemini-3.5-flash-lite",
        "gemini-flash-lite-latest",
        "gemini-3.1-flash-lite-preview",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-3-flash-preview",
    )
    for candidate in preferred_order:
        if candidate in supported:
            return candidate

    stable_candidates = [
        m
        for m in supported
        if m != "gemini-2.5-flash"
        and not any(
            tag in m.lower()
            for tag in ("preview", "experimental", "latest", "embedding", "imagen", "veo")
        )
    ]
    if stable_candidates:
        return stable_candidates[0]
    if supported:
        return supported[0]

    raise RuntimeError("v1beta models list 沒有任何支援 generateContent 的模型")


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.IGNORECASE | re.MULTILINE)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise json.JSONDecodeError("No JSON object found", cleaned, 0)
    return json.loads(cleaned[start : end + 1])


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
        "articles": articles[:30],
        "instructions": (
            "只可使用提供的 sourceIndex 與其事實，不得自行產生網址、時間、來源或數字。"
            "選出五則不同的新聞，每個 sourceIndex 與 sourceId 只能使用一次，且五則的 category（新聞類型）必須完全不重複。"
            "用自己的文字撰寫繁體中文與英文標題、摘要與內文，不要逐字複製或
