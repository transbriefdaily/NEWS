"""共用池子・獨立發布帳本＋租約制（合併版方案優化 3）。

快照保持唯讀不可變；「已用」狀態放這份獨立帳本，保留 30 天，
不隨快照滾動刪除消失。領稿用租約：領走後 2 小時沒發布成功就
自動釋放，避免「標了已用、版卻沒出成」把稿吃掉；只有真的發布
成功才標 published；重跑同一版不會重發（published 直接擋下）。
寫入用排隊鎖（lockfile），避免兩個 workflow 同時寫打架。

本模組在池子層階段先建好並種入近 14 天已刊紀錄（新舊混跑期
防重複出稿）；領用流程由寫稿層接管時啟用。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import edition_ops
import update_news as un

ROOT_DIR = Path(__file__).resolve().parent
LEDGER_PATH = ROOT_DIR / "pool" / "ledger.json"
LOCK_PATH = ROOT_DIR / "pool" / "ledger.lock"

TZ_TPE = dt.timezone(dt.timedelta(hours=8))
LEASE_HOURS = 2
RETENTION_DAYS = 30
SEED_DAYS = 14


def _now() -> dt.datetime:
    return dt.datetime.now(TZ_TPE)


@contextmanager
def _locked(timeout_seconds: float = 30.0) -> Iterator[None]:
    """排隊鎖：以 O_EXCL 建 lockfile，逾時放棄並報錯，不硬搶。"""
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_seconds
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.monotonic() > deadline:
                raise TimeoutError("pool ledger lock timeout")
            time.sleep(0.2)
    try:
        yield
    finally:
        os.close(fd)
        LOCK_PATH.unlink(missing_ok=True)


def _load() -> dict[str, Any]:
    try:
        data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("entries", {})
    return data


def _save(data: dict[str, Any]) -> None:
    tmp = LEDGER_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(LEDGER_PATH)


def _prune(data: dict[str, Any], now: dt.datetime) -> None:
    cutoff = now - dt.timedelta(days=RETENTION_DAYS)
    entries = data["entries"]
    for fp in list(entries):
        stamp = entries[fp].get("published_at") or entries[fp].get("leased_at") or ""
        try:
            when = dt.datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=TZ_TPE)
        if when < cutoff:
            del entries[fp]


def release_expired(data: dict[str, Any], now: dt.datetime) -> int:
    """租約逾時（2 小時）未發布者自動釋放，回傳釋放筆數。"""
    released = 0
    for entry in data["entries"].values():
        if entry.get("status") != "reserved":
            continue
        try:
            leased_at = dt.datetime.fromisoformat(str(entry.get("leased_at")))
        except ValueError:
            continue
        if leased_at.tzinfo is None:
            leased_at = leased_at.replace(tzinfo=TZ_TPE)
        if (now - leased_at).total_seconds() > LEASE_HOURS * 3600:
            entry["status"] = "released"
            released += 1
    return released


def claim(fingerprint: str, edition_id: str, *,
          title: str = "", url: str = "") -> bool:
    """領稿：published 或他人有效租約 → False；否則登記租約。"""
    now = _now()
    with _locked():
        data = _load()
        release_expired(data, now)
        entry = data["entries"].get(fingerprint)
        if entry and entry.get("status") == "published":
            _save(data)
            return False
        if entry and entry.get("status") == "reserved" \
                and entry.get("edition_id") != edition_id:
            _save(data)
            return False
        data["entries"][fingerprint] = {
            "status": "reserved",
            "edition_id": edition_id,
            "leased_at": now.isoformat(),
            "published_at": "",
            "title": title,
            "url": url,
        }
        _prune(data, now)
        _save(data)
        return True


def mark_published(fingerprint: str, edition_id: str) -> bool:
    """發布成功才呼叫：標 published。已被他人發布 → False。"""
    now = _now()
    with _locked():
        data = _load()
        entry = data["entries"].get(fingerprint)
        if entry and entry.get("status") == "published" \
                and entry.get("edition_id") != edition_id:
            return False
        if entry is None:
            entry = {"title": "", "url": "", "leased_at": ""}
            data["entries"][fingerprint] = entry
        entry.update({
            "status": "published",
            "edition_id": edition_id,
            "published_at": now.isoformat(),
        })
        _prune(data, now)
        _save(data)
        return True


def is_available(fingerprint: str) -> bool:
    now = _now()
    with _locked():
        data = _load()
        release_expired(data, now)
        _save(data)
        entry = data["entries"].get(fingerprint)
        return entry is None or entry.get("status") == "released"


def seed_from_archive(days: int = SEED_DAYS) -> int:
    """接管前匯入：近 days 天已刊故事全標 published，防新舊混跑
    期重複出稿。回傳種入筆數。"""
    try:
        archive = json.loads(un.ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    if not isinstance(archive, list):
        return 0
    now = _now()
    cutoff = (now - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    seeded = 0
    with _locked():
        data = _load()
        for edition in archive:
            if not isinstance(edition, dict):
                continue
            date_str = str(edition.get("date") or edition.get("editionDate") or "")
            if date_str and date_str < cutoff:
                continue
            edition_id = str(edition.get("edition_id") or date_str)
            for story in (edition.get("newsList") or edition.get("stories") or []):
                if not isinstance(story, dict):
                    continue
                title = story.get("title")
                if isinstance(title, dict):
                    title = title.get("zh") or title.get("en") or ""
                url = story.get("sourceUrl") or story.get("url") or ""
                if not title:
                    continue
                fp = edition_ops.event_fingerprint(str(title), str(url))
                if fp in data["entries"]:
                    continue
                data["entries"][fp] = {
                    "status": "published",
                    "edition_id": edition_id,
                    "leased_at": "",
                    "published_at": now.isoformat(),
                    "title": str(title),
                    "url": str(url),
                    "seeded": True,
                }
                seeded += 1
        _prune(data, now)
        _save(data)
    return seeded
