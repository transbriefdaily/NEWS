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
    {"id": "noaa", "name": "NOAA", "category": "climate", "region": "US", "url": "https://www.noaa.gov/news-releases/feed"},
    {"id": "usgs", "name": "USGS", "category": "science", "region": "US", "url": "https://www.usgs.gov/news/rss"},
    {"id": "un_news", "name": "UN News", "category": "global", "region": "UN", "url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml"},
    {"id": "ec_news", "name": "European Commission", "category": "policy", "region": "EU", "url": "https://ec.europa.eu/commission/presscorner/api/files?format=rss"},
    {"id": "world_bank", "name": "World Bank", "category": "economy", "region": "INTL", "url": "https://search.worldbank.org/api/v2/news?format=rss"},
    {"id": "who_news", "name": "WHO", "category": "health", "region": "INTL", "url": "https://www.who.int/rss-feeds/news-english.xml"},
    {"id": "state_dept", "name": "U.S. Department of State", "category": "diplomacy", "region": "US", "url": "https://www.state.gov/rss-feed/press-releases/feed/"},
    {"id": "dol_news", "name": "U.S. Department of Labor", "category": "labor", "region": "US", "url": "https://www.dol.gov/rss/releases/dol/新闻.xml"},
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
    except (urllib.error.URLError
