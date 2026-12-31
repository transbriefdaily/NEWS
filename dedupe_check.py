#!/usr/bin/env python3
"""排程出刊防重複檢查（冪等檢查），供 scheduled workflow 呼叫。

背景：2026-12-31 中午版被生成兩次——手動補觸發先生成、GitHub
排程主時段 run 遲到啟動又生成覆寫，Gemini 呼叫付了兩倍。當時
workflow 內的防重步驟只認「補跑 cron」且只在 schedule 事件執行：
主時段 cron 不在對照表（cutoff 為 None→永遠不跳過），手動觸發
（workflow_dispatch）則整個步驟不跑。本腳本把檢查抽出 workflow
heredoc（比照 save_records.py 的共用腳本模式），擴及三個入口：

  1. 主時段排程（main cron）：一樣查 updatedAt ≥ 本時段抓取時刻。
  2. 補跑排程（retry cron）：行為與舊版 heredoc 完全等價（同對照
     表、同 cutoff、同比較、同 fail-open）。
  3. 手動觸發（workflow_dispatch）：以觸發當下台北時間推定目標
     時段——當日最近一個已屆抓取時刻的時段；當日尚無時段屆期
     時，目標為前一日最後時段。另有 force 後門（預設 false）：
     僅手動觸發有效——force=true 跳過檢查照常執行，供刻意重跑；
     排程事件即使收到 force 也忽略並照常檢查（程式層隔離，不只
     靠 workflow 傳參把關）。

判定本體（與舊版相同）：讀 checkout 的 news.json 的 updatedAt，
≥ 目標時段的抓取時刻（台北該日 fetch_hour:13）→ skip。
讀不到/解析失敗 → 照常執行（fail-open），檢查本身永不擋出刊。

介面（與舊步驟相同）：把 skip=true/false 附加寫入 GITHUB_OUTPUT
指向的檔案；workflow 後續步驟以 steps.dedupe.outputs.skip 守門。

cron 分類（自 workflow on.schedule 清單逐一換算，cron 為 UTC、
台北 = UTC+8；抓取時刻一律為台北時間該時 13 分）：
  主時段 "13 3 * * *"  = 台北 11:13（12:00 版抓取）
  主時段 "13 9 * * *"  = 台北 17:13（18:00 版抓取）
  補跑   "17 4 * * *"  = 台北 12:17 → 抓取時刻 11:13
  補跑   "47 4 * * *"  = 台北 12:47 → 抓取時刻 11:13
  補跑   "17 10 * * *" = 台北 18:17 → 抓取時刻 17:13
  補跑   "47 10 * * *" = 台北 18:47 → 抓取時刻 17:13
舊對照表另有 "17 23 * * *"/"47 23 * * *"（→06:13）兩條歷史條目：
不在現行 on.schedule 清單、不會觸發，保留於補跑表以維持與舊版
行為完全等價（晨版自改走備稿/切換 staged 流程後不再經本
workflow 抓取）。這兩條僅維持舊版相容，不代表可重新啟用晨版排程。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TAIPEI = timezone(timedelta(hours=8))
FETCH_MINUTE = 13

# cron (UTC) -> 本版抓取時刻的台北小時（抓取為該時 13 分）。
MAIN_CRON_FETCH_HOUR: dict[str, int] = {
    "13 3 * * *": 11,
    "13 9 * * *": 17,
}
RETRY_CRON_FETCH_HOUR: dict[str, int] = {
    "17 4 * * *": 11,
    "47 4 * * *": 11,
    "17 10 * * *": 17,
    "47 10 * * *": 17,
    # 歷史條目（不在 on.schedule、不會觸發；保留維持舊版等價；
    # 僅維持舊版相容，不代表可重新啟用晨版排程）
    "17 23 * * *": 6,
    "47 23 * * *": 6,
}
# 本 workflow 的抓取時段（台北小時），供手動觸發推定目標時段。
FETCH_HOURS: list[int] = sorted(set(MAIN_CRON_FETCH_HOUR.values()))


def _as_taipei(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TAIPEI)
    return dt.astimezone(TAIPEI)


def schedule_cutoff(cron: str, now: datetime) -> tuple[datetime | None, str]:
    """排程事件的抓取時刻 cutoff 與來源標籤；cron 不在表內回 None。

    僅主時段：run 跨日遲到啟動（例如 17:13 班拖到隔天 00:10）時，
    以執行當日套出的 cutoff 會落在未來、把昨日已出刊誤判成未出刊
    而重複生成；故 cutoff 若 > now 減一天，取最近一次已屆的抓取
    時刻（正常準時情境 cutoff 本就 ≤ now，與舊行為完全一致）。
    補跑路徑不套此調整，維持與舊版逐字等價。"""
    if cron in MAIN_CRON_FETCH_HOUR:
        hour, label = MAIN_CRON_FETCH_HOUR[cron], "主時段排程"
        is_main = True
    elif cron in RETRY_CRON_FETCH_HOUR:
        hour, label = RETRY_CRON_FETCH_HOUR[cron], "補跑排程"
        is_main = False
    else:
        return None, ""
    cutoff = now.replace(hour=hour, minute=FETCH_MINUTE, second=0,
                         microsecond=0)
    if is_main and cutoff > now:
        cutoff -= timedelta(days=1)
    return cutoff, label


def dispatch_target_cutoff(now: datetime) -> datetime:
    """手動觸發的目標時段抓取時刻：當日最近一個已屆的抓取時刻；
    當日尚無時段屆期 → 前一日最後一個抓取時刻。"""
    candidates = [
        now.replace(hour=h, minute=FETCH_MINUTE, second=0, microsecond=0)
        for h in FETCH_HOURS
    ]
    reached = [c for c in candidates if c <= now]
    if reached:
        return max(reached)
    yesterday = now - timedelta(days=1)
    return yesterday.replace(hour=max(FETCH_HOURS), minute=FETCH_MINUTE,
                             second=0, microsecond=0)


def read_updated_at(news_json_path: Path) -> datetime:
    """讀 news.json 的 updatedAt（naive 視為台北時間）；失敗丟例外。"""
    with open(news_json_path, encoding="utf-8") as fh:
        raw = json.load(fh)["updatedAt"]
    if isinstance(raw, str) and raw.strip().endswith("Z"):
        # fromisoformat 在 Python 3.11 前不認 "Z" 字尾，先正規化為
        # +00:00；語意不變（同一時刻）。
        raw = raw.strip()[:-1] + "+00:00"
    updated = datetime.fromisoformat(raw)
    return _as_taipei(updated)


def decide_skip(*, event_name: str, schedule_cron: str, force: bool,
                now: datetime,
                updated_at: datetime | None) -> tuple[bool, str]:
    """回傳 (skip, 說明訊息)。updated_at 為 None 代表讀取失敗。"""
    now = _as_taipei(now)
    if force and event_name == "workflow_dispatch":
        return False, "force=true 人工放行：跳過防重複檢查，照常執行。"
    if force and event_name == "schedule":
        # 程式層隔離：force 後門只開給手動觸發；排程事件誤帶 force
        # 時印警告並照常檢查，不因傳參錯誤喪失防重。
        print("警告：force 僅供手動觸發（workflow_dispatch）使用，"
              "排程事件忽略 force，照常執行防重複檢查。")
    if event_name == "schedule":
        cutoff, label = schedule_cutoff(schedule_cron, now)
        if cutoff is None:
            return False, (f"排程 cron「{schedule_cron}」不在防重對照表，"
                           "照常執行。")
    elif event_name == "workflow_dispatch":
        cutoff, label = dispatch_target_cutoff(now), "手動觸發"
    else:
        return False, f"未預期的觸發事件「{event_name}」，照常執行。"
    if updated_at is None:
        return False, "無法讀取 news.json updatedAt，照常執行。"
    if updated_at >= cutoff:
        return True, (f"[{label}] 本版已於 {updated_at.isoformat()} 更新"
                      f"（抓取時刻 {cutoff.isoformat()}），略過，避免重複。")
    return False, (f"[{label}] 本版尚未更新（上次 {updated_at.isoformat()}，"
                   f"抓取時刻 {cutoff.isoformat()}），照常執行。")


def _parse_bool(text: str) -> bool:
    return str(text).strip().lower() in {"1", "true", "yes", "y", "on"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="排程出刊防重複檢查")
    parser.add_argument("--event", required=True,
                        help="觸發事件（schedule / workflow_dispatch）")
    parser.add_argument("--schedule", default="",
                        help="schedule 事件的 cron 字串（github.event.schedule）")
    parser.add_argument("--force", default="false",
                        help="true 時跳過檢查照常執行（人工後門）")
    parser.add_argument("--now", default="",
                        help="判定當下時間（ISO 格式，預設現在台北時間；測試用）")
    parser.add_argument("--news-json", default="news.json",
                        help="news.json 路徑（預設 ./news.json）")
    parser.add_argument("--github-output", default="",
                        help="GITHUB_OUTPUT 檔案路徑（預設讀同名環境變數）")
    args = parser.parse_args(argv)

    if args.now:
        now = _as_taipei(datetime.fromisoformat(args.now))
    else:
        now = datetime.now(TAIPEI)

    try:
        updated_at: datetime | None = read_updated_at(Path(args.news_json))
    except Exception as exc:  # fail-open：讀不到就照常執行（與舊版相同）
        updated_at = None
        read_error = str(exc)
    else:
        read_error = ""

    skip, message = decide_skip(
        event_name=args.event,
        schedule_cron=args.schedule,
        force=_parse_bool(args.force),
        now=now,
        updated_at=updated_at,
    )
    if updated_at is None and read_error and "無法讀取" in message:
        message = f"{message}（讀取錯誤：{read_error}）"
    print(message)

    skip_text = "true" if skip else "false"
    output_path = args.github_output or os.environ.get("GITHUB_OUTPUT", "")
    if output_path:
        try:
            with open(output_path, "a", encoding="utf-8") as out:
                out.write(f"skip={skip_text}\n")
        except Exception as exc:  # fail-open：寫入失敗永不擋出刊
            print(f"警告：寫入 GITHUB_OUTPUT 失敗（{exc}），"
                  "下游無 skip 輸出將照常執行。")
    print(f"skip={skip_text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
