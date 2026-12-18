#!/usr/bin/env python3
"""Fetch only allow-listed government/open-license news sources and create an edition."""
from __future__ import annotations

import html
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from validate_news import validate

ROOT = Path(__file__).resolve().parent
ARCHIVE_PATH = ROOT / "news_archive.json"
TAIPEI = timezone(timedelta(hours=8))
LOOKBACK_DAYS = 7
TRACKING_QUERY_KEYS = {"at_medium", "at_campaign", "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"}

# 只在這份白名單內抓取。每個來源都有授權說明與允許網域；未知來源會直接拒絕。
SOURCE_CATALOG = (
    {
        "id": "wikinews",
        "name": "Wikinews",
        "feed_url": "https://en.wikinews.org/w/index.php?title=Special:RecentChanges&feed=atom&days=30&namespace=0",
        "source_page": "https://en.wikinews.org/wiki/Wikinews:Copyright",
        "license": "CC BY 4.0 (2024-12-16 之後發布的內容)",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "Wikinews contributors",
        "region": "global",
        "language": "en",
        "allowed_hosts": {"en.wikinews.org"},
    },
    {
        "id": "zh-wikinews",
        "name": "中文維基新聞",
        "feed_url": "https://zh.wikinews.org/w/index.php?title=Special:RecentChanges&feed=atom&days=30&namespace=0",
        "source_page": "https://zh.wikinews.org/zh-tw/Template:%E7%B6%AD%E5%9F%BA%E6%96%B0%E8%81%9E%E7%89%88%E6%AC%8A%E7%B0%A1%E6%98%8E%E6%8C%87%E5%8D%97",
        "license": "CC BY 4.0（除非文章另有明確標示）",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "中文維基新聞 contributors",
        "region": "global",
        "language": "zh",
        "allowed_hosts": {"zh.wikinews.org"},
    },
    {
        "id": "nstc",
        "name": "國家科學及技術委員會",
        "feed_url": "https://www.nstc.gov.tw/nstc/rss/news",
        "source_page": "https://www.nstc.gov.tw/folksonomy/rss",
        "license": "NSTC RSS：個人／非營利、非商業使用，須保留出處",
        "license_url": "https://www.nstc.gov.tw/folksonomy/rss",
        "attribution": "國家科學及技術委員會",
        "region": "taiwan",
        "language": "zh",
        "allowed_hosts": {"nstc.gov.tw"},
    },
    {
        "id": "taiwan-executive-yuan",
        "name": "行政院",
        "feed_url": "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3",
        "source_page": "https://www.ey.gov.tw/Page/2EADDBFEDDB6357E",
        "license": "政府資料開放授權條款-第1版（台灣政府開放資料授權）",
        "license_url": "https://data.gov.tw/license",
        "attribution": "行政院",
        "region": "taiwan",
        "language": "zh",
        "allowed_hosts": {"ey.gov.tw"},
    },
    {
        "id": "taiwan-moea",
        "name": "經濟部",
        "feed_url": "https://www.moea.gov.tw/Mns/populace/news/NewsRSSdetail.aspx?Kind=1",
        "source_page": "https://www.moea.gov.tw/Mns/populace/content/ContentFoot.aspx?menu_id=13863",
        "license": "政府資料開放授權條款-第1版（台灣政府開放資料授權）",
        "license_url": "https://data.gov.tw/license",
        "attribution": "經濟部",
        "region": "taiwan",
        "language": "zh",
        "allowed_hosts": {"moea.gov.tw"},
    },
    {
        "id": "taiwan-moa",
        "name": "農業部",
        "feed_url": "https://www.moa.gov.tw/open_data.php?format=rss&func=news_agri",
        "source_page": "https://www.moa.gov.tw/ws.php?id=9817",
        "license": "農業部 RSS：非商業用途免費使用，須標明每則出處",
        "license_url": "https://www.moa.gov.tw/ws.php?id=9817",
        "attribution": "農業部",
        "region": "taiwan",
        "language": "zh",
        "allowed_hosts": {"moa.gov.tw"},
    },
    {
        "id": "nasa",
        "name": "NASA",
        "feed_url": "https://www.nasa.gov/rss/dyn/breaking_news.rss",
        "source_page": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "license": "美國政府／NASA 內容通常為 Public Domain；逐項排除另標示第三方權利的素材",
        "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "attribution": "NASA",
        "region": "global",
        "language": "en",
        "allowed_hosts": {"nasa.gov"},
    },
    {
        "id": "noaa",
        "name": "NOAA",
        "feed_url": "https://www.noaa.gov/rss.xml",
        "source_page": "https://www.noaa.gov/rss-feeds",
        "license": "美國政府／NOAA 官方文字內容通常為 Public Domain；逐項排除第三方權利內容",
        "license_url": "https://www.noaa.gov/rss-feeds",
        "attribution": "NOAA",
        "region": "global",
        "language": "en",
        "allowed_hosts": {"noaa.gov"},
    },
    {
        "id": "us-state-department",
        "name": "U.S. Department of State",
        "feed_url": "https://www.state.gov/rss-feed/press-releases/feed/",
        "source_page": "https://www.state.gov/copyright-information",
        "license": "U.S. Department of State website information is Public Domain unless copyright is indicated",
        "license_url": "https://www.state.gov/copyright-information",
        "attribution": "U.S. Department of State",
        "region": "global",
        "language": "en",
        "allowed_hosts": {"state.gov"},
    },
    {
        "id": "us-department-of-labor",
        "name": "U.S. Department of Labor",
        "feed_url": "https://www.dol.gov/rss/releases.xml",
        "source_page": "https://www.dol.gov/general/aboutdol/copyright",
        "license": "U.S. Department of Labor public-domain federal works unless copyright is indicated",
        "license_url": "https://www.dol.gov/general/aboutdol/copyright",
        "attribution": "U.S. Department of Labor",
        "region": "global",
        "language": "en",
        "allowed_hosts": {"dol.gov"},
    },
)


