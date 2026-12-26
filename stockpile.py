#!/usr/bin/env python3
"""TransBrief 常備庫存（2026-12-26 站主批准「常備庫存＋連假模式」）。

概念（與舊稿補位的區別）：庫存只存「選稿後沒用上的高品質新稿」，
不是已出刊舊聞。平常日出刊成功後，把沒被選用、但不易過期的合格
候選存進常備庫；某版某一區新稿不足每區最低則數（ZONE_STORY_MIN）
時，自動先用庫存補到最低則數，補完仍不足就照舊保留上一版。

判準（寫死在程式，不靠人事先設定）：
- 只存綠燈授權來源：黃燈來源依法只能用自寫摘要，庫存稿是照來源
  資料整理出刊的，不能把黃燈原文摘要存起來日後照用。
- 只存不易過期的分類：科技與供應鏈、健康與社會、文化與生活、
  金融與貿易、能源與物價（科學解說、實用資訊、政策解說類）。
  安全與外交、氣候與災害不存：戰事進展與災害警報幾小時就過期。
- 標題或摘要出現時效詞（今天/即時/快訊/警報/收盤…）一律不存，
  避免把「今天發生」的新聞過幾天當新消息出刊。
- 保存期限 7 天（自抓取日算起）：到期自動淘汰，永不使用。
- 庫存稿用過即標記 used，永不重複出刊；出刊前照常過跨版去重、
  每區來源/分類上限與全部發布門檻（呼叫端負責，本模組只選稿）。

全部純函式、無外部服務、無費用；失敗時呼叫端保留上一版。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable

import edition_ops

MAX_AGE_DAYS = 7          # 庫存保存上限（天，自 fetchedAt 起算）
MAX_ENTRIES = 60          # 庫存總量上限，超過時先淘汰最舊的未用稿
MAX_INJECT_PER_ZONE = 6   # 單版單區最多注入幾則庫存候選（避免無謂膨脹）

# 不易過期的分類（update_news.TOPIC_LABELS 的 key）。
EVERGREEN_CATEGORIES = {"tech", "health", "culture", "finance", "energy"}

# 時效詞：出現任一即視為易過期，不入庫。
_TIME_SENSITIVE_RE = re.compile(
    r"今天|今日|昨日|昨天|明天|明日|今晚|昨晚|本週|這週|下週|稍早|剛剛|"
    r"即時|快訊|最新消息|警報|特報|警戒|發布.*?(?:颱風|地震|豪雨)|"
    r"收盤|盤中|開盤|"
    r"\btoday\b|\byesterday\b|\btomorrow\b|\bbreaking\b|\bjust in\b|"
    r"\bthis week\b|\btonight\b",
    re.I,
)


def stock_id_for(url: str, title: str) -> str:
    raw = f"{str(url or '').strip().lower()}|{str(title or '').strip().lower()}"
    return "stk-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_evergreen(candidate: dict[str, Any], category_key: str,
                 license_tier_value: str) -> bool:
    """入庫判準：綠燈授權＋不易過期分類＋無時效詞。"""
    if str(license_tier_value or "").strip().lower() != "green":
        return False
    if category_key not in EVERGREEN_CATEGORIES:
        return False
    text = f"{candidate.get('title') or ''} {candidate.get('description') or ''}"
    if _TIME_SENSITIVE_RE.search(text):
        return False
    if not str(candidate.get("url") or "").strip():
        return False
    if not str(candidate.get("title") or "").strip():
        return False
    return True


def make_entry(candidate: dict[str, Any], category_key: str,
               zone: str, fetched_at: str) -> dict[str, Any]:
    """把候選稿快照成庫存條目：連同原文網址、授權、來源、分類一起存。"""
    license_text, license_url = "", ""
    lic = candidate.get("_license") or {}
    if isinstance(lic, dict):
        license_text = str(lic.get("text") or "")
        license_url = str(lic.get("url") or "")
    return {
        "stockId": stock_id_for(str(candidate.get("url") or ""),
                                str(candidate.get("title") or "")),
        # 候選原形（出刊時還原成候選走既有模板/把關路徑）
        "title": str(candidate.get("title") or ""),
        "description": str(candidate.get("description") or ""),
        "url": str(candidate.get("url") or ""),
        "sourceId": str(candidate.get("sourceId") or ""),
        "sourceName": str(candidate.get("sourceName") or ""),
        "region": str(candidate.get("region") or ""),
        "continentHint": str(candidate.get("continentHint") or ""),
        "category": str(candidate.get("category") or ""),
        "author": str(candidate.get("author") or ""),
        "publishedAt": str(candidate.get("publishedAt") or ""),
        # 庫存管理欄位
        "categoryKey": category_key,
        "zone": zone,
        "licenseTier": "green",
        "licenseText": license_text,
        "licenseUrl": license_url,
        "fetchedAt": fetched_at,
        "usedAt": "",
        "usedEdition": "",
    }


def _parse_date(value: str):
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(str(value or "")).date()
    except ValueError:
        return None


def purge_expired(entries: list[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    """淘汰抓取日超過 MAX_AGE_DAYS 天的條目（用過的也一併清掉）。"""
    today_d = _parse_date(today)
    if today_d is None:
        return list(entries)
    kept = []
    for e in entries:
        fetched = _parse_date(str(e.get("fetchedAt") or ""))
        if fetched is None:
            continue  # 無抓取日期的條目視為不可信，淘汰
        if (today_d - fetched).days > MAX_AGE_DAYS:
            continue
        kept.append(e)
    return kept


def deposit(entries: list[dict[str, Any]],
            new_entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """新稿入庫：同網址/同標題不重複存；總量超過上限先淘汰最舊未用稿。"""
    out = list(entries)
    seen_urls = {str(e.get("url") or "").strip().lower() for e in out}
    seen_titles = {str(e.get("title") or "").strip().lower() for e in out}
    added = 0
    for e in new_entries:
        url = str(e.get("url") or "").strip().lower()
        title = str(e.get("title") or "").strip().lower()
        if not url or url in seen_urls or (title and title in seen_titles):
            continue
        out.append(e)
        seen_urls.add(url)
        if title:
            seen_titles.add(title)
        added += 1
    while len(out) > MAX_ENTRIES:
        # 先淘汰最舊的未用稿；全都用過才淘汰最舊的已用稿（僅作紀錄）。
        unused = [e for e in out if not e.get("usedAt")]
        victim = min(unused or out, key=lambda e: str(e.get("fetchedAt") or ""))
        out.remove(victim)
    return out, added


def eligible_entries(entries: list[dict[str, Any]], zone: str,
                     history: list[dict[str, Any]],
                     today: str) -> list[dict[str, Any]]:
    """某區可注入的庫存稿：未用、未過期、與近 6 版已刊不重複。

    history 為已刊故事（edition_ops.history_stories 的輸出形狀）；
    重複判定沿用跨版去重的 duplicate_verdict（同網址、或標題高度
    相似且無新進展，一律擋下；庫存稿不主張「事件更新」放行）。
    """
    fresh = purge_expired(entries, today)
    picked: list[dict[str, Any]] = []
    for e in fresh:
        if e.get("usedAt"):
            continue
        if str(e.get("zone") or "") != zone:
            continue
        verdict = edition_ops.duplicate_verdict(
            {"title": e.get("title"), "url": e.get("url"),
             "description": e.get("description")}, history)
        if verdict["duplicate"] or verdict["is_update"]:
            continue
        picked.append(e)
        if len(picked) >= MAX_INJECT_PER_ZONE:
            break
    return picked


def trim_stock_stories(stories: list[dict[str, Any]],
                       zone_of: Callable[[dict[str, Any]], str],
                       zone_min: int,
                       max_per_source: int = 2,
                       max_per_category: int = 2,
                       ) -> tuple[list[dict[str, Any]], list[str]]:
    """出刊前修剪：庫存稿只補到每區最低則數，多的退回（不標記用過）。

    - 該區新稿已達最低則數：庫存稿全數退回，本版不用庫存。
    - 新稿不足：依序保留庫存稿補到最低則數，但保留後該區任一來源
      或分類不得超過上限（與 publish_gate 同步，超限的退回）。
    回傳 (修剪後故事清單, 實際用到的 stockId 清單)。
    """
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for s in stories:
        bucket = grouped.setdefault(zone_of(s), {"fresh": [], "stock": []})
        bucket["stock" if s.get("fromStockpile") else "fresh"].append(s)
    keep_stock_ids: set[str] = set()
    for bucket in grouped.values():
        fresh = bucket["fresh"]
        if len(fresh) >= zone_min:
            continue
        source_counts: dict[str, int] = {}
        category_counts: dict[str, int] = {}
        for s in fresh:
            sid = str(s.get("sourceId") or "")
            cat = s.get("category") or {}
            cat_zh = str(cat.get("zh") if isinstance(cat, dict) else cat or "")
            if sid:
                source_counts[sid] = source_counts.get(sid, 0) + 1
            if cat_zh:
                category_counts[cat_zh] = category_counts.get(cat_zh, 0) + 1
        kept = 0
        for s in bucket["stock"]:
            if len(fresh) + kept >= zone_min:
                break
            sid = str(s.get("sourceId") or "")
            cat = s.get("category") or {}
            cat_zh = str(cat.get("zh") if isinstance(cat, dict) else cat or "")
            if sid and source_counts.get(sid, 0) >= max_per_source:
                continue
            if cat_zh and category_counts.get(cat_zh, 0) >= max_per_category:
                continue
            keep_stock_ids.add(str(s.get("stockId") or ""))
            if sid:
                source_counts[sid] = source_counts.get(sid, 0) + 1
            if cat_zh:
                category_counts[cat_zh] = category_counts.get(cat_zh, 0) + 1
            kept += 1
    kept_stories = [
        s for s in stories
        if not s.get("fromStockpile") or str(s.get("stockId") or "") in keep_stock_ids
    ]
    return kept_stories, sorted(keep_stock_ids)


def mark_used(entries: list[dict[str, Any]], stock_ids: list[str],
              edition_id: str, used_at: str) -> list[dict[str, Any]]:
    """把實際出刊的庫存稿標記用過，之後永不再選。"""
    ids = set(stock_ids)
    out = []
    for e in entries:
        e = dict(e)
        if str(e.get("stockId") or "") in ids and not e.get("usedAt"):
            e["usedAt"] = used_at
            e["usedEdition"] = edition_id
        out.append(e)
    return out
