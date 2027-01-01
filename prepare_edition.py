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


# 開關關閉值集合（F1・三方審查共識）：與 update_news.py 同一
# 套語意——值（strip+lower）在 {off,0,false,no} → 關閉，其餘
# （含未設定、空字串）→ 開啟。兩支程式曾各自實作、判定不一致
# （update_news 只認 off），聯動回歸測試釘住不得再分歧。
_SLIM_OFF_VALUES = frozenset({"off", "0", "false", "no"})


def _slim_enabled() -> bool:
    """精簡模式總開關（與 update_news 同語意；prepare 是獨立
    行程，照本 repo 既有慣例各自讀 env）。關閉時取代矩陣整段
    不啟用、prepare 行為與現行一致。"""
    return os.environ.get(
        "TRANSBRIEF_SLIM_MODE", "").strip().lower() not in (
        _SLIM_OFF_VALUES)


def _pending_slim(root: Path, manifest: Any) -> bool:
    """待發成品是否精簡版：以 manifest 的 slimMode 為準
    （F7・ChatGPT P1 定版保守判定）。manifest 缺此欄位 →
    直接視為非精簡，不再退讀 pending/news.json——舊成品的
    manifest 本就沒有這個欄位，退讀內文旗標會把「格式較舊」
    誤判成精簡、誤觸取代路徑；缺欄位＝非精簡（規格 5.D）。"""
    if isinstance(manifest, dict) and "slimMode" in manifest:
        return bool(manifest.get("slimMode"))
    return False


def _pending_already_switched(root: Path, manifest: Any) -> bool:
    """待發成品是否已被 switch 取用：正式檔案與 manifest 雜湊
    全部相等（與 pending_slot_state 判 switched 同一比法）。
    已取用的成品不可取代（規格 5.D）。"""
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not files:
        return False
    pending_dir = Path(root) / PENDING_DIR_NAME
    checked = 0
    for name, entry in files.items():
        if not isinstance(entry, dict):
            return False
        digest = entry.get("sha256")
        if digest is None:
            continue
        formal = Path(root) / name
        staged = pending_dir / name
        if (not formal.exists() or not staged.exists()
                or sha256_file(staged) != digest
                or sha256_file(formal) != digest):
            return False
        checked += 1
    # 空雜湊防呆（F8・ChatGPT 建議）：至少一個有效 digest 驗
    # 證通過才可能回 True；全部條目都缺 sha256 時舊行為會空
    # 轉回 True（等於沒驗就宣稱已被取用），改回 False。
    return checked > 0


def replacement_decision(old: dict[str, Any],
                         new: dict[str, Any]) -> tuple[bool, str]:
    """取代矩陣（規格 5.D 定版）。old／new 皆為
    {slim, taiwan, international, degraded}。只在 old 為精簡版
    時由 run_prepare 呼叫；函式本身對所有組合給出判定：
    - 新非精簡 vs 舊精簡：兩區則數皆不減且模板數不增才取代。
    - 雙精簡：總則數不減且模板數不增才取代。
    - 其餘（舊非精簡、新精簡對舊非精簡）：永不取代。"""
    if old.get("slim") and not new.get("slim"):
        if (new["taiwan"] >= old["taiwan"]
                and new["international"] >= old["international"]
                and new["degraded"] <= old["degraded"]):
            return True, "新版非精簡，兩區則數不減、模板數不增"
        return False, "新版非精簡，但則數或模板數條件不滿足"
    if old.get("slim") and new.get("slim"):
        if (new["taiwan"] + new["international"]
                >= old["taiwan"] + old["international"]
                and new["degraded"] <= old["degraded"]):
            return True, "雙精簡，總則數不減、模板數不增"
        return False, "雙精簡，但總則數或模板數條件不滿足"
    return False, "舊版非精簡（或新版精簡對舊版非精簡），永不取代"