def canonical_url(value: str) -> str:
    """Normalize a source URL so tracking parameters do not defeat deduplication."""
    parts = urlsplit(value.strip())
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True) if key.lower() not in TRACKING_QUERY_KEYS]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))


def parse_datetime(value: str) -> str:
    value = value.strip()
    for pattern in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            parsed = datetime.strptime(value, pattern)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError as exc:
        raise RuntimeError(f"來源缺少可解析的發布時間：{value!r}") from exc


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def child_text(element: ET.Element, names: set[str]) -> str:
    for child in list(element):
        if local_name(child.tag) in names and (child.text or "").strip():
            return child.text or ""
    return ""


def child_link(element: ET.Element) -> str:
    for child in list(element):
        if local_name(child.tag) == "link":
            href = child.attrib.get("href", "").strip()
            if href:
                return href
            if (child.text or "").strip():
                return child.text.strip()
    return child_text(element, {"link"}).strip()


def load_archive() -> set[str]:
    if not ARCHIVE_PATH.exists():
        return set()
    try:
        payload = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"新聞去重記錄無法讀取：{exc}") from exc
    urls = payload.get("sourceUrls", []) if isinstance(payload, dict) else []
    if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
        raise RuntimeError("news_archive.json 的 sourceUrls 必須是字串陣列")
    return {canonical_url(url) for url in urls if url.strip()}


def write_text_atomically(path: Path, content: str) -> None:
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as temporary:
            temporary.write(content)
            temporary_path = temporary.name
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path:
            Path(temporary_path).unlink(missing_ok=True)
        raise RuntimeError(f"無法安全寫入 {path.name}：{exc}") from exc


