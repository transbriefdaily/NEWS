"""常備庫存＋連假模式（v2 同步正式系統，2026-12-26 站主批准）。

與正式系統 stockpile.py 同一套判準：
- 只存綠燈授權來源（licenseLevel == "green"）；黃燈只能自寫摘要，
  庫存稿是照來源資料整理出刊的，不入庫。
- 只存不易過期的分類：科技與供應鏈、健康與社會、文化與生活、
  金融與貿易、能源與物價；安全與外交、氣候與災害不存。
- 標題/摘要出現時效詞（今天/即時/快訊/警報/收盤…）不存。
- 保存期限 7 天（自存入日起算），到期自動淘汰。
- 用過即標記，永不重複出刊；補版時照常過 content_errors、
  validate_story 與每區來源/分類上限（整合在 ai_content.generate_zone）。
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Mapping, Sequence

from . import ai_content
from .candidate_pool import similarity

MAX_AGE_DAYS = 7
MAX_ENTRIES = 60

EVERGREEN_CATEGORY_ZH = {
    "科技與供應鏈", "健康與社會", "文化與生活", "金融與貿易", "能源與物價",
}

_TIME_SENSITIVE_RE = re.compile(
    r"今天|今日|昨日|昨天|明天|明日|今晚|昨晚|本週|這週|下週|稍早|剛剛|"
    r"即時|快訊|最新消息|警報|特報|警戒|收盤|盤中|開盤|"
    r"\btoday\b|\byesterday\b|\btomorrow\b|\bbreaking\b|\bjust in\b|"
    r"\bthis week\b|\btonight\b",
    re.I,
)

_TITLE_DUP_THRESHOLD = 0.8


def candidate_category_zh(candidate: Mapping[str, Any]) -> str:
    hay = f"{candidate.get('originalTitle') or ''} {candidate.get('originalSummary') or ''}"
    return ai_content._match_category(hay)[0]


def is_evergreen_candidate(candidate: Mapping[str, Any]) -> bool:
    if str(candidate.get("licenseLevel") or "") != "green":
        return False
    if candidate_category_zh(candidate) not in EVERGREEN_CATEGORY_ZH:
        return False
    text = f"{candidate.get('originalTitle') or ''} {candidate.get('originalSummary') or ''}"
    if _TIME_SENSITIVE_RE.search(text):
        return False
    return bool(candidate.get("originalUrl")) and bool(candidate.get("originalTitle"))


def make_entry(candidate: Mapping[str, Any], stored_date: str) -> dict[str, Any]:
    return {
        "stockId": f"stk-{candidate.get('candidateId')}",
        "candidate": dict(candidate),
        "categoryZh": candidate_category_zh(candidate),
        "zone": candidate.get("zone"),
        "storedDate": stored_date,
        "usedAt": "",
        "usedInEdition": "",
    }


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def purge_expired(entries: Sequence[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    today_d = _parse_date(today)
    if today_d is None:
        return list(entries)
    kept = []
    for e in entries:
        stored = _parse_date(str(e.get("storedDate") or ""))
        if stored is None or (today_d - stored).days > MAX_AGE_DAYS:
            continue
        kept.append(e)
    return kept


def deposit(entries: Sequence[dict[str, Any]],
            new_entries: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    out = list(entries)
    seen_urls = {
        str((e.get("candidate") or {}).get("originalUrl") or "").strip().lower()
        for e in out
    }
    added = 0
    for e in new_entries:
        url = str((e.get("candidate") or {}).get("originalUrl") or "").strip().lower()
        if not url or url in seen_urls:
            continue
        out.append(e)
        seen_urls.add(url)
        added += 1
    while len(out) > MAX_ENTRIES:
        unused = [e for e in out if not e.get("usedAt")]
        victim = min(unused or out, key=lambda e: str(e.get("storedDate") or ""))
        out.remove(victim)
    return out, added


def _history_url(old: Mapping[str, Any]) -> str:
    src = old.get("source") or {}
    return str(old.get("originalUrl") or old.get("url")
               or (src.get("url") if isinstance(src, dict) else "") or "").strip().lower()


def _history_titles(old: Mapping[str, Any]) -> list[str]:
    t = old.get("title")
    if isinstance(t, dict):
        return [str(t.get("zh") or ""), str(t.get("en") or "")]
    return [str(t or old.get("originalTitle") or "")]


def eligible_entries(entries: Sequence[dict[str, Any]], zone: str,
                     history: Sequence[Mapping[str, Any]],
                     today: str) -> list[dict[str, Any]]:
    """未用、未過期、與已刊不重複（同網址或標題高度相似即擋）。"""
    picked: list[dict[str, Any]] = []
    hist_urls = {_history_url(h) for h in history}
    hist_titles = [t for h in history for t in _history_titles(h) if t]
    for e in purge_expired(entries, today):
        if e.get("usedAt"):
            continue
        if str(e.get("zone") or "") != zone:
            continue
        cand = e.get("candidate") or {}
        url = str(cand.get("originalUrl") or "").strip().lower()
        if url and url in hist_urls:
            continue
        title = str(cand.get("originalTitle") or "")
        if any(similarity(title, t) >= _TITLE_DUP_THRESHOLD for t in hist_titles):
            continue
        picked.append(e)
    return picked


def mark_used(entries: Sequence[dict[str, Any]], stock_ids: Sequence[str],
              edition_id: str, used_at: str) -> list[dict[str, Any]]:
    ids = set(stock_ids)
    out = []
    for e in entries:
        e = dict(e)
        if str(e.get("stockId") or "") in ids and not e.get("usedAt"):
            e["usedAt"] = used_at
            e["usedInEdition"] = edition_id
        out.append(e)
    return out