def _snapshot_pending(pending_dir: Path) -> Path:
    """覆寫待發區前先備份現有成品（原子替換的保險）：備份放
    pending/.backup；回傳備份目錄。

    先寫到 .backup.tmp 再 rename 成 .backup（F2(c)）：程序在
    備份途中被殺時只會留下 .tmp 半成品，.backup 永遠是完整
    一份，不會出現「備份本身寫一半」的假保險。"""
    tmp_dir = pending_dir / ".backup.tmp"
    backup_dir = pending_dir / ".backup"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for name in list(DATA_FILES) + ["manifest.json"]:
        source = pending_dir / name
        if source.exists():
            shutil.copy2(source, tmp_dir / name)
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    os.replace(tmp_dir, backup_dir)
    return backup_dir


def _restore_pending(pending_dir: Path, backup_dir: Path) -> bool:
    """把待發區還原成備份當時的狀態：備份有的複製回去、備份
    沒有的（覆寫中途才生出的）刪掉。回傳是否還原成功——
    呼叫端據此決定備份能不能刪（F2(b)：還原失敗必須保留
    .backup 供人工救援，不得無條件刪掉最後一份好資料）。"""
    try:
        for name in list(DATA_FILES) + ["manifest.json"]:
            target = pending_dir / name
            source = backup_dir / name
            if source.exists():
                shutil.copy2(source, target)
            elif target.exists():
                target.unlink()
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: 待發區還原失敗：{exc}")
        return False
    return True


def _recover_residual_backup(root: Path, pending_dir: Path) -> None:
    """啟動時殘留備份恢復（F2(d)）：上一個 run 若在覆寫中途
    被殺（或還原失敗保留了備份），pending/.backup 會殘留。
    本檢查必須在任何新 snapshot 之前執行——否則新 snapshot
    會先把殘留備份刪掉、混版的 pending 就再也救不回來。
    - pending 本身完整（pending_product_ok 通過）：殘留備份
      只是已提交成品的舊保險，清除即可。
    - pending 不完整：先從 .backup 還原；還原成功才刪備份，
      失敗保留備份並警告（不擋本次準備，還原後的狀態會由
      後續槽位判定照常處理）。"""
    backup_dir = pending_dir / ".backup"
    if not backup_dir.is_dir():
        return
    manifest = load_json(pending_dir / "manifest.json")
    ok = False
    if isinstance(manifest, dict):
        ok, _why = pending_product_ok(
            root, str(manifest.get("editionDate") or ""),
            manifest_slot(manifest))
    if ok:
        shutil.rmtree(backup_dir, ignore_errors=True)
        print("INFO: 待發成品完整，清除上次殘留的備份。")
        return
    print("WARN: 偵測到殘留備份且待發成品不完整，"
          "先從備份還原待發區。")
    if _restore_pending(pending_dir, backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)
        print("INFO: 已從殘留備份還原待發成品。")
    else:
        print("WARN: 殘留備份還原失敗，備份保留在 "
              "pending/.backup，請人工處理。")


def _annotate_manifest_decision(pending_dir: Path,
                                info: dict[str, Any]) -> None:
    """新產出被矩陣擋下時，把判定記在舊 manifest 上（觀測欄位，
    規格 5.G「pending 是否被覆寫及原因」）。manifest 不在
    pending_product_ok 的雜湊涵蓋內，補記不影響成品完整性；
    寫入失敗只警告、不改變判定。"""
    try:
        manifest = load_json(pending_dir / "manifest.json")
        if isinstance(manifest, dict):
            manifest["lastReplacementDecision"] = info
            atomic_write_json(pending_dir / "manifest.json", manifest)
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: 取代判定補記 manifest 失敗（不影響判定）：{exc}")