def fetch_source(source: dict, seen_urls: set[str], today_taipei: date) -> list[dict]:
    request = urllib.request.Request(source["feed_url"], headers={"User-Agent": "TransBrief/4.0 (+open-license-sources)"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            root = ET.fromstring(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code in {403, 404, 429}:
            # 單一可選來源被阻擋、暫時不存在或限流時跳過；若其他白名單來源不足五則，後續仍會安全停止。
            print(f"SKIP: {source['name']} HTTP {exc.code}，改用其他白名單來源", file=sys.stderr)
            return []
        raise RuntimeError(f"{source['name']} 來源抓取失敗：{exc}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        # TLS handshake、DNS、連線重置或其他可恢復的連線錯誤不應阻塞其他白名單來源。
        print(f"SKIP: {source['name']} 連線錯誤（{exc}），改用其他白名單來源", file=sys.stderr)
        return []
    except ET.ParseError as exc:
        raise RuntimeError(f"{source['name']} 來源抓取失敗：{exc}") from exc

    candidates: list[dict] = []
    for item in root.iter():
        if local_name(item.tag) not in {"item", "entry"}:
            continue
        title = clean_text(child_text(item, {"title"}))
        url = canonical_url(child_link(item))
        published_raw = child_text(item, {"pubDate", "published", "updated", "date"})
        if not title or not url or not published_raw:
            continue
        parsed_url = urlsplit(url)
        host = (parsed_url.hostname or "").lower().rstrip(".")
        if parsed_url.scheme != "https" or not any(host == allowed or host.endswith("." + allowed) for allowed in source["allowed_hosts"]):
            raise RuntimeError(f"{source['name']} 出現不在白名單的 HTTPS 網址：{url}")
        published_at = parse_datetime(published_raw)
        published_day = datetime.fromisoformat(published_at.replace("Z", "+00:00")).astimezone(TAIPEI).date()
        if published_day < today_taipei - timedelta(days=LOOKBACK_DAYS) or published_day > today_taipei or url in seen_urls:
            continue
        description = clean_text(child_text(item, {"description", "summary", "content"}))
        candidates.append({
            "title": title,
            "description": description[:4000],
            "url": url,
            "publishedAt": published_at,
            "publishedDayTaipei": published_day.isoformat(),
            "sourceId": source["id"],
            "sourceName": source["name"],
            "license": source["license"],
            "licenseUrl": source["license_url"],
            "attribution": source["attribution"],
            "sourcePage": source["source_page"],
            "language": source["language"],
        })
    return candidates


def fetch_candidates(seen_urls: set[str], today_taipei: date) -> list[dict]:
    candidates: list[dict] = []
    for source in SOURCE_CATALOG:
        candidates.extend(fetch_source(source, seen_urls, today_taipei))
    unique: list[dict] = []
    candidate_urls: set[str] = set()
    for article in sorted(candidates, key=lambda item: item["publishedAt"], reverse=True):
        if article["url"] in candidate_urls:
            continue
        candidate_urls.add(article["url"])
        article["sourceIndex"] = len(unique)
        unique.append(article)
    if len(unique) < 5:
        raise RuntimeError(f"授權白名單來源去除已發布內容後只剩 {len(unique)} 則，無法補足 5 則，本次停止")
    english = [article for article in unique if article["language"] == "en"]
    chinese = [article for article in unique if article["language"] == "zh"]
    selected: list[dict] = english[:4]
    selected_urls = {article["url"] for article in selected}
    for article in chinese + english[4:]:
        if len(selected) >= 5:
            break
        if article["url"] not in selected_urls:
            selected.append(article)
            selected_urls.add(article["url"])
    if len(selected) < 5:
        raise RuntimeError(f"英文／中文開放授權來源去重後只剩 {len(selected)} 則，無法補足 5 則，本次停止")
    return selected


def call_model(articles: list[dict], today: str) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    prompt = {
        "date": today,
        "articles": articles[:30],
        "instructions": (
            "只可使用提供的 sourceIndex 與其事實，不得自行產生網址、時間、來源或數字。"
            "選出五則不同的新聞，每個 sourceIndex 只能使用一次；輸入資料已優先安排至少四則英文來源，不得任意改變來源數量。"
            "用自己的文字撰寫繁體中文與英文標題、摘要與內文，不要逐字複製或逐句翻譯 title/description。"
            "保留 sourceIndex 與 sourceId；台灣影響必須明確標為編輯分析。"
            "回傳 JSON：hook, stories[{sourceIndex,sourceId,category,title,summary,enTitle,enSummary,zhContent,enContent}], "
            "taiwanImpact{security,energy,finance,tech,conclusion}。"
        ),
    }
    prompt_text = json.dumps(prompt, ensure_ascii=False)
    if api_key:
        body = json.dumps({"contents": [{"parts": [{"text": prompt_text}]}], "generationConfig": {"responseMimeType": "application/json"}}, ensure_ascii=False).encode()
        request = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent", data=body, headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    else:
        proxy_key = os.environ.get("OPENAI_API_KEY", "").strip()
        proxy_base = os.environ.get("OPENAI_API_BASE", "").rstrip("/")
        if not proxy_key or not proxy_base:
            raise RuntimeError("未設定 GEMINI_API_KEY，且 Manus 內建模型代理不可用；為避免發布未驗證內容，本次更新停止")
        body = json.dumps({
            "model": "gpt-6-luna",
            "messages": [
                {"role": "system", "content": "你是 TransBrief 的嚴格新聞編輯。只能根據輸入來源事實，輸出 JSON，不得補造網址、時間、來源或數字。"},
                {"role": "user", "content": prompt_text},
            ],
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 5000,
            "reasoning": {"effort": "low"},
        }, ensure_ascii=False).encode()
        request = urllib.request.Request(f"{proxy_base}/chat/completions", data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {proxy_key}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode())
        if api_key:
            text = payload["candidates"][0]["content"]["parts"][0]["text"].strip()
        else:
            text = payload["choices"][0]["message"]["content"].strip()
        return json.loads(text.strip("` ").removeprefix("json\n"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"AI 產生內容失敗：{exc}") from exc


def require_original_text(value: object, source: dict, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise RuntimeError(f"AI 缺少 {field}")
    source_title = re.sub(r"\W+", "", source["title"]).lower()
    candidate = re.sub(r"\W+", "", text).lower()
    if len(source_title) >= 40 and source_title in candidate:
        raise RuntimeError(f"AI 的 {field} 疑似直接複製來源標題，停止發布")
    return text


def build_data(articles: list[dict], generated: dict, now: str) -> dict:
    by_index = {int(article["sourceIndex"]): article for article in articles}
    stories: list[dict] = []
    used_indexes: set[int] = set()
    for number, story in enumerate(generated.get("stories", []), 1):
        try:
            source_index = int(story["sourceIndex"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"第 {number} 則新聞缺少有效 sourceIndex") from exc
        if source_index in used_indexes:
            raise RuntimeError(f"AI 重複選用了 sourceIndex={source_index}，停止發布")
        source = by_index.get(source_index)
        if not source or story.get("sourceId") != source["sourceId"]:
            raise RuntimeError(f"第 {number} 則新聞來源不在授權白名單或 sourceId 不符，停止發布")
        used_indexes.add(source_index)
        stories.append({
            "id": f"{now[:10]}-{now[11:16].replace(':', '')}-story-{number}",
            "category": {"zh": require_original_text(story.get("category"), source, "category"), "en": "Open-license News"},
            "title": {"zh": require_original_text(story.get("title"), source, "title.zh"), "en": require_original_text(story.get("enTitle"), source, "title.en")},
            "summary": {"zh": require_original_text(story.get("summary"), source, "summary.zh"), "en": require_original_text(story.get("enSummary"), source, "summary.en")},
            "content": {"zh": require_original_text(story.get("zhContent"), source, "content.zh"), "en": require_original_text(story.get("enContent"), source, "content.en")},
            "source": {"name": source["sourceName"], "url": source["url"], "publishedAt": source["publishedAt"], "accessedAt": now, "status": "verified", "license": source["license"], "licenseUrl": source["licenseUrl"], "attribution": source["attribution"], "sourcePage": source["sourcePage"]},
            "editorial": {"type": "open-license-original-summary", "verified": True, "confidence": "source-linked"},
        })
    if len(stories) != 5:
        raise RuntimeError("AI 回傳新聞不是 5 則，停止發布")
    return {"editionDate": now[:10], "updatedAt": now, "timezone": "Asia/Taipei", "updateSchedule": ["07:00", "12:00", "18:00"], "hook": require_original_text(generated.get("hook"), articles[0], "hook"), "newsList": stories, "taiwanImpact": generated["taiwanImpact"]}


def render_script(data: dict) -> str:
    lines = [f"{data['hook']} 今天是{data['editionDate']}，最後更新於{data['updatedAt']}。\n"]
    for number, story in enumerate(data["newsList"], 1):
        source = story["source"]
        lines.append(f"第{number}則：{story['title']['zh']}\n{story['content']['zh']}\n{story['content']['en']}\n來源：{source['name']} {source['url']}\n授權：{source['license']}｜署名：{source['attribution']}\n")
    impact = data["taiwanImpact"]
    lines.append("【台灣影響】\n" + "\n".join(f"{label}：{impact[key]}" for key, label in (("security", "安全與外交"), ("energy", "能源與物價"), ("finance", "金融市場"), ("tech", "科技與供應鏈"), ("conclusion", "結語"))))
    return "\n".join(lines)


def main() -> int:
    now = datetime.now(TAIPEI).isoformat(timespec="seconds")
    archive = load_archive()
    articles = fetch_candidates(archive, datetime.now(TAIPEI).date())
    generated = call_model(articles, now[:10])
    data = build_data(articles, generated, now)
    errors = validate(data)
    if errors:
        raise RuntimeError("資料驗證失敗：\n" + "\n".join(errors))
    archive.update(canonical_url(story["source"]["url"]) for story in data["newsList"])
    outputs = ((ROOT / "news.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n"), (ROOT / "script.txt", render_script(data)), (ARCHIVE_PATH, json.dumps({"description": "Canonical source URLs already published by TransBrief.", "sourceUrls": sorted(archive)}, ensure_ascii=False, indent=2) + "\n"))
    for path, content in outputs:
        write_text_atomically(path, content)
    print(f"PASS: {data['editionDate']} {now[11:16]} 已產生 5 則授權白名單、來源可追溯新聞")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
