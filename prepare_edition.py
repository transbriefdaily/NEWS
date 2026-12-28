#!/usr/bin/env python3
"""預排發布「準備模式」驅動程式（2026-12-27 第一階段：07:00 版）。

作法：把現行出刊程式（update_news.py）在一座暫存區裡跑一遍——輸入是
正式版的 news_archive.json／stockpile.json，產出透過環境變數
TRANSBRIEF_DATA_DIR 寫進暫存目錄，正式版檔案完全不碰。產出通過
validate_news 驗證後，資料檔連同 manifest.json 一起收進 repo 的
pending/ 待發區，等切換程式（switch_edition.py）在排定時間換上線。

沿用現行全部品質規則：選稿、發布閘門、降級、來源／分類上限、跨版
去重都由 update_news.py 原原本本執行，本程式只負責「在哪裡產生、
產生後放哪裡」，不改任何選稿邏輯。

防重複：pending 已有本版成品（manifest 版次相符、逐檔雜湊相符、
news.json 驗證通過）時直接略過回傳 0——05:43／06:13 補跑靠這條。

隔離作法規格（寫死，第二輪技術審查必改 5）：準備一律在暫存區
（tempfile.mkdtemp）跑完整出刊流程——正式版的 news_archive.json／
stockpile.json 先複製進暫存區當輸入，update_news.py 以
TRANSBRIEF_DATA_DIR 指向暫存區執行，產出驗證通過後只把資料檔收進
pending/ 提交；準備過程對 repo 根目錄零變更（不寫根目錄任何檔案）。

pending 槽位規則（寫死，必改 6）：pending 只有一個槽位。準備只准
覆蓋三種狀態的 pending——(a) 與自己同版次（同日同 slot，重試）、
(b) 已過期（editionDate 早於今天）、(c) 已切換完成未清（根目錄各
資料檔雜湊與 pending 成品雜湊全等）。同日、他版次、未切換的 pending
一律中止並通知（回傳 1），代表上一版切換出了異常，先由 Muse 處理，
不默默蓋掉；日期在未來的 pending 同樣中止。過期／已切換未清的
pending 由準備在寫入新成品前清除。

manifest 規格（必改 1、7）：除版次與逐檔雜湊外，必含 schemaVersion、
editionDate、editionSlot、preparedAt、scheduledSwitchAt、baseHashes
（準備當下根目錄全部資料檔的雜湊，缺檔記 null——切換端的基底比對
以此為準）、baseUpdatedAt（準備當下根目錄 news.json 的 updatedAt）、
prepareRun（產出本成品的 workflow run 連結或 id，本機執行記 local）。
files 逐檔標 required／optional：news.json 與 news_archive.json 為
必要檔，管線未產出即準備失敗；stockpile.json 為可選檔（repo 尚無
此檔時標 sha256=null，切換視為正常；它首次出現時 baseHashes 記
null、切換後根目錄新增此檔）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parent
TZ_TPE = dt.timezone(dt.timedelta(hours=8))

# 待發成品只含資料檔（設計定案：不放建置好的整站檔案，網站由 deploy
# 依正式版資料重新建置）。edition_history.json 現行管線並不產生（幽靈
# 檔案，第二輪審查必改 5 已刪除）；stockpile.json 是管線會產出、但
# repo 可能尚不存在的可選檔（必改 5）。
DATA_FILES = ("news.json", "news_archive.json", "stockpile.json")
REQUIRED_FILES = ("news.json", "news_archive.json")
OPTIONAL_FILES = ("stockpile.json",)
INPUT_FILES = ("news_archive.json", "stockpile.json")
PENDING_DIR_NAME = "pending"
SCHEMA_VERSION = 1


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> Any | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _file_entry(path: Path, *, required: bool) -> dict[str, Any]:
    return {"sha256": sha256_file(path), "bytes": path.stat().st_size,
            "required": required}


def _absent_entry(*, required: bool) -> dict[str, Any]:
    """可選檔未產出時的 manifest 條目：sha256 記 null（必改 5）。"""
    return {"sha256": None, "bytes": 0, "required": required}


def manifest_slot(manifest: dict[str, Any]) -> str:
    return str(manifest.get("editionSlot") or manifest.get("slot") or "")


def pending_product_ok(root: Path, date_str: str, slot: str) -> tuple[bool, str]:
    """待發區是否已有本版可用成品（補跑防重複檢查）。"""
    pending_dir = Path(root) / PENDING_DIR_NAME
    manifest = load_json(pending_dir / "manifest.json")
    if not isinstance(manifest, dict):
        return False, "尚無 manifest"
    if manifest.get("editionDate") != date_str or manifest_slot(manifest) != slot:
        return False, "待發成品版次不符"
    files = manifest.get("files") or {}
    for name in DATA_FILES:
        entry = files.get(name)
        if not isinstance(entry, dict):
            return False, f"manifest 未列資料檔：{name}"
        target = pending_dir / name
        if entry.get("sha256") is None:
            # 可選檔標記缺檔：pending 內也不該有這個檔，否則視為脫鉤。
            if target.exists():
                return False, f"待發成品與 manifest 脫鉤：{name}"
            continue
        if not target.exists():
            return False, f"待發成品缺檔：{name}"
        if entry.get("sha256") != sha256_file(target):
            return False, f"待發成品雜湊不符：{name}"
    payload = load_json(pending_dir / "news.json")
    if not isinstance(payload, dict):
        return False, "待發 news.json 無法解析"
    import validate_news
    errors = validate_news.validate(payload)
    if errors:
        return False, "待發成品驗證未過：" + "；".join(errors[:3])
    return True, "已備妥"


def pending_slot_state(root: Path, date_str: str, slot: str) -> tuple[str, str]:
    """判斷 pending 槽位現況（必改 6）。

    回傳 (state, reason)：state 為 "empty"（無成品）、"own"（同日同
    版次）、"expired"（日期早於今天）、"switched"（同日他版次、但根
    目錄已與成品全等＝已切換完成未清）、"blocked"（同日他版次未
    切換，或日期在未來——不可覆蓋，須先由 Muse 處理）。
    """
    root = Path(root)
    pending_dir = root / PENDING_DIR_NAME
    manifest = load_json(pending_dir / "manifest.json")
    if not isinstance(manifest, dict):
        return "empty", "待發區尚無成品"
    m_date = str(manifest.get("editionDate") or "")
    m_slot = manifest_slot(manifest)
    if m_date and m_date < date_str:
        return "expired", f"待發成品是 {m_date} 的過期殘留"
    if m_date and m_date > date_str:
        return "blocked", f"待發成品日期 {m_date} 在目標 {date_str} 之後，異常"
    if m_slot == slot:
        return "own", "待發區是本版次成品"
    # 同日、他版次：只有「已切換完成未清」准許覆蓋。
    files = manifest.get("files") or {}
    switched = bool(files)
    for name, entry in files.items():
        if not isinstance(entry, dict):
            switched = False
            break
        digest = entry.get("sha256")
        if digest is None:
            continue
        formal = root / name
        staged = pending_dir / name
        if (not formal.exists() or not staged.exists()
                or sha256_file(staged) != digest
                or sha256_file(formal) != digest):
            switched = False
            break
    if switched:
        return "switched", f"待發區是 {m_slot} 版成品，但已切換完成未清"
    return "blocked", (f"待發區被 {m_date} {m_slot} 版未切換的成品佔著，"
                       "上一版切換疑有異常")


def clear_pending(root: Path) -> None:
    """清除 pending 槽位（只刪已知檔案名，不整目錄亂刪）。"""
    pending_dir = Path(root) / PENDING_DIR_NAME
    for name in (*DATA_FILES, "manifest.json"):
        (pending_dir / name).unlink(missing_ok=True)


def manifest_counts(payload: dict[str, Any]) -> tuple[int, int]:
    stories = payload.get("newsList") or []
    taiwan = sum(1 for s in stories
                 if isinstance(s, dict) and s.get("zone") == "taiwan")
    return taiwan, len(stories) - taiwan


def build_manifest(*, date_str: str, slot: str, prepared_at: str,
                   payload: dict[str, Any], file_entries: dict[str, Any],
                   previous_formal_updated_at: str | None,
                   base_hashes: dict[str, Any] | None = None,
                   prepare_run: str | None = None) -> dict[str, Any]:
    stories = payload.get("newsList") or []
    taiwan = sum(1 for s in stories
                 if isinstance(s, dict) and s.get("zone") == "taiwan")
    record = payload.get("editionRecord") or {}
    scheduled = f"{date_str}T{slot}:00+08:00"
    return {
        # manifest 格式版本（必改 7）：日後改格式靠它相容判讀。
        "schemaVersion": SCHEMA_VERSION,
        "editionDate": date_str,
        # 版次的權威來源是 manifest（news.json 本身沒有版次欄位）；
        # editionSlot 為現行欄位名，slot 為舊名別名，兩者都保留。
        "editionSlot": slot,
        "slot": slot,
        "scheduledSwitchAt": scheduled,
        "scheduledPublishAt": scheduled,
        "preparedAt": prepared_at,
        # 產出本成品的 workflow run 連結或 id（必改 7），追查用。
        "prepareRun": prepare_run or "local",
        "newsUpdatedAt": str(payload.get("updatedAt") or ""),
        # 切換防呆（基底比對，必改 1）：準備當下根目錄全部資料檔的
        # 雜湊（缺檔記 null）。切換時逐檔重算根目錄現況比對，任一
        # 不符即中止——pending 的 archive／stockpile 是以準備時刻的
        # 根目錄為基底算出的衍生狀態，基底被動過就不能靜默覆蓋。
        "baseHashes": base_hashes or {},
        # 人讀的基底標記，與基底雜湊互補（必改 7）；previousFormalUpdatedAt
        # 為舊欄位名別名，保留相容。
        "baseUpdatedAt": previous_formal_updated_at,
        "previousFormalUpdatedAt": previous_formal_updated_at,
        "files": file_entries,
        "selectedTaiwan": taiwan,
        "selectedInternational": len(stories) - taiwan,
        "editionSize": str(payload.get("editionSize")
                           or record.get("editionSize") or ""),
        "generationMode": str(record.get("generationMode") or ""),
        "degradedUsed": bool(payload.get("degradedUsed")),
        "degradedCount": int(payload.get("degradedCount") or 0),
    }


def default_runner(root: Path, staging: Path) -> int:
    """在暫存區執行現行出刊程式；回傳其 exit code。"""
    env = dict(os.environ)
    env["TRANSBRIEF_DATA_DIR"] = str(staging)
    proc = subprocess.run(
        [sys.executable, str(Path(root) / "update_news.py")],
        cwd=str(root), env=env)
    return proc.returncode


def detect_prepare_run() -> str:
    """由 CI 環境推定 prepareRun 標記；本機執行回傳 "local"。"""
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        return "local"
    server = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if server and repo:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return run_id


def run_prepare(root: Path, date_str: str, slot: str, *,
                force: bool = False,
                runner: Callable[[Path, Path], int] | None = None,
                now: dt.datetime | None = None,
                prepare_run: str | None = None) -> int:
    root = Path(root)
    pending_dir = root / PENDING_DIR_NAME

    # 槽位規則（必改 6）：先判槽位狀態，再決定略過／清除／中止。
    state, state_why = pending_slot_state(root, date_str, slot)
    if state == "blocked" and not force:
        print(f"FAIL: {state_why}，準備中止、不覆蓋待發區；"
              "請先由 Muse 處理上一版切換異常。")
        return 1
    if state in ("expired", "switched"):
        print(f"INFO: 清除待發槽位（{state_why}）後重產本版成品。")
        clear_pending(root)
    elif state == "own" and not force:
        ok, why = pending_product_ok(root, date_str, slot)
        if ok:
            print(f"INFO: 待發區已有本版成品（{date_str} {slot}），準備補跑略過。")
            return 0
        print(f"INFO: 待發區本版成品不完整（{why}），重新準備。")
    elif state == "blocked":  # force 人工強制：明示後照常進行
        print(f"WARN: --force 強制覆蓋被佔用的待發槽位（{state_why}）。")

    formal_news = load_json(root / "news.json")
    previous_formal_updated_at = (
        str(formal_news["updatedAt"])
        if isinstance(formal_news, dict) and formal_news.get("updatedAt")
        else None)
    # 基底雜湊（必改 1）：在跑管線之前，對根目錄全部資料檔取雜湊。
    base_hashes: dict[str, Any] = {}
    for name in DATA_FILES:
        target = root / name
        base_hashes[name] = sha256_file(target) if target.exists() else None

    staging = Path(tempfile.mkdtemp(prefix="transbrief_prepare_"))
    # 內部暫存區（holding/holding.json，2026-12-28 新增）：不是
    # 待發成品、不進 pending／不參與切換，只是出刊程式的跨版
    # 內部狀態。準備前先複製進暫存區供管線讀寫，結束後若暫存區
    # 內的版本有變更才寫回根目錄（雜湊比對，避免蓋掉管線直接
    # 寫在根目錄的新版）；正式版次的資料檔完全不經此路徑。
    holding_rel = Path("holding") / "holding.json"
    holding_in_hash = None
    try:
        for name in INPUT_FILES:
            source = root / name
            if source.exists():
                shutil.copy2(source, staging / name)

        holding_src = root / holding_rel
        if holding_src.exists():
            (staging / "holding").mkdir(parents=True, exist_ok=True)
            shutil.copy2(holding_src, staging / holding_rel)
            holding_in_hash = sha256_file(staging / holding_rel)

        rc = (runner or default_runner)(root, staging)
        if rc != 0:
            print(f"FAIL: 出刊程式在暫存區回傳 {rc}，待發區不更新，保留上一版。")
            return rc

        staged_news_path = staging / "news.json"
        if not staged_news_path.exists():
            print("FAIL: 暫存區沒有產出 news.json（可能被一鍵停發擋下），待發區不更新。")
            return 1
        payload = load_json(staged_news_path)
        if not isinstance(payload, dict):
            print("FAIL: 暫存 news.json 無法解析，待發區不更新。")
            return 1
        if str(payload.get("editionDate") or "") != date_str:
            print(f"FAIL: 產出 editionDate={payload.get('editionDate')!r} "
                  f"與目標 {date_str} 不符，待發區不更新。")
            return 1

        import validate_news
        errors = validate_news.validate(payload)
        if errors:
            print("FAIL: 待發成品未通過驗證，待發區不更新：")
            for error in errors:
                print(f"- {error}")
            return 1

        pending_dir.mkdir(parents=True, exist_ok=True)
        file_entries: dict[str, Any] = {}
        for name in DATA_FILES:
            required = name in REQUIRED_FILES
            source = staging / name
            if not source.exists():
                if required:
                    print(f"FAIL: 管線未產出必要資料檔 {name}，待發區不更新。")
                    return 1
                # 可選檔未產出（例如 stockpile.json 尚不存在）：manifest
                # 標 sha256=null，並清掉 pending 內的舊殘留（必改 5）。
                (pending_dir / name).unlink(missing_ok=True)
                file_entries[name] = _absent_entry(required=False)
                continue
            tmp_target = pending_dir / f".tmp_{name}"
            shutil.copy2(source, tmp_target)
            os.replace(tmp_target, pending_dir / name)
            entry = _file_entry(pending_dir / name, required=required)
            if name == "news.json":
                stories = payload.get("newsList") or []
                entry["storyCount"] = len(stories)
                entry["selectedTaiwan"] = manifest_counts(payload)[0]
                entry["selectedInternational"] = manifest_counts(payload)[1]
                entry["degradedUsed"] = bool(payload.get("degradedUsed"))
                entry["degradedCount"] = int(payload.get("degradedCount") or 0)
            file_entries[name] = entry

        prepared_at = (now or dt.datetime.now(TZ_TPE)).isoformat(timespec="seconds")
        manifest = build_manifest(
            date_str=date_str, slot=slot, prepared_at=prepared_at,
            payload=payload, file_entries=file_entries,
            previous_formal_updated_at=previous_formal_updated_at,
            base_hashes=base_hashes,
            prepare_run=prepare_run or detect_prepare_run())
        # manifest 最後寫：它存在就代表成品完整（切換端以它為準）。
        atomic_write_json(pending_dir / "manifest.json", manifest)
        print(f"PASS: 待發成品已就緒：{date_str} {slot}"
              f"（台灣 {manifest['selectedTaiwan']} 則、"
              f"國際 {manifest['selectedInternational']} 則、"
              f"降級 {manifest['degradedCount']} 則），等待切換。")
        return 0
    finally:
        # 暫存區狀態寫回（不論本輪成功或失敗都要保留：稿件被擋下
        # 正是最需要留住暫存的時刻）。暫存區版本沒變就不寫回。
        try:
            staged_holding = staging / holding_rel
            if staged_holding.exists() and (
                    holding_in_hash is None
                    or sha256_file(staged_holding) != holding_in_hash):
                (root / "holding").mkdir(parents=True, exist_ok=True)
                shutil.copy2(staged_holding, root / holding_rel)
        except Exception as exc:  # 暫存寫回失敗不影響準備結果
            print(f"WARN: 內部暫存區寫回失敗（不影響待發成品）：{exc}")
        shutil.rmtree(staging, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="預排發布準備模式：產出待發成品到 pending/")
    parser.add_argument("--slot", default=None,
                        help="版次（07:00／12:00／18:00），預設依目前台北時間推定")
    parser.add_argument("--date", default=None,
                        help="版次日期 YYYY-MM-DD，預設今天（台北）")
    parser.add_argument("--root", default=str(ROOT_DIR),
                        help="repo 根目錄（預設本程式所在目錄）")
    parser.add_argument("--force", action="store_true",
                        help="忽略待發區已有本版成品，強制重做")
    args = parser.parse_args(argv)

    now = dt.datetime.now(TZ_TPE)
    date_str = args.date or now.strftime("%Y-%m-%d")
    slot = args.slot
    if not slot:
        import edition_ops
        slot = edition_ops.slot_for_hour(now.hour)
    return run_prepare(Path(args.root), date_str, slot, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
