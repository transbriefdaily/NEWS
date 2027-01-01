"""共用池子層（第一層）：獨立抓料＋規則式整理＋快照產出。

站主 2026-12-28 核准的共用池子方案第一層。設計原則（合併版方案）：
- 本層完全不呼叫 Gemini，只做抓料與規則式整理。
- 每輪產一份唯讀快照（pool/snapshots/<日期>-<時段>.json），格式
  帶 schema_version，新欄位只加不改。
- 每個來源獨立成敗：一個來源被擋／逾時只跳過它自己，整輪照常
  產快照；失敗與「假成功」（HTTP 成功但空白或多日未更新）都寫進
  快照的健康報告。
- 快照出廠先過驗收門檻（總量／來源成功數／新鮮度）；不合格標
  accepted=false 並沿用上一份合格快照（latest 指標不前進）。
- 低時效來源隔輪抓（冷熱分流），略過的那輪沿用上一份快照的
  候選（標 carried_over）。
- 容量基準（站主定）：單版用量的 2 倍——來源 90、每輪候選
  400、快照 500KB 為設計上限，超過在健康報告示警。
- 「已用」狀態不寫在快照裡，另由 pool_ledger.py 的獨立帳本
  管理（租約制），快照保持不可變。

影子期：本程式只產快照與健康報告，出刊流程不讀它。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

import edition_ops
import stockpile
import update_news as un

ROOT_DIR = Path(__file__).resolve().parent
POOL_DIR = ROOT_DIR / "pool"
SNAPSHOT_DIR = POOL_DIR / "snapshots"
LATEST_PATH = POOL_DIR / "latest.json"

SCHEMA_VERSION = 1
TZ_TPE = dt.timezone(dt.timedelta(hours=8))

# 設計容量（站主 2026-12-28：單版用量 ×2，不做過頭）
DESIGN_MAX_SOURCES = 90
DESIGN_MAX_CANDIDATES = 400
DESIGN_MAX_SNAPSHOT_BYTES = 500 * 1024

# 快照驗收門檻（優化 9）：低於門檻不發佈為 latest，沿用上一份
ACCEPT_MIN_TOTAL = 40
ACCEPT_MIN_SOURCE_OK_RATIO = 0.5
ACCEPT_MAX_FRESHEST_AGE_HOURS = 36

# 假成功偵測：來源最新一則超過此小時數視為停滯
STALE_HOURS = 72

# 冷熱分流（優化 2）：低時效來源隔輪抓。只放確認低頻更新、
# 且非短 RSS 的來源；清單外一律每輪全抓（熱）。
COLD_SOURCE_IDS = {"bunka", "jp_sports"}
SLOT_ORDER = {"0700": 0, "1200": 1, "1800": 2}


def _now_tpe() -> dt.datetime:
    return dt.datetime.now(TZ_TPE)


def _parse_published(value: str) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ_TPE)
    return parsed


def _candidate_key(item: dict[str, Any]) -> str:
    """候選的穩定身分（帳本與池內去重用）：正規化後的原文網址；
    無網址才退回標題指紋。注意 edition_ops.event_fingerprint 是
    標題相似度比對用（前 12 個詞元），不是身分鍵，不能拿來當
    精確去重——去重判定一律走 duplicate_verdict（出刊端同一把
    尺：同網址擋下、標題高度相似且無新數字擋下、有新數字視為
    後續發展放行並標記）。"""
    url = str(item.get("url") or "").strip().lower().rstrip("/")
    if url:
        return f"url:{url}"
    return f"title:{edition_ops.event_fingerprint(str(item.get('title') or ''))}"


def _fetch_one(source: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """單一來源抓取＋健康紀錄；例外只回報在本來源，不外溢。"""
    started = time.monotonic()
    health: dict[str, Any] = {
        "source_id": source["id"],
        "status": "ok",
        "count": 0,
        "latency_ms": 0,
        "latest_published_at": "",
        "error": "",
    }
    try:
        items = un.fetch_source_articles(source)
    except Exception as exc:  # 單源失敗隔離（優化 1）
        health["status"] = "error"
        health["error"] = f"{type(exc).__name__}: {exc}"[:200]
        items = []
    health["latency_ms"] = int((time.monotonic() - started) * 1000)
    health["count"] = len(items)
    health["stale"] = False
    if items:
        # 最新時間要用解析後的日時比，不能拿字串比大小——各源時區
        # 偏移不同，字串 max 會挑錯。
        parsed_items = [
            (parsed, str(item.get("publishedAt") or ""))
            for item in items
            if (parsed := _parse_published(str(item.get("publishedAt") or "")))
            is not None
        ]
        if parsed_items:
            _, latest = max(parsed_items)
            health["latest_published_at"] = latest
            age_hours = (_now_tpe() - _parse_published(latest)).total_seconds() / 3600
            # 停滯是健康警示（假成功偵測），不是抓取失敗：政府來源
            # 週末本來就少發稿，status 保持 ok、另以 stale 旗標標示，
            # 不扣來源成功數。
            health["stale"] = age_hours > STALE_HOURS
    elif health["status"] == "ok":
        health["status"] = "empty"  # 假成功：HTTP 成功但零候選
    return items, health


def _load_previous_snapshot() -> dict[str, Any] | None:
    try:
        return json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def build_snapshot(slot: str, *, now: dt.datetime | None = None) -> dict[str, Any]:
    """抓一輪並整理成快照 dict（不寫檔；寫檔與驗收指標在
    publish_snapshot）。now 可注入以利測試。"""
    now = now or _now_tpe()
    previous = _load_previous_snapshot()
    previous_by_source: dict[str, list[dict[str, Any]]] = {}
    if previous:
        for cand in previous.get("candidates", []):
            previous_by_source.setdefault(str(cand.get("sourceId")), []).append(cand)

    history = un._load_history_stories(editions=6)
    slot_index = SLOT_ORDER.get(slot, 0)
    candidates: list[dict[str, Any]] = []
    health_rows: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    duplicates_blocked = 0
    history_blocked = 0

    for source in un.SOURCE_CATALOG:
        sid = source["id"]
        if sid in COLD_SOURCE_IDS and slot_index % 2 == 1:
            # 冷源隔輪：本輪不抓，沿用上一份快照的候選
            carried = [dict(c, carried_over=True)
                       for c in previous_by_source.get(sid, [])]
            candidates.extend(carried)
            health_rows.append({
                "source_id": sid, "status": "carried_over",
                "count": len(carried), "latency_ms": 0,
                "latest_published_at": max(
                    (str(c.get("publishedAt") or "") for c in carried),
                    default=""),
                "error": "",
            })
            continue
        items, health = _fetch_one(source)
        health_rows.append(health)
        for item in items:
            key = _candidate_key(item)
            if key in seen_keys:
                duplicates_blocked += 1
                continue
            verdict = edition_ops.duplicate_verdict(item, history)
            if verdict.get("duplicate"):
                history_blocked += 1
                continue
            seen_keys.add(key)
            candidates.append(dict(
                item, fingerprint=key,
                is_update=bool(verdict.get("is_update"))))

    # 單一來源預標：同區同源第 3 則起標 overflow（只標不刪，
    # 上限由消費端把關，與現行出刊規則同一把尺）
    per_source_zone: dict[tuple[str, str], int] = {}
    for cand in candidates:
        zone = "taiwan" if cand.get("sourceId") in un.TAIWAN_SOURCE_IDS else "international"
        cand["zone"] = zone
        cand["category_hint"] = cand.get("category", "")
        key = (zone, str(cand.get("sourceId")))
        per_source_zone[key] = per_source_zone.get(key, 0) + 1
        cand["overflow"] = per_source_zone[key] > 2

    # 常青庫存（併入池子層管理）：檔案不存在時如實標缺
    stockpile_entries = un._load_stockpile()
    stockpile_note = "" if stockpile_entries else "stockpile_empty_or_missing"
    inventory = [
        {
            "stock_id": entry.get("id") or entry.get("stock_id") or "",
            "title": entry.get("title", ""),
            "category": entry.get("category", ""),
            "zone": entry.get("zone", ""),
        }
        for entry in stockpile_entries
        if isinstance(entry, dict)
    ]

    taiwan = [c for c in candidates if c["zone"] == "taiwan"]
    international = [c for c in candidates if c["zone"] == "international"]
    by_category: dict[str, int] = {}
    for cand in candidates:
        by_category[cand["category_hint"]] = by_category.get(cand["category_hint"], 0) + 1
    all_categories = {s.get("category", "") for s in un.SOURCE_CATALOG}
    missing_categories = sorted(c for c in all_categories if by_category.get(c, 0) == 0)

    freshest = max((str(c.get("publishedAt") or "") for c in candidates), default="")
    sources_ok = sum(1 for h in health_rows if h["status"] in ("ok", "carried_over"))
    accepted, accept_reasons = _acceptance(
        total=len(candidates), sources_ok=sources_ok,
        sources_total=len(un.SOURCE_CATALOG), freshest=freshest, now=now)

    snapshot: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        "date": now.strftime("%Y-%m-%d"),
        "slot": slot,
        "accepted": accepted,
        "accept_reasons": accept_reasons,
        "candidates": candidates,
        "inventory": inventory,
        "health": {
            "sources": health_rows,
            "sources_ok": sources_ok,
            "sources_total": len(un.SOURCE_CATALOG),
            "duplicates_blocked": duplicates_blocked,
            "history_blocked": history_blocked,
            "stockpile_note": stockpile_note,
            "stockpile_deposit": {
                "eligible": 0, "new": 0, "dup_blocked": 0,
                "ledger_blocked": 0, "archive_blocked": 0,
                "expired_skipped": 0,
                "corrupt": False, "inventory_total": len(inventory),
                "note": "pending",
            },
            "capacity_warnings": _capacity_warnings(candidates),
        },
        "summary": {
            "total": len(candidates),
            "taiwan": len(taiwan),
            "international": len(international),
            "by_category": by_category,
            "missing_categories": missing_categories,
            "inventory_total": len(inventory),
            "freshest_published_at": freshest,
        },
    }
    return snapshot


def _acceptance(*, total: int, sources_ok: int, sources_total: int,
                freshest: str, now: dt.datetime) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if total < ACCEPT_MIN_TOTAL:
        reasons.append(f"候選總數 {total} 低於門檻 {ACCEPT_MIN_TOTAL}")
    if sources_total and sources_ok / sources_total < ACCEPT_MIN_SOURCE_OK_RATIO:
        reasons.append(
            f"來源成功 {sources_ok}/{sources_total} 低於門檻 "
            f"{ACCEPT_MIN_SOURCE_OK_RATIO:.0%}")
    parsed = _parse_published(freshest)
    if parsed is None:
        reasons.append("無任何候選時間")
    elif (now - parsed).total_seconds() / 3600 > ACCEPT_MAX_FRESHEST_AGE_HOURS:
        reasons.append(
            f"最新候選已超過 {ACCEPT_MAX_FRESHEST_AGE_HOURS} 小時未更新")
    return (not reasons), reasons


def _capacity_warnings(candidates: list[dict[str, Any]]) -> list[str]:
    warnings: list[str] = []
    if len(un.SOURCE_CATALOG) > DESIGN_MAX_SOURCES:
        warnings.append(
            f"來源數 {len(un.SOURCE_CATALOG)} 超過設計上限 {DESIGN_MAX_SOURCES}")
    if len(candidates) > DESIGN_MAX_CANDIDATES:
        warnings.append(
            f"候選 {len(candidates)} 超過設計上限 {DESIGN_MAX_CANDIDATES}")
    return warnings


def publish_snapshot(snapshot: dict[str, Any], *, keep: int = 9) -> Path:
    """寫快照檔；accepted 才推進 latest 指標；滾動保留最近 keep 份。"""
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    target = SNAPSHOT_DIR / f"{snapshot['date']}-{snapshot['slot']}.json"
    payload = json.dumps(snapshot, ensure_ascii=False, indent=1)
    if len(payload.encode("utf-8")) > DESIGN_MAX_SNAPSHOT_BYTES:
        snapshot["health"]["capacity_warnings"].append(
            f"快照大小超過設計上限 {DESIGN_MAX_SNAPSHOT_BYTES} bytes")
        payload = json.dumps(snapshot, ensure_ascii=False, indent=1)
    target.write_text(payload, encoding="utf-8")
    if snapshot["accepted"]:
        LATEST_PATH.write_text(payload, encoding="utf-8")
    files = sorted(SNAPSHOT_DIR.glob("*.json"))
    for stale in files[:-keep] if keep > 0 else files:
        stale.unlink(missing_ok=True)
    return target


def _ledger_blocked_sets(ledger_path: Path) -> tuple[set[str], set[str], str]:
    """30 天總帳「只讀」檢查（定案第 4 點）：直接讀 pool/ledger.json，
    status=published 或 reserved 的 fingerprint／URL 集合。

    嚴禁用 pool_ledger.claim()／is_available()——它們會寫檔、取租約，
    反而擋住該稿日後正常使用。

    回傳 (fingerprints, urls, 讀取狀態)；狀態分級（審查 F5）：
    "missing"＝檔案不存在（可接受，回空集合照常入庫）；"ok"＝讀到且
    結構正確；"error"＝檔案存在但讀不到／解析失敗／結構不合（異常，
    呼叫端中止本輪入庫，不再 fail-open 靜默漏擋）。
    """
    try:
        raw = ledger_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set(), set(), "missing"
    except (OSError, UnicodeDecodeError):
        return set(), set(), "error"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return set(), set(), "error"
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return set(), set(), "error"
    fingerprints: set[str] = set()
    urls: set[str] = set()
    for fp, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        if entry.get("status") not in ("published", "reserved"):
            continue
        fingerprints.add(str(fp))
        url = str(entry.get("url") or "").strip().lower().rstrip("/")
        if url:
            urls.add(url)
    return fingerprints, urls, "ok"


def _archive_url_set(archive_path: Path) -> tuple[set[str], str]:
    """全量 news_archive.json 的已刊 URL 集（定案第 4 點）。

    回傳 (urls, 讀取狀態)，分級同 _ledger_blocked_sets（審查 F5）：
    "missing"／"ok"／"error"（存在但解析失敗或根不是 list）。
    """
    try:
        raw = archive_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set(), "missing"
    except (OSError, UnicodeDecodeError):
        return set(), "error"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return set(), "error"
    if not isinstance(data, list):
        return set(), "error"
    urls: set[str] = set()
    for edition in data:
        if not isinstance(edition, dict):
            continue
        for story in (edition.get("newsList") or edition.get("stories") or []):
            if isinstance(story, dict):
                url = str(story.get("url") or story.get("sourceUrl") or "") \
                    .strip().lower().rstrip("/")
                if url:
                    urls.add(url)
    return urls, "ok"


def deposit_pass(snapshot: dict[str, Any], *,
                 stockpile_path: Path | None = None,
                 ledger_path: Path | None = None,
                 archive_path: Path | None = None,
                 ) -> dict[str, Any]:
    """常青庫存入庫（定案第 1–7、9 點）：publish_snapshot 之後、同一
    支程式內執行。只收本輪 fresh candidates（carried_over 跳過）、
    逐來源健康把關（該來源本輪 status=ok 才收）、分類用
    update_news._story_slot 實算、無 publishedAt 不收。

    去重三層：stockpile 自身 dedupe、30 天總帳只讀檢查、全量
    news_archive URL 集。壞檔／庫存 IO 錯誤／帳本或 archive 存在但
    讀不到 → 本輪中止、絕不寫檔覆蓋（審查 F5/F7）。入庫順序：先清
    既有過期條目再 deposit、deposit 後再清一次（審查 F6）；候選在
    intake 就已過期者不計 eligible、另記 expired_skipped。
    每輪結束都落盤（0 新增且檔案不存在時寫 [] 建檔）。
    回傳 health 的 stockpile_deposit 區塊。
    """
    stockpile_path = stockpile_path or un.STOCKPILE_JSON_PATH
    ledger_path = ledger_path or (POOL_DIR / "ledger.json")
    archive_path = archive_path or un.ARCHIVE_JSON_PATH
    today = str(snapshot.get("date") or "")
    stats: dict[str, Any] = {
        "eligible": 0, "new": 0, "dup_blocked": 0,
        "ledger_blocked": 0, "archive_blocked": 0,
        "expired_skipped": 0,
        "corrupt": False, "inventory_total": 0, "note": "",
    }
    now_tpe = dt.datetime.now(TZ_TPE)
    stamp = now_tpe.strftime("%Y%m%d-%H%M%S") \
        + f"-{now_tpe.microsecond // 1000:03d}"
    entries, load_status = stockpile.load_entries(stockpile_path, stamp=stamp)
    if load_status.get("corrupt"):
        # 壞檔：停＋留證（load_entries 已改名備份），本輪不入庫、
        # 不寫任何檔案覆蓋。
        stats["corrupt"] = True
        stats["note"] = f"corrupt_backup:{load_status.get('backup') or ''}"
        print(f"ERROR: 常青庫存檔損壞，本輪入庫中止（備份："
              f"{load_status.get('backup') or '改名失敗'}）", flush=True)
        return stats
    if load_status.get("io_error"):
        # 庫存檔讀取 IO 錯誤（權限等）：環境異常，比照壞檔中止，
        # 不可把「讀不到」當成「庫存是空的」繼續寫覆蓋（審查 F7）。
        stats["note"] = f"io_error:{stockpile_path}"
        print(f"ERROR: 常青庫存檔讀取失敗（IO），本輪入庫中止："
              f"{stockpile_path}", flush=True)
        return stats

    health_by_source = {
        str(h.get("source_id") or ""): str(h.get("status") or "")
        for h in snapshot.get("health", {}).get("sources", [])
        if isinstance(h, dict)
    }
    ledger_fps, ledger_urls, ledger_status = _ledger_blocked_sets(ledger_path)
    archive_urls, archive_status = _archive_url_set(archive_path)
    if ledger_status == "error" or archive_status == "error":
        # 去重來源「存在但讀不到」＝異常：中止本輪，不 fail-open
        # 靜默漏擋（審查 F5）。檔案單純不存在（missing）照常入庫。
        stats["note"] = (f"blocked_source_error:ledger={ledger_status},"
                          f"archive={archive_status}")
        stats["inventory_total"] = len(entries)
        print(f"ERROR: 去重來源讀取異常，本輪入庫中止"
              f"（ledger={ledger_status}, archive={archive_status}）",
              flush=True)
        return stats

    # 先清既有過期條目再入庫：過期稿先釋放上限空間，新稿才不會被
    # 死稿誤擠（審查 F6）；deposit 後新進條目再清一次（intake 已擋
    # 過期候選，此為雙保險）。
    entries = stockpile.purge_expired(entries, today)

    new_entries: list[dict[str, Any]] = []
    for cand in snapshot.get("candidates", []):
        if not isinstance(cand, dict) or cand.get("carried_over"):
            continue  # 沿用稿保存期由 publishedAt 錨點處理，不重複入庫
        sid = str(cand.get("sourceId") or "")
        if health_by_source.get(sid) != "ok":
            continue  # 逐來源把關：本輪沒抓成功的來源不收
        if not str(cand.get("publishedAt") or "").strip():
            continue  # 無 publishedAt 不收（保存期錨點缺失）
        category_key = un._story_slot(cand, {})
        if not stockpile.is_evergreen(
                cand, category_key, un.license_tier(sid)):
            continue
        # intake 就已過期（publishedAt 超過保存期）：不算合格入庫
        # 候選，另記 expired_skipped，不進 new_entries（審查 F6）。
        pub_d = stockpile._parse_date(str(cand.get("publishedAt") or ""))
        today_d = stockpile._parse_date(today)
        if pub_d is not None and today_d is not None \
                and (today_d - pub_d).days > stockpile.MAX_AGE_DAYS:
            stats["expired_skipped"] += 1
            continue
        stats["eligible"] += 1
        fingerprint = str(cand.get("fingerprint") or "") or _candidate_key(cand)
        url_key = str(cand.get("url") or "").strip().lower().rstrip("/")
        if fingerprint in ledger_fps or (url_key and url_key in ledger_urls):
            stats["ledger_blocked"] += 1
            continue
        if url_key and url_key in archive_urls:
            stats["archive_blocked"] += 1
            continue
        lic_text, lic_url = un.source_license(cand)
        entry_src = dict(cand)
        entry_src["_license"] = {"text": lic_text, "url": lic_url}
        zone = str(cand.get("zone") or (
            "taiwan" if sid in un.TAIWAN_SOURCE_IDS else "international"))
        new_entries.append(stockpile.make_entry(
            entry_src, category_key, zone, today))

    merged, added = stockpile.deposit(entries, new_entries)
    stats["new"] = added
    # added 是 deposit 的「實際插入計數」（逐筆 append 時累加，非長度
    # 差），故 eligible − ledger − archive − added ＝被 stockpile 自身
    # dedupe 擋下的筆數（審查 R5 核實）；max(0, …) 為防禦，避免口徑
    # 異常時出現負數污染觀測。
    stats["dup_blocked"] = max(
        0, stats["eligible"] - stats["ledger_blocked"]
        - stats["archive_blocked"] - added)
    merged = stockpile.purge_expired(merged, today)
    stats["inventory_total"] = len(merged)
    # 每輪落盤：0 新增且檔案不存在也要寫出（至少 []），讓 workflow
    # 的 git add 永遠找得到檔案（壞檔中止已在上方 return，不到這裡）。
    tmp = stockpile_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(stockpile_path)
    return stats


def _atomic_write_text(path: Path, payload: str) -> None:
    """同目錄暫存檔＋replace 原子寫入（審查 F10）：寫一半被中斷時
    原檔不會留下半截內容。"""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(path)


def _persist_snapshot_file(snapshot: dict[str, Any], path: Path) -> None:
    """deposit 後把含 stockpile_deposit 區塊的快照內容回寫原檔
    （accepted 時 latest 一併回寫）；不做滾動清理（publish_snapshot
    已做過）。"""
    payload = json.dumps(snapshot, ensure_ascii=False, indent=1)
    _atomic_write_text(path, payload)
    if snapshot.get("accepted"):
        _atomic_write_text(LATEST_PATH, payload)


def _run_deposit_isolated(snapshot: dict[str, Any]) -> dict[str, Any]:
    """deposit_pass 的例外隔離包裝（審查 F2）：入庫是附屬功能，
    任何未預期例外都不能拖垮整輪快照——記 note=error:<類型> 後
    照常回傳統計區塊，快照流程繼續。"""
    try:
        return deposit_pass(snapshot)
    except Exception as exc:  # 入庫失敗不擋快照（附屬功能隔離）
        print(f"ERROR: 常青庫存入庫未預期失敗（不影響快照）：{exc!r}",
              flush=True)
        return {
            "eligible": 0, "new": 0, "dup_blocked": 0,
            "ledger_blocked": 0, "archive_blocked": 0,
            "expired_skipped": 0,
            "corrupt": False, "inventory_total": 0,
            "note": f"error:{type(exc).__name__}",
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="共用池子層：抓料＋快照")
    parser.add_argument("--slot", required=True, choices=sorted(SLOT_ORDER))
    args = parser.parse_args(argv)
    snapshot = build_snapshot(args.slot)
    path = publish_snapshot(snapshot)
    # 入庫改到池子層（定案第 1 點）：快照寫完後同一支程式內入庫，
    # 結果寫回快照 health 區塊並回寫檔案（第 9 點觀測）。入庫經
    # 例外隔離包裝：入庫崩潰不拖垮整輪快照（審查 F2）。
    deposit_stats = _run_deposit_isolated(snapshot)
    snapshot["health"]["stockpile_deposit"] = deposit_stats
    _persist_snapshot_file(snapshot, path)
    summary = snapshot["summary"]
    print(
        f"POOL slot={args.slot} total={summary['total']} "
        f"taiwan={summary['taiwan']} international={summary['international']} "
        f"sources_ok={snapshot['health']['sources_ok']}/"
        f"{snapshot['health']['sources_total']} "
        f"accepted={snapshot['accepted']} -> {path}")
    if not snapshot["accepted"]:
        print(f"POOL 沿用上一份合格快照，原因：{'；'.join(snapshot['accept_reasons'])}")
    print(
        f"STOCKPILE eligible={deposit_stats['eligible']} "
        f"new={deposit_stats['new']} dup={deposit_stats['dup_blocked']} "
        f"ledger={deposit_stats['ledger_blocked']} "
        f"archive={deposit_stats['archive_blocked']} "
        f"expired={deposit_stats.get('expired_skipped', 0)} "
        f"corrupt={deposit_stats['corrupt']} "
        f"total={deposit_stats['inventory_total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
