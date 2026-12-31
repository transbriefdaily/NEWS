#!/usr/bin/env python3
"""預排發布「切換程式」（2026-12-27 第一階段：07:00 版）。

把 pending/ 待發區的成品換成正式版。動手前先複驗，全過才複製資料檔
到正式位置、刪除 pending；只做這一件事，不抓新聞、不呼叫 Gemini、
不建置網站（部署由 deploy workflow 依正式版資料重新建置）。

複驗（任一不過就不切換、保留上一版）：
1. 版次對位：manifest 的 editionDate 是今天、editionSlot 是目標版
   （版次權威來源是 manifest——news.json 本身沒有版次欄位）。
   只認日期＋版次、不認分鐘——排程遲到照切，只防舊覆新與重複切換。
   過期 pending（日期早於今天）視同無成品略過；同日錯版次略過且
   不動 pending（槽位規則見 prepare_edition.py，必改 6）。
2. 成品完整：manifest 所列資料檔逐檔比對 SHA-256 雜湊；標為可選
   且 sha256=null 的缺檔（如 stockpile.json 尚未產出）視為正常，
   但 manifest 列了雜湊而檔案不見視為損壞拒切（必改 5）。
3. 再驗一次：對待發 news.json 重跑 validate_news.validate
   （對 pending 本體跑，不信任準備時的任何標記）。
4. 基底比對（主守門員，必改 1）：manifest 的 baseHashes 是準備當下
   根目錄全部資料檔的雜湊；逐檔重算根目錄現況比對，任一不符即
   中止（exit 0 的「已被取代」路徑）——archive／stockpile 是以準備
   時刻的根目錄為基底算出的衍生狀態，基底被動過就不能靜默覆蓋。
5. 防舊覆新（第二層）：待發 news.json 的 updatedAt 必須比正式版新
   （一律解析成時間再比，不用字串比；無時區標記視為台北時間，比照
   現行 scheduled 補跑檢查的先例）；正式版 updatedAt 與 manifest
   記錄的基底 baseUpdatedAt 不同 → 自動放棄，不覆蓋別人的版本。

commit／push 程序（必改 2，照抄現行 scheduled workflow 第 135–152
行的既有程序）：本地 commit 後、push 前重新 fetch 遠端——遠端有新
commit 時逐檔 diff，動到任一資料檔或 pending/ 就以「已被取代」正常
結束（exit 0、不推送）；只動其他檔案才 rebase 後推送；基底雜湊在
push 前最後一刻對遠端內容再比一次。push 被拒就重跑 fetch-比對一
輪，仍不行才失敗收尾（exit 1）。

結束碼：
- 冪等略過（無待發成品、舊成品、版次不符、已切換過、已被更新版
  取代、準備後正式版被動過、基底不符、push 時已被取代）→ exit 0。
  備援切換與手動重觸發靠這條。
- 資料損壞（manifest 損毀、雜湊不符、驗證不過、日期在未來）→
  exit 1，讓 workflow 的失敗通知開 Issue。

全資料備份＋還原（最後防線，與基底雜湊的「預防」並存）：
- `--backup` 模式：先跑同一套複驗，只有確定會真切換時，才把正式版
  當下全部資料檔快照進 backups/<YYYY-MM-DD>-<slot如0700>/，並修剪
  只留最近 14 份。workflow 以獨立 backup commit 先推上 main、再進行
  切換 commit（歷史順序固定 backup → switch）。同版次快照已存在時
  不覆蓋——第一份才是真正的切換前狀態。
- `--restore <備份目錄>` 模式：先驗證快照的 news.json（不過就不
  還原、報錯），再把「還原前的現況」拍一份 pre-restore 快照，才把
  快照資料檔複製回根目錄（快照沒有的資料檔從根目錄刪除，回到快照
  當時狀態），最後對還原結果再驗一次。本模式只動檔案、不做 git
  操作，commit／push 由操作者接著處理。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
TZ_TPE = dt.timezone(dt.timedelta(hours=8))
PENDING_DIR_NAME = "pending"
# 與 prepare_edition.DATA_FILES 相同；push 競態檢查也以這組為準。
DATA_FILE_NAMES = ("news.json", "news_archive.json", "stockpile.json")
# 出刊紀錄目錄（2026-12-31 設計書 v2）：切換紀錄寫這裡，檔名加
# -switch 後綴與出刊紀錄區隔；由 switch workflow 的保存步驟提交。
EDITION_RECORDS_DIR_NAME = "edition_records"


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


def parse_instant(value: Any) -> dt.datetime | None:
    """把 ISO 時間字串解析成 aware datetime 再比（不用字串比）。

    無時區標記（naive）視為台北時間——比照現行 scheduled workflow
    補跑防重複檢查的先例（第 71–72 行）。解析失敗回傳 None。
    """
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ_TPE)
    return parsed


def manifest_slot(manifest: dict[str, Any]) -> str:
    return str(manifest.get("editionSlot") or manifest.get("slot") or "")


def _atomic_write_json(path: Path, data: Any) -> None:
    """原子寫入 JSON（寫進同目錄暫存檔再 os.replace，不留半截檔）。"""
    import tempfile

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


def _sanitize_run_part(value: str, fallback: str) -> str:
    """run_id／attempt 淨化（與 update_news 同規則）：只准
    [A-Za-z0-9-]，其餘字元視為無效、回退 fallback。"""
    import re

    text = str(value or "").strip()
    return text if re.fullmatch(r"[A-Za-z0-9-]+", text) else fallback


def switch_record_filename(date_str: str, slot: str) -> str:
    """切換紀錄檔名（設計書 v2）：與出刊紀錄同規則，另加 -switch
    後綴；本機缺 CI 環境變數時 run_id 記 local、attempt 記 1。"""
    run_id = _sanitize_run_part(os.environ.get("GITHUB_RUN_ID", ""), "local")
    attempt = _sanitize_run_part(os.environ.get("GITHUB_RUN_ATTEMPT", ""), "1")
    slot_hhmm = str(slot).replace(":", "")
    return f"{date_str}-{slot_hhmm}-r{run_id}-a{attempt}-switch.json"


def write_switch_record(root: Path, *, date_str: str, slot: str,
                        action: str, message: str, dry_run: bool,
                        switched: bool,
                        extra: dict[str, Any] | None = None) -> Path | None:
    """寫一筆切換紀錄（設計書 v2：切換 workflow 每次執行都留）。

    內容：是否有成品可切、是否實際切換、備份位置（慣例路徑存在
    才記）、dry_run 與否、結果。紀錄寫入與切換成敗脫鉤：寫入
    失敗只印警告、回傳 None，絕不影響切換的結束碼。
    """
    root = Path(root)
    try:
        backup_dir = root / BACKUP_DIR_NAME / backup_dir_name(date_str, slot)
        record = {
            "kind": "switch",
            "date": date_str,
            "slot": slot,
            "recordedAt": dt.datetime.now(TZ_TPE).isoformat(
                timespec="seconds"),
            "runId": _sanitize_run_part(
                os.environ.get("GITHUB_RUN_ID", ""), "local"),
            "runAttempt": _sanitize_run_part(
                os.environ.get("GITHUB_RUN_ATTEMPT", ""), "1"),
            "hasProduct": (root / PENDING_DIR_NAME
                           / "manifest.json").exists(),
            "action": action,
            "message": message,
            "dryRun": bool(dry_run),
            "switched": bool(switched),
            # 沒切成就不給備份位置（外評 Claude 有條件接受偏離 7
            # 的修正）：備份目錄存在不代表本 run 有切換成果，
            # switched 為 False 時一律 null，避免下游誤讀。
            "backupLocation": (str(backup_dir.relative_to(root))
                               if switched and backup_dir.is_dir()
                               else None),
            "result": ("switched" if switched
                       else "dry_run" if dry_run
                       else "not_switched"),
        }
        if extra:
            record.update(extra)
        path = (root / EDITION_RECORDS_DIR_NAME
                / switch_record_filename(date_str, slot))
        _atomic_write_json(path, record)
        print(f"INFO: 切換紀錄已寫入 {path}")
        return path
    except Exception as exc:  # 紀錄寫入失敗不影響切換結果（脫鉤）
        print(f"WARN: 切換紀錄寫入失敗（不影響切換結果）：{exc}")
        return None


def present_files(manifest: dict[str, Any]) -> list[str]:
    """manifest 中實際有成品的資料檔（sha256 非 null 者）。"""
    files = manifest.get("files") or {}
    return [name for name, entry in files.items()
            if isinstance(entry, dict) and entry.get("sha256") is not None]


def evaluate(root: Path, date_str: str, slot: str) -> tuple[str, str]:
    """複驗待發成品，回傳 (action, message)。

    action: "switch" 可切換；"skip" 冪等略過（exit 0）；
    "reject" 資料有問題、拒絕切換（exit 1）。
    """
    root = Path(root)
    pending_dir = root / PENDING_DIR_NAME
    manifest_path = pending_dir / "manifest.json"
    if not manifest_path.exists():
        return "skip", "待發區沒有成品（manifest 不存在），略過。"
    manifest = load_json(manifest_path)
    if not isinstance(manifest, dict):
        return "reject", "manifest.json 無法解析，拒絕切換。"

    manifest_date = str(manifest.get("editionDate") or "")
    slot_value = manifest_slot(manifest)
    if not manifest_date or not slot_value:
        return "reject", ("manifest 缺 editionDate 或 editionSlot，"
                          "視為不完整，拒絕切換。")
    if manifest_date < date_str:
        # 過期 pending 視同無成品（清除由下一支準備負責，必改 6）。
        return "skip", (f"待發成品是 {manifest_date} 的舊版，已過期，"
                        "略過（等新一版準備覆蓋）。")
    if manifest_date > date_str:
        return "reject", (f"待發成品日期 {manifest_date} 在今天 {date_str} "
                          "之後，不合理，拒絕切換。")
    if slot_value != slot:
        # 錯版次：略過且不動 pending（他版成品不許刪，必改 6）。
        return "skip", (f"待發成品是 {slot_value} 版，"
                        f"本次目標 {slot} 版，略過。")

    files = manifest.get("files") or {}
    if not isinstance(files, dict) or not files:
        return "reject", "manifest 未列任何資料檔，拒絕切換。"
    for name, entry in files.items():
        if not isinstance(entry, dict):
            return "reject", f"manifest 資料檔條目格式錯誤：{name}，拒絕切換。"
        target = pending_dir / name
        digest = entry.get("sha256")
        if digest is None:
            # 可選檔標記缺檔（必改 5）：檔案也不該存在，否則視為脫鉤。
            if target.exists():
                return "reject", (f"manifest 標記 {name} 缺檔，但待發區有此檔，"
                                  "視為脫鉤，拒絕切換。")
            continue
        if not target.exists():
            return "reject", f"待發成品缺檔：{name}，拒絕切換。"
        if digest != sha256_file(target):
            return "reject", f"待發成品雜湊不符：{name}，拒絕切換。"

    payload = load_json(pending_dir / "news.json")
    if not isinstance(payload, dict):
        return "reject", "待發 news.json 無法解析，拒絕切換。"
    if str(payload.get("editionDate") or "") != manifest_date:
        return "reject", "待發 news.json 的 editionDate 與 manifest 不符，拒絕切換。"
    news_entry = files.get("news.json") or {}
    if isinstance(news_entry, dict) and news_entry.get("storyCount") is not None:
        actual_count = len(payload.get("newsList") or [])
        if int(news_entry["storyCount"]) != actual_count:
            return "reject", (f"待發 news.json 則數與 manifest 不符"
                              f"（manifest {news_entry['storyCount']}、"
                              f"實際 {actual_count}），拒絕切換。")

    import validate_news
    errors = validate_news.validate(payload)
    if errors:
        return "reject", "待發 news.json 未通過切換前複驗：" + "；".join(errors[:5])

    # 基底比對（主守門員，必改 1）：根目錄全部資料檔須與準備當下的
    # 基底雜湊逐檔相符；任一不符＝基底已被他人更新，中止不覆蓋。
    base_hashes = manifest.get("baseHashes")
    if isinstance(base_hashes, dict):
        for name in DATA_FILE_NAMES:
            expected = base_hashes.get(name)
            target = root / name
            current = sha256_file(target) if target.exists() else None
            if current != expected:
                return "skip", (f"根目錄 {name} 在準備後已被他人更新"
                                "（基底雜湊不符），切換自動放棄，"
                                "不覆蓋別人的版本。")

    pending_updated = str(payload.get("updatedAt") or "")
    formal_path = root / "news.json"
    formal = load_json(formal_path) if formal_path.exists() else None
    if isinstance(formal, dict):
        already = all(
            (root / name).exists()
            and sha256_file(root / name) == (files.get(name) or {}).get("sha256")
            for name in present_files(manifest))
        if already and present_files(manifest):
            return "skip", "正式版已與待發成品相同，本版已切換過，略過。"
        formal_updated = str(formal.get("updatedAt") or "")
        formal_dt = parse_instant(formal_updated)
        pending_dt = parse_instant(pending_updated)
        if formal_dt is not None and pending_dt is not None \
                and formal_dt >= pending_dt:
            return "skip", (f"正式版 updatedAt（{formal_updated}）已不比待發成品"
                            f"（{pending_updated}）舊，略過，避免舊覆新。")
        previous = manifest.get("baseUpdatedAt",
                                 manifest.get("previousFormalUpdatedAt"))
        if previous is not None:
            previous_dt = parse_instant(previous)
            if previous_dt is not None and formal_dt is not None:
                base_differs = formal_dt != previous_dt
            else:
                base_differs = formal_updated != str(previous)
            if base_differs:
                return "skip", (f"正式版在準備後已被其他流程更新"
                                f"（updatedAt {formal_updated}），切換自動放棄，"
                                "不覆蓋別人的版本。")
    return "switch", "複驗全過，可以切換。"


def perform_switch(root: Path, manifest: dict[str, Any], *,
                   dry_run: bool = False) -> str:
    """執行切換（或影子演練）。回傳 "switched" 或 "dry_run"。"""
    root = Path(root)
    pending_dir = root / PENDING_DIR_NAME
    names = present_files(manifest)
    label = f"{manifest.get('editionDate')} {manifest_slot(manifest)}"
    if dry_run:
        print(f"DRY-RUN（影子模式）：本來會把 {names} 換成正式版並刪除 "
              f"pending/（{label}），本次只驗證與記錄，不真切換。")
        return "dry_run"
    for name in names:
        source = pending_dir / name
        target = root / name
        tmp_target = root / f".tmp_switch_{name}"
        shutil.copy2(source, tmp_target)
        os.replace(tmp_target, target)
    for name in names:
        (pending_dir / name).unlink(missing_ok=True)
    (pending_dir / "manifest.json").unlink(missing_ok=True)
    try:
        pending_dir.rmdir()
    except OSError:
        pass
    print(f"PASS: 已切換上線：{label}（資料檔 {names}），待發區已清除。")
    return "switched"


def git_commit_switch(root: Path, manifest: dict[str, Any]) -> bool:
    """把切換結果提交到 git（不推送；推送由 workflow 負責）。

    git 身分（user.name/user.email）由呼叫端（workflow）先設定。
    """
    root = Path(root)
    names = present_files(manifest)
    paths = list(names)
    # pending 只有在準備 workflow 已提交進版控時才需要一併 add（記錄刪除）；
    # 從未被追蹤時 pathspec 會讓 git add 失敗，故先查 ls-files。
    tracked = subprocess.run(["git", "ls-files", "--", PENDING_DIR_NAME],
                             cwd=str(root), capture_output=True, text=True)
    if tracked.stdout.strip():
        paths.append(PENDING_DIR_NAME)
    subprocess.run(["git", "add", "--", *paths], cwd=str(root), check=True)
    quiet = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(root))
    if quiet.returncode == 0:
        print("INFO: 切換後沒有需要提交的變更。")
        return False
    message = (f"chore: 預排發布切換 {manifest.get('slot')} 版"
               f"（{manifest.get('editionDate')}）")
    subprocess.run(["git", "commit", "-m", message], cwd=str(root), check=True)
    print(f"INFO: 已提交切換 commit：{message}")
    return True


def _git(root: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *argv], cwd=str(root),
                          capture_output=True, text=True)


def _git_bytes(root: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *argv], cwd=str(root), capture_output=True)


def remote_blob_hash(root: Path, ref: str, name: str) -> str | None:
    """遠端 ref 上某檔案的 SHA-256；檔案不存在回傳 None。"""
    proc = _git_bytes(root, "show", f"{ref}:{name}")
    if proc.returncode != 0:
        return None
    return hashlib.sha256(proc.stdout).hexdigest()


def push_switch(root: Path, manifest: dict[str, Any], *,
                branch: str, base_sha: str,
                attempts: int = 2) -> tuple[str, str]:
    """把切換 commit 推上遠端，照現行 scheduled 第 135–152 行程序收尾。

    回傳 (result, message)：result 為 "pushed"（已推送）、
    "superseded"（遠端已被更新版取代，正常結束、不推送）、
    "failed"（重試後仍失敗）。
    """
    root = Path(root)
    base_hashes = manifest.get("baseHashes")
    known_remote = base_sha
    for attempt in range(1, attempts + 1):
        fetch = _git(root, "fetch", "origin", branch)
        if fetch.returncode != 0:
            return "failed", f"git fetch 失敗：{fetch.stderr.strip()[:200]}"
        remote = _git(root, "rev-parse", f"origin/{branch}")
        if remote.returncode != 0:
            return "failed", "無法取得遠端分支 SHA。"
        remote_sha = remote.stdout.strip()
        if remote_sha != known_remote:
            diff = _git(root, "diff", "--name-only", known_remote, remote_sha)
            if diff.returncode != 0:
                return "failed", "比對遠端變更失敗（git diff），停止推送。"
            changed = [line.strip() for line in diff.stdout.splitlines()
                       if line.strip()]
            touched = [name for name in changed
                       if name in DATA_FILE_NAMES
                       or name.startswith(PENDING_DIR_NAME + "/")]
            if touched:
                return "superseded", (
                    f"遠端在切換期間已動到資料檔 {touched}，視為已被"
                    "更新版取代，切換 commit 不推送（正常結束）。")
            # 基底雜湊最後一刻檢查：對遠端內容再比一次（必改 1、2）。
            if isinstance(base_hashes, dict):
                for name in DATA_FILE_NAMES:
                    if remote_blob_hash(root, f"origin/{branch}", name) \
                            != base_hashes.get(name):
                        return "superseded", (
                            f"遠端 {name} 與準備基底不符，視為已被取代，"
                            "切換 commit 不推送（正常結束）。")
            rebase = _git(root, "rebase", f"origin/{branch}")
            if rebase.returncode != 0:
                _git(root, "rebase", "--abort")
                return "failed", "rebase 衝突，停止推送。"
            known_remote = remote_sha
        push = _git(root, "push", "origin", f"HEAD:{branch}")
        if push.returncode == 0:
            return "pushed", "切換 commit 已推送。"
        print(f"INFO: 第 {attempt} 次推送被拒，重跑 fetch-比對程序。")
    return "failed", f"推送連續 {attempts} 次被拒，切換 commit 未推送。"


BACKUP_DIR_NAME = "backups"
KEEP_BACKUPS = 14


def backup_dir_name(date_str: str, slot: str) -> str:
    return f"{date_str}-{slot.replace(':', '')}"


def prune_backups(root: Path, keep: int = KEEP_BACKUPS) -> list[str]:
    """backups/ 只留最近 keep 份（以目錄名排序＝時間序），刪更舊的。"""
    backups_dir = Path(root) / BACKUP_DIR_NAME
    if not backups_dir.is_dir():
        return []
    dirs = sorted((p for p in backups_dir.iterdir() if p.is_dir()),
                  key=lambda p: p.name)
    removed: list[str] = []
    for path in dirs[:max(0, len(dirs) - keep)]:
        shutil.rmtree(path)
        removed.append(path.name)
    return removed


def make_backup(root: Path, date_str: str, slot: str, *,
                keep: int = KEEP_BACKUPS,
                dir_name: str | None = None) -> tuple[str, Path]:
    """把根目錄當下全部資料檔快照進 backups/<dir_name>/。

    回傳 (status, dest)：status 為 "created"、"exists"（同版次快照
    已存在，不覆蓋——第一份才是切換前狀態）、"empty"（根目錄沒有
    任何資料檔可備）。每次呼叫後順手修剪到最近 keep 份。
    """
    root = Path(root)
    dest = root / BACKUP_DIR_NAME / (dir_name or backup_dir_name(date_str, slot))
    if dest.is_dir() and any((dest / name).exists() for name in DATA_FILE_NAMES):
        prune_backups(root, keep)
        return "exists", dest
    copied: list[str] = []
    for name in DATA_FILE_NAMES:
        source = root / name
        if source.exists():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest / name)
            copied.append(name)
    if not copied:
        return "empty", dest
    prune_backups(root, keep)
    return "created", dest


def git_commit_backup(root: Path, date_str: str, slot: str) -> bool:
    """把 backups/ 的新增／修剪提交到 git（不推送）。"""
    root = Path(root)
    subprocess.run(["git", "add", "--", BACKUP_DIR_NAME],
                   cwd=str(root), check=True)
    quiet = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(root))
    if quiet.returncode == 0:
        print("INFO: 備份沒有需要提交的變更。")
        return False
    message = f"chore: 預排發布切換前備份 {slot} 版（{date_str}）"
    subprocess.run(["git", "commit", "-m", message], cwd=str(root), check=True)
    print(f"INFO: 已提交備份 commit：{message}")
    return True


def push_plain_commit(root: Path, *, branch: str, base_sha: str,
                      attempts: int = 2) -> tuple[str, str]:
    """備份 commit 專用推送：它只動 backups/、不動資料檔，遠端就算
    已推進也可安全 rebase；衝突或連續被拒才算失敗。"""
    root = Path(root)
    known_remote = base_sha
    for _ in range(attempts):
        fetch = _git(root, "fetch", "origin", branch)
        if fetch.returncode != 0:
            return "failed", f"git fetch 失敗：{fetch.stderr.strip()[:200]}"
        remote = _git(root, "rev-parse", f"origin/{branch}")
        if remote.returncode != 0:
            return "failed", "無法取得遠端分支 SHA。"
        remote_sha = remote.stdout.strip()
        if remote_sha != known_remote:
            rebase = _git(root, "rebase", f"origin/{branch}")
            if rebase.returncode != 0:
                _git(root, "rebase", "--abort")
                return "failed", "備份 commit rebase 衝突，停止推送。"
            known_remote = remote_sha
        push = _git(root, "push", "origin", f"HEAD:{branch}")
        if push.returncode == 0:
            return "pushed", "備份 commit 已推送。"
    return "failed", f"備份推送連續 {attempts} 次被拒。"


def run_backup(root: Path, date_str: str, slot: str, *,
               commit: bool = False, push: bool = False,
               branch: str | None = None) -> int:
    """切換前備份：複驗確定會真切換，才拍快照（＋commit／push）。

    不會切換（skip）時不備份、回 0；複驗 reject 回 1；根目錄無資料
    檔可備（安全網不存在）回 1——備份沒到位就不准切換。
    """
    root = Path(root)
    action, message = evaluate(root, date_str, slot)
    print(f"[{action}] {message}")
    if action == "reject":
        return 1
    if action == "skip":
        print("INFO: 本次不會切換，不建立備份。")
        return 0
    status, dest = make_backup(root, date_str, slot)
    print(f"[backup:{status}] 快照位置：{dest}")
    if status == "empty":
        print("[reject] 根目錄沒有任何資料檔可備份，安全網不存在，停止。")
        return 1
    if commit:
        base_sha = None
        if push:
            head = _git(root, "rev-parse", "HEAD")
            if head.returncode != 0:
                print("[reject] 無法記錄起始版本，拒絕推送備份。")
                return 1
            base_sha = head.stdout.strip()
        committed = git_commit_backup(root, date_str, slot)
        if push and committed:
            branch_name = branch or os.environ.get("GITHUB_REF_NAME") or "main"
            outcome, push_message = push_plain_commit(
                root, branch=branch_name, base_sha=base_sha or "")
            print(f"[{outcome}] {push_message}")
            return 0 if outcome == "pushed" else 1
    return 0


def run_restore(root: Path, backup_ref: str, *,
                now: dt.datetime | None = None) -> int:
    """把 backups/<目錄> 的快照還原回根目錄（只動檔案，不做 git）。

    順序：驗證快照→拍還原前現況快照→複製回根目錄→再驗一次。
    """
    root = Path(root)
    candidate = Path(backup_ref)
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    backups_root = (root / BACKUP_DIR_NAME).resolve()
    if candidate.parent != backups_root or not candidate.is_dir():
        print(f"[reject] 還原來源必須是 backups/ 底下的快照目錄：{backup_ref}")
        return 1
    payload = load_json(candidate / "news.json")
    if not isinstance(payload, dict):
        print("[reject] 快照缺 news.json 或無法解析，不還原。")
        return 1
    import validate_news
    errors = validate_news.validate(payload)
    if errors:
        print("[reject] 快照 news.json 未通過驗證，不還原："
              + "；".join(errors[:5]))
        return 1
    moment = now or dt.datetime.now(TZ_TPE)
    stamp = (f"{moment.strftime('%Y-%m-%d')}-pre-restore-"
             f"{moment.strftime('%H%M%S')}")
    status, dest = make_backup(root, moment.strftime("%Y-%m-%d"), "",
                                dir_name=stamp)
    if status == "empty":
        print("[reject] 根目錄現況無法快照（沒有資料檔），不還原。")
        return 1
    print(f"[backup:{status}] 還原前現況快照：{dest}")
    for name in DATA_FILE_NAMES:
        source = candidate / name
        target = root / name
        if source.exists():
            tmp_target = root / f".tmp_restore_{name}"
            shutil.copy2(source, tmp_target)
            os.replace(tmp_target, target)
        else:
            # 快照當時沒有這個檔：還原＝根目錄也不該有。
            target.unlink(missing_ok=True)
    restored = load_json(root / "news.json")
    if not isinstance(restored, dict):
        print("[reject] 還原後 news.json 無法解析（現況快照在 "
              f"{dest}，可用它再還原回來）。")
        return 1
    errors = validate_news.validate(restored)
    if errors:
        print("[reject] 還原後 news.json 未通過驗證（現況快照在 "
              f"{dest}）：" + "；".join(errors[:5]))
        return 1
    print(f"PASS: 已還原 {candidate.name} 到根目錄；"
          f"還原前現況保存在 {dest}。")
    return 0


def run_switch(root: Path, date_str: str, slot: str, *,
               dry_run: bool = False, commit: bool = False,
               push: bool = False, branch: str | None = None) -> int:
    root = Path(root)
    action, message = evaluate(root, date_str, slot)
    print(f"[{action}] {message}")
    if action == "reject":
        write_switch_record(root, date_str=date_str, slot=slot,
                            action="reject", message=message,
                            dry_run=dry_run, switched=False)
        return 1
    if action == "skip":
        write_switch_record(root, date_str=date_str, slot=slot,
                            action="skip", message=message,
                            dry_run=dry_run, switched=False)
        return 0
    manifest = load_json(root / PENDING_DIR_NAME / "manifest.json")
    if not isinstance(manifest, dict):  # evaluate 已確認存在，僅防競態
        print("[reject] manifest 在複驗後消失，拒絕切換。")
        write_switch_record(root, date_str=date_str, slot=slot,
                            action="reject",
                            message="manifest 在複驗後消失，拒絕切換。",
                            dry_run=dry_run, switched=False)
        return 1
    base_sha = None
    if push:
        head = _git(root, "rev-parse", "HEAD")
        if head.returncode != 0:
            print("[reject] 無法記錄起始版本（git rev-parse HEAD），拒絕推送。")
            write_switch_record(root, date_str=date_str, slot=slot,
                                action="reject",
                                message="無法記錄起始版本，拒絕推送。",
                                dry_run=dry_run, switched=False)
            return 1
        base_sha = head.stdout.strip()
    result = perform_switch(root, manifest, dry_run=dry_run)
    push_outcome: str | None = None
    rc = 0
    committed = False
    if result == "switched" and commit:
        committed = git_commit_switch(root, manifest)
        if push:
            if not committed:
                print("INFO: 沒有切換 commit，略過推送。")
                push_outcome = "no_commit"
            else:
                branch_name = branch or os.environ.get(
                    "GITHUB_REF_NAME") or "main"
                outcome, push_message = push_switch(
                    root, manifest, branch=branch_name,
                    base_sha=base_sha or "")
                print(f"[{outcome}] {push_message}")
                push_outcome = outcome
                rc = 0 if outcome in ("pushed", "superseded") else 1
    # 紀錄的 switched 必須反映實際落地結果（外評 Claude P1）：
    # 檔案在工作區換好不算切換成功——有要求 push 時以 push 結果
    # 為準（pushed 才算；superseded＝遠端已換成更新版、本 commit
    # 沒上去，不記 switched；failed／no_commit 同理）；只 commit
    # 未 push 以 commit 成敗為準；commit／push 都沒要求（本機
    # 純檔案切換）才以 perform_switch 結果為準。
    if result != "switched":
        actually_switched = False
    elif push:
        actually_switched = push_outcome == "pushed"
    elif commit:
        actually_switched = bool(committed)
    else:
        actually_switched = True
    write_switch_record(root, date_str=date_str, slot=slot,
                        action="switch", message=message,
                        dry_run=dry_run,
                        switched=actually_switched,
                        extra={"pushOutcome": push_outcome})
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="預排發布切換：把 pending/ 待發成品換成正式版")
    parser.add_argument("--slot", default=None,
                        help="版次（07:00／12:00／18:00），預設依目前台北時間推定")
    parser.add_argument("--date", default=None,
                        help="版次日期 YYYY-MM-DD，預設今天（台北）")
    parser.add_argument("--root", default=str(ROOT_DIR),
                        help="repo 根目錄（預設本程式所在目錄）")
    parser.add_argument("--dry-run", action="store_true",
                        help="影子模式：只複驗與記錄，不真切換、不提交")
    parser.add_argument("--commit", action="store_true",
                        help="切換後把變更提交到 git")
    parser.add_argument("--push", action="store_true",
                        help="提交後依競態程序推送到遠端（implies --commit）")
    parser.add_argument("--branch", default=None,
                        help="推送目標分支（預設 GITHUB_REF_NAME 或 main）")
    parser.add_argument("--backup", action="store_true",
                        help="切換前備份模式：複驗確定會切換才拍正式版快照")
    parser.add_argument("--restore", default=None, metavar="BACKUP_DIR",
                        help="還原模式：把指定快照目錄的資料檔複製回根目錄")
    args = parser.parse_args(argv)

    now = dt.datetime.now(TZ_TPE)
    date_str = args.date or now.strftime("%Y-%m-%d")
    slot = args.slot
    if not slot:
        import edition_ops
        slot = edition_ops.slot_for_hour(now.hour)
    if args.restore:
        return run_restore(Path(args.root), args.restore)
    if args.backup:
        return run_backup(Path(args.root), date_str, slot,
                          commit=args.commit or args.push,
                          push=args.push, branch=args.branch)
    return run_switch(Path(args.root), date_str, slot,
                      dry_run=args.dry_run,
                      commit=args.commit or args.push,
                      push=args.push, branch=args.branch)


if __name__ == "__main__":
    raise SystemExit(main())
