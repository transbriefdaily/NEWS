#!/usr/bin/env python3
"""出刊紀錄保存共用腳本（2026-12-31 設計書 v2；Phase B 抽共用）。

三支 workflow（transbrief-scheduled-news-update／transbrief-prepare
-0700／transbrief-switch-0700）的 save-records job 共用本腳本，
取代 Phase A 各 workflow 內嵌的 Python 合併邏輯：單一實作、可離線
單元測試（tests/test_save_records.py）。workflow 的 shell 只保留
git 操作（checkout／add／commit／push／rebase），合併語意全在這裡。

子命令：
  merge              把主 job artifact 帶來的紀錄／holding／日報
                     合併進乾淨工作區；壞 JSON 紀錄檔跳過不提交並
                     彙入告警清單；scheduled 模式另做發布結果回填
                     （只動本 run 的紀錄）與最小紀錄代寫（依主
                     job 啟動標記判定，見 write_minimal_record）。
  resolve-holding    rebase 衝突恰落在 holding/holding.json 時，
                     以 git stage 2／3 兩側做 union 解衝突；stage
                     讀取失敗直接以非零碼退出（不准把讀失敗當
                     空資料），由 workflow 中止 rebase。
  post-merge-holding rebase 無衝突自動合併後，對工作區的
                     holding/holding.json 補跑合併後處理（已刊
                     移除＋48 小時保留＋60 則上限）。

holding 合併規則（與 update_news.py 的暫存語意對齊）：
  * 故事鍵正規化走 redesign_rules.story_key（唯一出處，
    update_news._story_key 同源）：(sourceId.strip(), url.strip())。
  * union 去重：同鍵取 savedAt 較新者；savedAt 一律解析為 aware
    datetime 比較（不用字串比）；任一側無法解析或恰相等時保留
    先出現者，無法解析時另記告警。
  * 故事鍵 sourceId 與 URL 皆空的條目不參與去重：原樣保留、
    不受已刊移除／48h／上限處理影響，僅計數告警。
  * union 後依序套用：(a) 移除已刊故事鍵（以工作區 news.json＋
    news_archive.json 計算）；(b) savedAt 實算 48 小時保留
    （>48h 淘汰、恰 48:00 保留、無法解析保守保留）；(c) 總量
    上限 60 則（最舊的先淘汰；無法解析時間者視為最舊）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from redesign_rules import story_key as _shared_story_key

TZ_TPE = timezone(timedelta(hours=8))
HOLDING_RETENTION_HOURS = 48
HOLDING_MAX_ENTRIES = 60
MARKER_NAME = "run-marker.json"


class SaveRecordsError(RuntimeError):
    """保存腳本的致命錯誤（例如 artifact 目錄不存在＝下載失敗）。"""


# ---------------------------------------------------------------- 共用小工具
def parse_saved_at(value: Any) -> datetime | None:
    """把 savedAt 解析成 aware datetime；naive 視為台北時間；
    無法解析回傳 None。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ_TPE)
    return parsed


def story_key(story: Any) -> tuple[str, str]:
    """故事鍵正規化——委託 redesign_rules.story_key（唯一出處，
    2027-01-01 地基步收斂；與 update_news._story_key 同源）。"""
    return _shared_story_key(story)


def entry_key(entry: Any) -> tuple[str, str]:
    if not isinstance(entry, dict):
        return ("", "")
    return story_key(entry.get("story"))


