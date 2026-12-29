"""共用池子・寫稿層消費端（第 2 層第一步）：讀快照供稿。

站主 2026-12-29 核准：正式版 12:00 版的候選供給改吃池子快照。
本模組只做兩件事：

- pick_snapshot(now)：從 pool/snapshots/ 挑一份合格快照——必須
  accepted=True、generated_at 距版次時間 ≤36 小時（與池子層驗收
  門檻 ACCEPT_MAX_FRESHEST_AGE_HOURS 同一把尺），多份合格取
  generated_at 最新的一份。壞 JSON、缺欄位、未 accepted、過期
  一律跳過並計入原因字串；任何錯誤都回 (None, reason)，不 raise。
- to_candidates(snapshot)：把快照 candidates 轉成現行抓料路徑
  （collect_diverse_articles）產出的候選 dict 形狀，並以
  pool_ledger.is_available() 濾掉已被領用／已發布的候選。
  fingerprint 沿用快照內既有的欄位（pool_fetch._candidate_key
  的定義：正規化網址為主鍵）；快照缺 fingerprint 時以同一函式
  補算，不自創算法。

本模組不呼叫 Gemini、不抓網路；出任何問題都由呼叫端退回現行
抓料路徑，三版必出優先。
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pool_fetch
import pool_ledger

ROOT_DIR = Path(__file__).resolve().parent
SNAPSHOT_DIR = ROOT_DIR / "pool" / "snapshots"

TZ_TPE = dt.timezone(dt.timedelta(hours=8))

# 快照新鮮度上限（小時）：與 pool_fetch 的驗收門檻同一把尺。
MAX_SNAPSHOT_AGE_HOURS = 36
# 時鐘誤差容忍：generated_at 略晚於版次時間（同機時鐘）視為異常。
MAX_FUTURE_SKEW_SECONDS = 3600


def _parse_generated_at(value: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ_TPE)
    return parsed


def pick_snapshot(
    now: dt.datetime,
    *,
    snapshot_dir: Path | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """挑一份合格快照。回 (snapshot, "") 或 (None, reason)，不 raise。"""
    try:
        directory = snapshot_dir or SNAPSHOT_DIR
        try:
            files = sorted(directory.glob("*.json"))
        except OSError as exc:
            return None, f"快照目錄讀取失敗：{exc}"
        if not files:
            return None, "快照目錄是空的"
        best: dict[str, Any] | None = None
        best_at: dt.datetime | None = None
        rejected = {"broken": 0, "not_accepted": 0, "stale": 0, "invalid": 0}
        for path in files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                rejected["broken"] += 1
                continue
            if not isinstance(data, dict):
                rejected["broken"] += 1
                continue
            if data.get("accepted") is not True:
                rejected["not_accepted"] += 1
                continue
            generated_at = _parse_generated_at(data.get("generated_at"))
            candidates = data.get("candidates")
            if generated_at is None or not isinstance(candidates, list) \
                    or not data.get("date") or not data.get("slot"):
                rejected["invalid"] += 1
                continue
            age_seconds = (now - generated_at).total_seconds()
            if age_seconds > MAX_SNAPSHOT_AGE_HOURS * 3600 \
                    or age_seconds < -MAX_FUTURE_SKEW_SECONDS:
                rejected["stale"] += 1
                continue
            if best_at is None or generated_at > best_at:
                best, best_at = data, generated_at
        if best is None:
            parts = [f"共 {len(files)} 份"]
            if rejected["not_accepted"]:
                parts.append(f"未通過驗收 {rejected['not_accepted']} 份")
            if rejected["stale"]:
                parts.append(f"超過 {MAX_SNAPSHOT_AGE_HOURS} 小時 {rejected['stale']} 份")
            if rejected["broken"]:
                parts.append(f"檔案損壞 {rejected['broken']} 份")
            if rejected["invalid"]:
                parts.append(f"欄位不全 {rejected['invalid']} 份")
            return None, "無合格快照（" + "、".join(parts) + "）"
        return best, ""
    except Exception as exc:  # 池子路徑不得讓版次失敗
        return None, f"挑選快照時發生例外：{type(exc).__name__}: {exc}"


def _fingerprint(candidate: dict[str, Any]) -> str:
    """候選身分鍵：優先用快照既有 fingerprint 欄位（pool_fetch
    ._candidate_key 寫入）；缺欄位才以同一函式補算。"""
    fp = str(candidate.get("fingerprint") or "").strip()
    if fp:
        return fp
    return pool_fetch._candidate_key(candidate)


def to_candidates(
    snapshot: dict[str, Any],
) -> tuple[list[dict[str, Any]] | None, int, str]:
    """快照 candidates → 現行候選形狀。

    回 (candidates, filtered_count, "")；失敗回 (None, 0, reason)。
    filtered_count = 被帳本濾掉（已領用／已發布）＋形狀不全無法
    轉換的則數。轉換後逐則補上循序 sourceIndex（與現行抓料路徑
    相同語意），並保留 fingerprint 供 claim／mark_published 使用。
    不 raise。
    """
    try:
        raw_candidates = snapshot.get("candidates")
        if not isinstance(raw_candidates, list):
            return None, 0, "快照 candidates 欄位不是清單"
        converted: list[dict[str, Any]] = []
        filtered = 0
        for raw in raw_candidates:
            if not isinstance(raw, dict):
                filtered += 1
                continue
            source_id = str(raw.get("sourceId") or "").strip()
            title = str(raw.get("title") or "").strip()
            url = str(raw.get("url") or "").strip()
            if not source_id or not title or not url:
                filtered += 1
                continue
            fingerprint = _fingerprint(raw)
            try:
                available = pool_ledger.is_available(fingerprint)
            except Exception:
                # 帳本讀不到時保守視為不可用：寧可少供稿，
                # 不要重複出稿；呼叫端仍可退回現行抓料。
                available = False
            if not available:
                filtered += 1
                continue
            entry: dict[str, Any] = {
                "sourceId": source_id,
                "sourceName": str(raw.get("sourceName") or ""),
                "category": str(raw.get("category") or ""),
                "region": str(raw.get("region") or ""),
                "continentHint": str(raw.get("continentHint") or ""),
                "title": title,
                "url": url,
                "description": str(raw.get("description") or ""),
                "author": str(raw.get("author") or ""),
                "publishedAt": str(raw.get("publishedAt") or ""),
                "sourceIndex": len(converted),
                "fingerprint": fingerprint,
            }
            if raw.get("is_update"):
                # 對應現行路徑的 eventUpdate 標記（eventUpdateNote
                # 需比對到的已刊標題，快照未存此欄位，不重建）。
                entry["eventUpdate"] = True
            converted.append(entry)
        return converted, filtered, ""
    except Exception as exc:  # 池子路徑不得讓版次失敗
        return None, 0, f"快照轉換時發生例外：{type(exc).__name__}: {exc}"