class _PrepareCommitFail(Exception):
    """待發區寫入段的預期失敗：訊息即原本要印的 FAIL 內容。"""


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
        # 精簡旗標（規格 5.D・步驟 4）：與 degradedUsed 同一條
        # 複製通道；舊 payload 無此欄位時為 False（非精簡）。
        "slimMode": bool(payload.get("slimMode")),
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

    # 殘留備份恢復（F2(d)）：上次覆寫中途被殺或還原失敗時
    # pending/.backup 會殘留；必須在槽位判定與任何新 snapshot
    # 之前先處理，否則混版 pending 會被誤判、新備份更會把最
    # 後一份好資料覆掉。
    _recover_residual_backup(root, pending_dir)

    # 槽位規則（必改 6）：先判槽位狀態，再決定略過／清除／中止。
    state, state_why = pending_slot_state(root, date_str, slot)
    if state == "blocked" and not force:
        print(f"FAIL: {state_why}，準備中止、不覆蓋待發區；"
              "請先由 Muse 處理上一版切換異常。")
        return 1
    if state in ("expired", "switched"):
        print(f"INFO: 清除待發槽位（{state_why}）後重產本版成品。")
        clear_pending(root)
    replace_ctx: dict[str, Any] | None = None
    if state == "own" and not force:
        ok, why = pending_product_ok(root, date_str, slot)
        if ok:
            # 取代矩陣入口（規格 5.D・步驟 4）：只有「舊成品是
            # 精簡版」且開關開啟時，才不直接略過、改走重新準
            # 備＋矩陣判定；舊成品非精簡、或開關關閉，行為與
            # 現行完全一致（直接略過）。已被 switch 取用的成
            # 品（正式檔與 manifest 雜湊全等）不可取代，直接
            # 略過。證據：prepare workflow 有 concurrency 群
            # 組（同群組排隊、不並行），準備時段 05:13／05:43
            # ／06:13 與切換 06:47／06:57 不重疊；此檢查再擋
            # 「切換剛完成」的競態。
            _old_manifest = load_json(pending_dir / "manifest.json")
            if (not _pending_slim(root, _old_manifest)
                    or not _slim_enabled()):
                print(f"INFO: 待發區已有本版成品（{date_str} {slot}），準備補跑略過。")
                return 0
            if _pending_already_switched(root, _old_manifest):
                print(f"INFO: 待發區本版精簡成品已被切換取用（{date_str} {slot}），不取代、略過。")
                return 0
            replace_ctx = {"manifest": _old_manifest}
            print(f"INFO: 待發區本版成品為精簡版（{date_str} {slot}），重新準備，產出後依取代矩陣判定。")
        else:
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

        # 取代矩陣判定（規格 5.D・步驟 4）：只有 replace_ctx 在
        # （舊成品為精簡版且未被取用）才走這裡。新產出不合矩陣
        # → 不取代：判定補記在舊 manifest 上（觀測欄位 5.G），
        # 舊成品原封不動、函式直接結束。
        replacement_info: dict[str, Any] | None = None
        if replace_ctx is not None:
            _old_payload = load_json(pending_dir / "news.json")
            _old_manifest = replace_ctx["manifest"]
            if isinstance(_old_payload, dict):
                _o_tw, _o_intl = manifest_counts(_old_payload)
                _o_deg = int(_old_payload.get("degradedCount") or 0)
            else:
                _o_tw = int(_old_manifest.get("selectedTaiwan") or 0)
                _o_intl = int(_old_manifest.get("selectedInternational") or 0)
                _o_deg = int(_old_manifest.get("degradedCount") or 0)
            _n_tw, _n_intl = manifest_counts(payload)
            _old_info = {"slim": True, "taiwan": _o_tw,
                         "international": _o_intl, "degraded": _o_deg}
            _new_info = {"slim": bool(payload.get("slimMode")),
                         "taiwan": _n_tw, "international": _n_intl,
                         "degraded": int(payload.get("degradedCount") or 0)}
            _replace, _reason = replacement_decision(_old_info, _new_info)
            replacement_info = {
                "replaced": _replace, "reason": _reason,
                "old": _old_info, "new": _new_info,
                "decidedAt": (now or dt.datetime.now(TZ_TPE)).isoformat(
                    timespec="seconds"),
            }
            if not _replace:
                _annotate_manifest_decision(pending_dir, replacement_info)
                print(f"INFO: 新產出未取代待發區精簡成品（{_reason}），保留舊版。")
                return 0

        # 已切換保護複查（F9・Claude 必修 2）：取代路徑的產稿
        # 可能耗時數分鐘，產稿前的「未被取用」檢查不足以保證
        # 寫入當下仍未被取用——寫入段開始前（備份之前）再查
        # 一次；已被 switch 取用 → 放棄取代、不動 pending、
        # 回傳 0 並把原因補記在 manifest（觀測欄位）。
        # 「已取用不可取代」的完整保證鏈：pending_slot_state
        # 的 switched 判定（他版次已切換未清直接清槽）＋產稿
        # 前 _pending_already_switched 檢查（本版次）＋此處寫
        # 入前複查＋prepare workflow 的 concurrency 群組與準
        # 備 05:13／05:43／06:13、切換 06:47／06:57 時段不重
        # 疊（workflow 證據）。
        if replace_ctx is not None:
            _fresh_manifest = load_json(pending_dir / "manifest.json")
            if _pending_already_switched(root, _fresh_manifest):
                _annotate_manifest_decision(pending_dir, {
                    "replaced": False,
                    "reason": "產稿期間待發成品已被 switch 取用，"
                              "放棄取代",
                    "decidedAt": (now or dt.datetime.now(TZ_TPE)).isoformat(
                        timespec="seconds"),
                })
                print("INFO: 待發區精簡成品在產稿期間已被切換取用，"
                      "放棄取代、保留原成品。")
                return 0

        # 覆寫待發區前的保險（規格 5.D 原子替換）：state ==
        # own（槽位已有本版成品，含不完整重產與矩陣核准的取
        # 代）時先備份；寫入段中途失敗 → 還原，舊成品完整保留
        # 且仍通過 pending_product_ok。其他 state 槽位本就沒
        # 有本版成品（force 人工強制亦同），不備份、行為與現
        # 行一致。
        backup_dir: Path | None = None
        if state == "own":
            backup_dir = _snapshot_pending(pending_dir)
        committed = False
        restore_ok = True
        try:
            pending_dir.mkdir(parents=True, exist_ok=True)
            file_entries: dict[str, Any] = {}
            for name in DATA_FILES:
                required = name in REQUIRED_FILES
                source = staging / name
                if not source.exists():
                    if required:
                        raise _PrepareCommitFail(
                            f"管線未產出必要資料檔 {name}，待發區不更新")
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
            if replacement_info is not None:
                # 取代成立：判定與新舊摘要記進新 manifest（5.G）。
                manifest["replacement"] = replacement_info
            # manifest 最後寫：它存在就代表成品完整（切換端以它為準）。
            atomic_write_json(pending_dir / "manifest.json", manifest)
            print(f"PASS: 待發成品已就緒：{date_str} {slot}"
                  f"（台灣 {manifest['selectedTaiwan']} 則、"
                  f"國際 {manifest['selectedInternational']} 則、"
                  f"降級 {manifest['degradedCount']} 則），等待切換。")
            committed = True
            return 0
        except _PrepareCommitFail as exc:
            if backup_dir is not None:
                restore_ok = _restore_pending(pending_dir, backup_dir)
                if restore_ok:
                    print(f"FAIL: {exc}；待發區已還原為覆寫前的成品。")
                else:
                    print(f"FAIL: {exc}；待發區還原失敗，"
                          "備份保留在 pending/.backup。")
            else:
                print(f"FAIL: {exc}")
            return 1
        except BaseException:
            # F2(a)：KeyboardInterrupt／SystemExit 也要先還原
            # 再拋——舊行為只接 Exception，這兩種中斷會留下混
            # 版 pending 且 finally 還把備份刪掉。
            if backup_dir is not None:
                restore_ok = _restore_pending(pending_dir, backup_dir)
            raise
        finally:
            # F2(b)：備份只在「提交成功」或「還原成功」後才
            # 刪；還原失敗 → 保留 .backup 並醒目警告，那是待
            # 發區最後一份完整資料。
            if backup_dir is not None:
                if committed or restore_ok:
                    shutil.rmtree(backup_dir, ignore_errors=True)
                else:
                    print("WARN: 待發區還原失敗，備份保留在 "
                          "pending/.backup，請勿刪除、請人工處理。")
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