def load_json_list(path: Path) -> list | None:
    """讀 JSON 陣列；讀不到或不是陣列回傳 None（不把失敗當空資料）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, list) else None


def published_story_keys(workdir: Path) -> set[tuple[str, str]]:
    """已刊故事鍵集合（算法與 update_news._published_story_keys
    對齊：news.json＋news_archive.json，sourceId 與 URL 皆有才算）。"""
    keys: set[tuple[str, str]] = set()
    for name in ("news.json", "news_archive.json"):
        path = workdir / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        payloads = data if isinstance(data, list) else [data]
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            stories = payload.get("newsList") or payload.get("stories") or []
            for story in stories:
                if not isinstance(story, dict):
                    continue
                source = (story.get("source")
                          if isinstance(story.get("source"), dict) else {})
                sid = str(story.get("sourceId")
                          or source.get("id") or "").strip()
                url = str(story.get("url")
                          or source.get("url") or "").strip()
                if sid and url:
                    keys.add((sid, url))
    return keys


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


# ---------------------------------------------------------------- holding 合併
def post_process_keyed_entries(
    entries: list[dict[str, Any]],
    *,
    published_keys: set[tuple[str, str]],
    now: datetime,
) -> list[dict[str, Any]]:
    """對有鍵條目依序套用：已刊移除 → 48h 保留 → 60 則上限。

    上限淘汰順序：savedAt 解析值升冪（無法解析視為最舊），同值時
    保持原相對順序（stable），存活者維持原順序輸出。
    """
    kept: list[dict[str, Any]] = []
    for entry in entries:
        if entry_key(entry) in published_keys:
            continue
        saved = parse_saved_at(entry.get("savedAt"))
        if saved is not None and (now - saved) > timedelta(
                hours=HOLDING_RETENTION_HOURS):
            continue
        kept.append(entry)
    if len(kept) > HOLDING_MAX_ENTRIES:
        epoch = datetime.min.replace(tzinfo=timezone.utc)
        ranked = sorted(
            range(len(kept)),
            key=lambda i: (parse_saved_at(kept[i].get("savedAt")) or epoch,
                           i))
        drop = set(ranked[: len(kept) - HOLDING_MAX_ENTRIES])
        kept = [entry for i, entry in enumerate(kept) if i not in drop]
    return kept


def merge_holding_entries(
    first: list,
    second: list,
    *,
    published_keys: set[tuple[str, str]],
    now: datetime,
    alarms: list[str],
) -> list:
    """兩份 holding 條目 union 合併（first 先出現、second 後出現）。

    同鍵取 savedAt 較新者（解析 datetime 比較）；無法比較（任一側
    解析失敗）時保留先出現者並記告警；恰相等保留先出現者。
    空鍵條目（sourceId 與 URL 皆空）不參與去重、原樣保留並計數
    告警；非 dict 條目同樣原樣保留並告警。
    """
    winners: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    extras: list[Any] = []
    for entry in list(first) + list(second):
        if not isinstance(entry, dict):
            extras.append(entry)
            continue
        key = entry_key(entry)
        if key == ("", ""):
            extras.append(entry)
            continue
        if key not in winners:
            winners[key] = entry
            order.append(key)
            continue
        current = winners[key]
        current_saved = parse_saved_at(current.get("savedAt"))
        new_saved = parse_saved_at(entry.get("savedAt"))
        if current_saved is None or new_saved is None:
            alarms.append(
                "holding 合併：故事鍵 "
                f"{key[0] or '(無 sourceId)'} 有 savedAt 無法解析，"
                "同鍵保留先出現者")
            continue
        if new_saved > current_saved:
            winners[key] = entry
    if extras:
        alarms.append(
            f"holding 合併：{len(extras)} 則條目缺 sourceId 與 URL，"
            "不參與去重、原樣保留")
    keyed = post_process_keyed_entries(
        [winners[key] for key in order],
        published_keys=published_keys, now=now)
    return keyed + extras


def merge_holding_files(
    workdir: Path,
    incoming_holding: Path,
    *,
    now: datetime,
    alarms: list[str],
) -> bool:
    """把 incoming 的 holding 合併進工作區 holding/holding.json。

    任一側壞檔：記告警、不動工作區檔案、回傳 False。
    """
    incoming_entries = load_json_list(incoming_holding)
    if incoming_entries is None:
        alarms.append("待保存的 holding/holding.json 無法解析，不提交")
        return False
    local_path = workdir / "holding" / "holding.json"
    if local_path.exists():
        local_entries = load_json_list(local_path)
        if local_entries is None:
            alarms.append("main 上的 holding/holding.json 無法解析，本次不合併")
            return False
    else:
        local_entries = []
    merged = merge_holding_entries(
        local_entries, incoming_entries,
        published_keys=published_story_keys(workdir), now=now,
        alarms=alarms)
    _write_json(local_path, merged)
    return True


# ---------------------------------------------------------------- 最小紀錄
def write_minimal_record(
    workdir: Path,
    *,
    run_id: str,
    attempt: str,
    main_result: str,
    incoming_dir: Path,
    copied_names: list[str],
    now: datetime,
    alarms: list[str],
) -> str | None:
    """主程式沒留下本 run 紀錄時，依啟動標記代寫一筆最小紀錄。

    判定（設計書 v2＋Phase B 核對結論）：
      * 本 run 紀錄已存在（檔名含 -r<run_id>-a<attempt> 且驗證
        通過）→ 不代寫。
      * 標記存在且 skipped 為真（補跑防重複略過、主程式本來就
        不該跑）→ 不代寫。
      * 標記存在、紀錄缺 → 主程式啟動了卻沒寫出紀錄：
        editionFailureCode = RECORD_WRITE_FAILED；日期與版次以
        標記內容為準（不用保存 job 的時間推斷）。
      * 標記不存在、紀錄缺 → PYTHON_NOT_STARTED；此時無標記可
        依，日期與版次只能以保存當下時間估算（已知近似）。
    """
    tag = f"-r{run_id}-a{attempt}"
    if any(tag in name for name in copied_names):
        return None
    marker: dict[str, Any] | None = None
    marker_path = incoming_dir / MARKER_NAME
    if marker_path.exists():
        try:
            parsed = json.loads(marker_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                marker = parsed
        except Exception:
            alarms.append("啟動標記 run-marker.json 無法解析，視為無標記")
    if marker is not None and marker.get("skipped"):
        print("主 job 為防重複略過（標記 skipped），不代寫最小紀錄。")
        return None
    if marker is not None:
        code = "RECORD_WRITE_FAILED"
        date_str = str(marker.get("date") or now.strftime("%Y-%m-%d"))
        slot = str(marker.get("slot") or "07:00")
        note = ("主程式已啟動（有啟動標記）但未寫出出刊紀錄，"
                "由 workflow 保存步驟代寫的最小紀錄")
    else:
        code = "PYTHON_NOT_STARTED"
        date_str = now.strftime("%Y-%m-%d")
        slot = ("07:00" if now.hour < 10
                else "12:00" if now.hour < 15 else "18:00")
        note = ("主程式未啟動（無啟動標記），無階段資料"
                "（workflow 保存步驟代寫的最小紀錄；版次以保存時間估算）")
    record = {
        "date": date_str,
        "slot": slot,
        "updatedAt": now.isoformat(timespec="seconds"),
        "published": False,
        "keptPrevious": True,
        "editionFailureCode": code,
        "publishResult": "pending" if main_result == "success" else "failed",
        "note": note,
        "runId": run_id,
        "runAttempt": attempt,
        "recordedAt": now.isoformat(timespec="seconds"),
    }
    name = f"{date_str}-{slot.replace(':', '')}-r{run_id}-a{attempt}.json"
    _write_json(workdir / "edition_records" / name, record)
    print(f"已代寫最小紀錄：{name}（{code}）")
    return name


# ---------------------------------------------------------------- merge 主流程
def merge_records(
    incoming_dir: Path,
    workdir: Path,
    *,
    run_id: str,
    attempt: str,
    main_result: str = "",
    backfill: bool = False,
    write_minimal: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """save-records job 的合併主流程（回傳執行摘要 dict）。

    incoming_dir 不存在視為 artifact 下載失敗：拋 SaveRecordsError，
    不代寫任何紀錄（由 workflow 讓保存 job 直接失敗並告警）。
    """
    if now is None:
        now = datetime.now(TZ_TPE)
    if not incoming_dir.is_dir():
        raise SaveRecordsError(
            f"待保存檔案目錄不存在（{incoming_dir}），"
            "artifact 下載應已失敗，保存 job 應直接失敗，不代寫紀錄")
    alarms: list[str] = []
    records_dir = workdir / "edition_records"
    records_dir.mkdir(parents=True, exist_ok=True)

    # 1) 紀錄檔：逐檔驗證 JSON 可解析才帶進乾淨工作區，壞檔跳過
    #    並把檔名彙入告警清單（告警清單進失敗 artifact 並觸發
    #    Issue，見 workflow 的 notify-save-alarms job）。
    copied_names: list[str] = []
    src_dir = incoming_dir / "edition_records"
    if src_dir.is_dir():
        import shutil
        for src in sorted(src_dir.glob("*.json")):
            try:
                json.loads(src.read_text(encoding="utf-8"))
            except Exception as exc:
                alarms.append(f"紀錄檔 {src.name} 無法解析（{exc}），不提交")
                continue
            shutil.copy2(src, records_dir / src.name)
            copied_names.append(src.name)

    # 2) holding：union 合併（禁止整檔覆蓋）。
    inc_holding = incoming_dir / "holding" / "holding.json"
    if inc_holding.exists():
        merge_holding_files(workdir, inc_holding, now=now, alarms=alarms)

    # 3) 試運日報：純文字，直接帶過去。
    inc_report = incoming_dir / "trial_daily_report.md"
    if inc_report.exists():
        import shutil
        shutil.copy2(inc_report, workdir / "trial_daily_report.md")

    # 4) 發布結果回填：只處理檔名含本次 -r<run_id>-a<attempt>
    #    的紀錄（且限本次從 artifact 帶入者），其餘檔案一律不動。
    backfilled: list[str] = []
    if backfill:
        tag = f"-r{run_id}-a{attempt}"
        result_value = "success" if main_result == "success" else "failed"
        for name in copied_names:
            if tag not in name:
                continue
            target = records_dir / name
            try:
                record = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(record, dict) \
                    and record.get("publishResult") == "pending":
                record["publishResult"] = result_value
                record["publishResultSource"] = "workflow-save-step"
                record["publishBackfilledAt"] = now.isoformat(
                    timespec="seconds")
                _write_json(target, record)
                backfilled.append(name)

    # 5) 最小紀錄（僅 scheduled 模式開啟）。
    minimal_written = None
    if write_minimal:
        minimal_written = write_minimal_record(
            workdir, run_id=run_id, attempt=attempt,
            main_result=main_result, incoming_dir=incoming_dir,
            copied_names=copied_names, now=now, alarms=alarms)

    return {
        "alarms": alarms,
        "copied": copied_names,
        "backfilled": backfilled,
        "minimalWritten": minimal_written,
    }


# ---------------------------------------------------------------- rebase 解衝突
def _git_show_stage(workdir: Path, stage: int, name: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f":{stage}:{name}"],
        cwd=str(workdir), capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return proc.stdout


def resolve_holding_conflict(workdir: Path) -> int:
    """rebase 衝突恰落在 holding/holding.json 時解衝突。

    stage 2（rebase 目標端）與 stage 3（被重播的保存 commit）任一
    讀不到或不是 JSON 陣列 → 回傳 2，workflow 應中止 rebase 並讓
    本次重試失敗（不准把讀失敗當空資料）。
    """
    name = "holding/holding.json"
    sides: list[list] = []
    for stage in (2, 3):
        raw = _git_show_stage(workdir, stage, name)
        if raw is None:
            print(f"::error::resolve-holding：git stage {stage} 的 "
                  f"{name} 讀取失敗，中止解衝突")
            return 2
        try:
            data = json.loads(raw)
        except Exception as exc:
            print(f"::error::resolve-holding：git stage {stage} 的 "
                  f"{name} 無法解析（{exc}），中止解衝突")
            return 2
        if not isinstance(data, list):
            print(f"::error::resolve-holding：git stage {stage} 的 "
                  f"{name} 不是陣列，中止解衝突")
            return 2
        sides.append(data)
    alarms: list[str] = []
    merged = merge_holding_entries(
        sides[0], sides[1],
        published_keys=published_story_keys(workdir),
        now=datetime.now(TZ_TPE), alarms=alarms)
    _write_json(workdir / "holding" / "holding.json", merged)
    for alarm in alarms:
        print(f"::warning::{alarm}")
    print("holding 衝突已以 union 規則合併（含已刊移除／48h／上限後處理）")
    return 0


def post_merge_holding(workdir: Path) -> int:
    """rebase 無衝突自動合併後，對工作區 holding 補跑後處理。

    檔案不存在 → 無事可做（0）。壞檔 → 印錯誤並回傳 1（讓本次
    重試失敗，不靜默吞掉）。
    """
    path = workdir / "holding" / "holding.json"
    if not path.exists():
        return 0
    entries = load_json_list(path)
    if entries is None:
        print("::error::post-merge-holding：holding/holding.json "
              "無法解析，停止後處理")
        return 1
    keyed: list[dict[str, Any]] = []
    extras: list[Any] = []
    for entry in entries:
        if isinstance(entry, dict) and entry_key(entry) != ("", ""):
            keyed.append(entry)
        else:
            extras.append(entry)
    processed = post_process_keyed_entries(
        keyed, published_keys=published_story_keys(workdir),
        now=datetime.now(TZ_TPE)) + extras
    if processed != entries:
        _write_json(path, processed)
        print("post-merge-holding：已補跑合併後處理"
              "（已刊移除／48h／60 上限）")
    return 0


# ---------------------------------------------------------------- CLI
def _bool_arg(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="出刊紀錄保存共用腳本（workflow save-records 用）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_merge = sub.add_parser("merge", help="合併 artifact 帶來的紀錄")
    p_merge.add_argument("--incoming", required=True)
    p_merge.add_argument("--workdir", default=".")
    p_merge.add_argument("--run-id", required=True)
    p_merge.add_argument("--attempt", required=True)
    p_merge.add_argument("--main-result", default="")
    p_merge.add_argument("--backfill", default="0")
    p_merge.add_argument("--minimal", default="0")
    p_merge.add_argument("--alarms-out", default="save-alarms.txt")

    p_resolve = sub.add_parser("resolve-holding", help="解 holding rebase 衝突")
    p_resolve.add_argument("--workdir", default=".")

    p_post = sub.add_parser("post-merge-holding", help="rebase 後補跑 holding 後處理")
    p_post.add_argument("--workdir", default=".")

    args = parser.parse_args(argv)
    if args.command == "resolve-holding":
        return resolve_holding_conflict(Path(args.workdir))
    if args.command == "post-merge-holding":
        return post_merge_holding(Path(args.workdir))

    try:
        summary = merge_records(
            Path(args.incoming), Path(args.workdir),
            run_id=args.run_id, attempt=args.attempt,
            main_result=args.main_result,
            backfill=_bool_arg(args.backfill),
            write_minimal=_bool_arg(args.minimal))
    except SaveRecordsError as exc:
        print(f"::error::{exc}")
        return 1
    alarms = summary["alarms"]
    for alarm in alarms:
        print(f"::warning::{alarm}")
    Path(args.alarms_out).write_text("\n".join(alarms), encoding="utf-8")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as out:
            out.write(f"alarms_present={'true' if alarms else 'false'}\n")
            out.write(f"alarms_count={len(alarms)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
