"""Claude 建議防護（2026-12-25 站主批准）：純函式、免費、穩定優先。"""
from __future__ import annotations
import hashlib, os, re
from pathlib import Path
from typing import Any

# 門檻分開：網站每區目標7則、最低4則重點版（2026-12-26 彈性門檻），低於4則保留舊版、不拿舊稿湊數；短片低於6分不收不湊數。
WEBSITE_REQUIRED = {"taiwan": 7, "international": 7}
WEBSITE_MIN = {"taiwan": 4, "international": 4}
SHORTS_MIN_SCORE = 6
# 排程避整點：抓取提前、補跑錯開；版次編號防重複出刊。
SCHEDULE_SLOTS = [
    {"slot": "07:00", "fetch": "06:13", "retry": ["07:17", "07:47"]},
    {"slot": "12:00", "fetch": "11:13", "retry": ["12:17", "12:47"]},
    {"slot": "18:00", "fetch": "17:13", "retry": ["18:17", "18:47"]},
]
YOUTUBE_SPOKEN_BRAND = "譯界簡報 TransBrief"
YOUTUBE_CHANNEL_URL = "https://www.youtube.com/@TransBriefDaily"

def edition_id(date: str, slot: str) -> str:
    return f"{date}-{slot.replace(':','')}"

def already_published(date: str, slot: str, published_ids) -> bool:
    """補跑防重複：同版次編號已發布就不再出刊/貼文。"""
    return edition_id(date, slot) in set(published_ids or [])

def distribution_flags(stories) -> dict[str, Any]:
    """降級版不自動發社群、不做影片。"""
    degraded = any(s.get("degraded") or s.get("_degraded") for s in stories or [])
    return {"degraded": degraded, "socialAutoPost": not degraded,
            "shortsAutoMake": not degraded,
            "reason": "降級版不自動發社群不做影片" if degraded else ""}

_NUM = re.compile(r"\d[\d,.]*%?")
_DATE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}日")

def fact_check_numbers_dates(summary: str, source_text: str) -> list[str]:
    """摘要數字/日期必須在原文找得到，找不到回報（防捏造）。"""
    src = str(source_text or "").replace(",", "")
    errors = []
    for token in _DATE.findall(str(summary or "")):
        if token.replace(",", "") not in src and token.replace("-", "/") not in src:
            errors.append(f"日期原文找不到：{token}")
    for token in _NUM.findall(_DATE.sub("", str(summary or ""))):
        core = token.rstrip("%").replace(",", "").rstrip(".")
        if core and core not in src:
            errors.append(f"數字原文找不到：{token}")
    return errors

def alert_payload(kind: str, detail: str, edition: str = "") -> dict[str, Any]:
    """異常通知（沒出刊/降級/抓取太少）：產生通知內容供手機推播管道。"""
    titles = {"no_edition": "TransBrief 沒出刊", "degraded": "TransBrief 降級出刊",
              "low_pool": "TransBrief 來源抓取太少", "quota": "TransBrief 額度異常"}
    return {"kind": kind, "title": titles.get(kind, "TransBrief 異常"),
            "body": detail, "editionId": edition, "notifyOwner": True}

def kill_switch_on(root: str | Path = ".") -> bool:
    """一鍵停發：環境變數 TRANSBRIEF_STOP=1 或 repo 根目錄 STOP_PUBLISH 檔。"""
    if os.environ.get("TRANSBRIEF_STOP") == "1":
        return True
    return (Path(root) / "STOP_PUBLISH").exists()

def quota_record(calls: int, e429: int, e503: int, retry_cap: int = 2) -> dict[str, Any]:
    return {"geminiCalls": int(calls), "errors429": int(e429), "errors503": int(e503),
            "retryCapPerStory": retry_cap, "paidRisk": False}

def shorts_eligible(score: float) -> bool:
    return float(score) >= SHORTS_MIN_SCORE

def youtube_script_line() -> str:
    """Shorts 連結不能點：畫面/旁白直接講品牌，說明放頻道連結。"""
    return f"更多新聞搜尋{YOUTUBE_SPOKEN_BRAND}，頻道 {YOUTUBE_CHANNEL_URL}"
