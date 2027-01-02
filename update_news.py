#!/usr/bin/env python3
"""TransBrief automated news updater with v1beta model discovery and 404 diagnostics."""

from __future__ import annotations

import datetime as dt
import copy
import email.utils
import gzip
import heapq
import html
import itertools
import json
import unicodedata
import os
import random
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import draft_repair
import edition_ops
import fact_gate
import stockpile
from redesign_rules import (MAX_PER_ZONE_CATEGORY, MAX_PER_ZONE_SOURCE,
                            PUBLICATION_RULES,
                            count_unproven_international,
                            impact_has_concrete_path as
                            shared_impact_has_concrete_path,
                            normalize_zh_numbers,
                            story_id as shared_story_id,
                            story_key as shared_story_key,
                            taiwan_relation_score as
                            shared_taiwan_relation_score,
                            zone_concentration_errors)

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
MAX_RETRIES = 2
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}
TZ_TPE = dt.timezone(dt.timedelta(hours=8))
DISCOVERED_MODELS: list[str] = []
MAX_FALLBACK_STORIES = 6  # 補位工具函式上限（防護用）；2026-12-26 彈性門檻起，正式出刊路徑不再以歷史舊稿補位湊數，改以每區最低 ZONE_STORY_MIN 則判定
TAIWAN_SOURCE_IDS = {"tw_ey", "moea", "nstc", "moa", "mol", "mohw", "moe",
                     "motc", "moi", "fsc", "cbc", "cdc", "mof", "cwa", "boca"}
TAIWAN_CANDIDATE_RESERVE = 12  # 台灣候選保留配額，不被 42 則總上限截斷
SOURCE_EN_NAMES = {
    "tw_ey": "Executive Yuan", "moea": "Ministry of Economic Affairs",
    "nstc": "National Science and Technology Council",
    "moa": "Ministry of Agriculture", "mol": "Ministry of Labor",
    "mohw": "Ministry of Health and Welfare", "moe": "Ministry of Education",
    "nasa": "National Aeronautics and Space Administration",
    "eu_commission": "European Commission",
    "state_dept": "U.S. Department of State",
    "noaa": "National Oceanic and Atmospheric Administration",
    "dol": "U.S. Department of Labor", "govuk": "United Kingdom Government",
    "global_voices": "Global Voices",
    "beehive": "New Zealand Government",
    "boca": "Bureau of Consular Affairs, Ministry of Foreign Affairs",
    "jma": "Japan Meteorological Agency",
    "mlit": "Ministry of Land, Infrastructure, Transport and Tourism",
    "mhlw": "Ministry of Health, Labour and Welfare",
    "caa_jp": "Consumer Affairs Agency",
    "ecdc": "European Centre for Disease Prevention and Control",
    "fda": "U.S. Food and Drug Administration",
    "cpsc": "U.S. Consumer Product Safety Commission",
    "fsa": "Food Standards Agency",
    "treasury": "U.S. Department of the Treasury",
    "mof_jp": "Ministry of Finance",
    "ecb": "European Central Bank",
    "eea": "European Environment Agency",
    "dfe": "Department for Education",
    "dcms": "Department for Culture, Media and Sport",
    "nsf": "National Science Foundation",
    "jp_sports": "Japan Sports Agency",
    "bunka": "Agency for Cultural Affairs",
    "bpa": "Federal Government of Germany",
}
SOURCE_ZH_NAMES = {
    "tw_ey": "行政院", "moea": "經濟部", "nstc": "國家科學及技術委員會",
    "moa": "農業部", "mol": "勞動部", "mohw": "衛生福利部", "moe": "教育部",
    "nasa": "美國國家航空暨太空總署", "state_dept": "美國國務院",
    "eu_commission": "歐盟執委會",
    "noaa": "美國國家海洋暨大氣總署", "dol": "美國勞工部",
    "govuk": "英國政府", "global_voices": "全球之聲",
    "beehive": "紐西蘭政府",
    "boca": "外交部領事事務局", "jma": "日本氣象廳",
    "mlit": "日本國土交通省", "mhlw": "日本厚生勞動省",
    "caa_jp": "日本消費者廳", "ecdc": "歐洲疾病預防控制中心",
    "fda": "美國食品藥物管理局", "cpsc": "美國消費品安全委員會",
    "fsa": "英國食品標準局",
    "treasury": "美國財政部", "mof_jp": "日本財務省",
    "ecb": "歐洲中央銀行",
    "eea": "歐洲環境署", "dfe": "英國教育部",
    "dcms": "英國文化媒體體育部", "nsf": "美國國家科學基金會",
    "jp_sports": "日本體育廳", "bunka": "日本文化廳",
    "bpa": "德國聯邦政府",
}

def zone_of_story(story: dict) -> str:
    """Derive zone from trusted source fields before any stored zone.

    Candidate/archive records carry sourceId and region from the source
    catalogue.  Those fields outrank a model- or archive-supplied zone so a
    forged zone cannot manufacture a 7+7 edition.  The stored zone is only
    a fallback for synthetic/legacy records without source provenance.
    """
    source_id = str(
        story.get("sourceId")
        or (story.get("source") or {}).get("id")
        or ""
    ).strip()
    region = str(story.get("region") or "").strip().upper()
    if source_id in TAIWAN_SOURCE_IDS or region == "TW":
        return "taiwan"
    if region:
        return "international"
    if story.get("zone") in ("taiwan", "international"):
        return story["zone"]
    return "international"
GEMINI_TIME_BUDGET_SECONDS = 12 * 60
SOURCE_FETCH_BUDGET_SECONDS = 3 * 60


# ── 精簡收斂（八項優化第 4 項・設計草案 v2.1 定版規格 5.A／5.E）──
# 把「寫稿預算耗盡時管線的收斂行為」定版：任一區 deadline 到點
# 且工作未完 → 該區進入精簡收斂（鎖定不解除）：不再發起新的模型
# 呼叫（寫稿 attempts、修復階段 2 的新輪次、重寫內部重試的下一
# 試），已在途呼叫的成果照常過出生閘門驗收，修復階段 1（零呼叫）
# 照常做完。W 維持 720 秒、兩區切分（台灣 360／國際截止 720、
# 台灣沒用完自動流給國際）不動；本物件是附加層，不取代既有檢查
# （720 總預算、每區 attempts 上限、單次呼叫 45 秒、退避鉗制全
# 部保留）。開關 TRANSBRIEF_SLIM_MODE 的值（strip+lower）在
# {off,0,false,no} → 本案全部新行為停用（F1 統一語意，與
# prepare_edition 同一套）；TRANSBRIEF_SLIM_WRITE_BUDGET_SECONDS
# 可覆寫 W（僅開關開啟時生效，預設 720、上限夾制 720——只准
# 收緊不准放寬，F11；累積觸發紀錄後再評估）。

# 開關關閉值集合（F1・三方審查共識）：update_news 與
# prepare_edition 兩支程式語意必須一致——值（strip+lower）在
# 此集合 → 關閉；其餘（含未設定、空字串）→ 開啟。
_SLIM_OFF_VALUES = frozenset({"off", "0", "false", "no"})


def _slim_enabled() -> bool:
    return os.environ.get(
        "TRANSBRIEF_SLIM_MODE", "").strip().lower() not in (
        _SLIM_OFF_VALUES)


def _slim_write_budget_seconds() -> int:
    raw = os.environ.get(
        "TRANSBRIEF_SLIM_WRITE_BUDGET_SECONDS", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            # 夾制（F11・Claude 建議）：本案設定只允許收緊、
            # 不允許突破既有上限——大於 720 一律夾回 720，
            # 避免設定誤植把寫稿預算放大到既有檢查之外。
            return min(value, GEMINI_TIME_BUDGET_SECONDS)
    return GEMINI_TIME_BUDGET_SECONDS


class SlimDeadline:
    """精簡收斂的單一 deadline 物件（規格 5.E）。

    逐區鎖定：台灣區 deadline＝started＋W/2、國際區＝started＋W
    （與既有切分同值）。check(zone, phase) 在該區到點時鎖定該區
    收斂並記錄第一觸發（時間／階段／原因碼／當下兩區稿數快照）；
    鎖定後不解除、副作用只執行一次。now == deadline 視同到點
    （邊界取「不發」側，規格 5.H）。
    slimMode 為真條件（規格 5.D）：任一區收斂且真的壓掉 ≥1 次
    呼叫或 ≥1 則重寫（suppressed_calls／suppressed_rewrites）。
    閘本身拋例外 → fail-open 一次：記 deadline_fallback 後本
    run 餘下不再諮詢時鐘、以既有檢查為準；已鎖定的區不解鎖；
    例外捕捉只限閘檢查本身，不吞業務例外。
    """

    def __init__(self, started: float, budget_seconds: int,
                 *, enabled: bool = True,
                 clock: Any = None) -> None:
        self._clock = clock or time.monotonic
        self.started = float(started)
        self.budget_seconds = int(budget_seconds)
        self.enabled = bool(enabled)
        self.overall_deadline = self.started + self.budget_seconds
        self.zone_deadlines = {
            "taiwan": min(self.overall_deadline,
                          self.started + self.budget_seconds / 2),
            "international": self.overall_deadline,
        }
        self.zone_counts: dict[str, int] = {"taiwan": 0, "international": 0}
        self.converged_zones: set[str] = set()
        self.triggers: dict[str, dict[str, Any]] = {}
        self.first_trigger: dict[str, Any] | None = None
        self.fallback_used = False
        self.fallback_error = ""
        self.suppressed_calls = 0
        self.suppressed_rewrites = 0
        # 無進展停止（步驟 3 填）：{zone: {"triggered": bool,
        # "finalStreak": int, "stoppedAtAttempt": int | None}}
        self.no_progress: dict[str, dict[str, Any]] = {}

    def zone_deadline(self, zone: str) -> float:
        return self.zone_deadlines.get(zone, self.overall_deadline)

    def converged_for(self, zone: str) -> bool:
        return zone in self.converged_zones

    @property
    def converged(self) -> bool:
        return bool(self.converged_zones)

    def _fallback(self, exc: Exception) -> None:
        """閘故障 fail-open（只觸發一次）：記一筆警告後，本 run
        餘下以既有檢查為準，不再諮詢時鐘。"""
        if self.fallback_used:
            return
        self.fallback_used = True
        self.fallback_error = repr(exc)
        print(f"WARN: 精簡收斂時間閘檢查失敗（{exc}），本 run 退回"
              "既有預算檢查（deadline_fallback），不再諮詢時間閘",
              flush=True)

    def check(self, zone: str, phase: str) -> bool:
        """該區是否已進入精簡收斂（到點則在此鎖定）。phase 為
        "write"（寫稿）或 "repair"（修復），決定原因碼。"""
        if zone in self.converged_zones:
            return True
        if not self.enabled or self.fallback_used:
            return False
        try:
            now = float(self._clock())
        except Exception as exc:
            self._fallback(exc)
            return False
        if now < self.zone_deadline(zone):
            return False
        trigger = {
            "zone": zone,
            "phase": phase,
            "reason": ("repair_deadline" if phase == "repair"
                       else "write_deadline"),
            "elapsedSeconds": round(now - self.started, 1),
            "overshootSeconds": round(now - self.zone_deadline(zone), 1),
            "zoneCounts": dict(self.zone_counts),
        }
        self.converged_zones.add(zone)
        self.triggers[zone] = trigger
        if self.first_trigger is None:
            self.first_trigger = trigger
        print(
            f"INFO: 精簡收斂觸發：{zone} 區於 {phase} 階段到點"
            f"（{trigger['reason']}，已啟動 "
            f"{trigger['elapsedSeconds']} 秒），本區停止新的模型呼叫",
            flush=True)
        return True

    def note_suppressed_call(self) -> None:
        self.suppressed_calls += 1

    def note_suppressed_rewrite(self, count: int = 1) -> None:
        self.suppressed_rewrites += int(count)

    def summary(self) -> dict[str, Any]:
        """收斂觀測彙總（規格 5.G）：供 call_model 回傳與出刊
        紀錄／news.json 旗標（步驟 4 接線）消費。slimMode 依
        5.D 為真條件（收斂且真的壓掉呼叫或重寫）判定。"""
        trigger = self.first_trigger or {}
        overshoot = max(
            (t["overshootSeconds"] for t in self.triggers.values()),
            default=0.0)
        return {
            "enabled": self.enabled,
            "budgetSeconds": self.budget_seconds,
            "slimMode": bool(
                self.converged_zones
                and (self.suppressed_calls > 0
                     or self.suppressed_rewrites > 0)),
            "converged": self.converged,
            "convergedZones": sorted(self.converged_zones),
            "reason": trigger.get("reason"),
            "phase": trigger.get("phase"),
            "zone": trigger.get("zone"),
            "triggeredElapsedSeconds": trigger.get("elapsedSeconds"),
            "overshootSeconds": overshoot,
            "zoneCountsAtTrigger": trigger.get("zoneCounts"),
            "zoneCountsFinal": dict(self.zone_counts),
            "suppressedCalls": self.suppressed_calls,
            "suppressedRewrites": self.suppressed_rewrites,
            "zoneTriggers": {
                zone: {
                    "reason": t["reason"], "phase": t["phase"],
                    "elapsedSeconds": t["elapsedSeconds"],
                    "overshootSeconds": t["overshootSeconds"],
                    "zoneCounts": t["zoneCounts"],
                }
                for zone, t in self.triggers.items()
            },
            "noProgress": {
                zone: dict(state)
                for zone, state in self.no_progress.items()
            },
            "fallback": self.fallback_used,
            "fallbackError": self.fallback_error,
        }
SOURCE_HEALTH: dict[str, dict[str, Any]] = {}
GEMINI_STATS = {"calls": 0, "429": 0, "503": 0}
DEDUP_STATS = {"blocked": 0, "event_updates": 0}

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
NEWS_JSON_PATH = (PUBLIC_DIR / "news.json") if (PUBLIC_DIR / "news.json").exists() else (ROOT_DIR / "news.json")
ARCHIVE_JSON_PATH = (
    (PUBLIC_DIR / "news_archive.json") if (PUBLIC_DIR / "news_archive.json").exists() else (ROOT_DIR / "news_archive.json")
)
STOCKPILE_JSON_PATH = (
    (PUBLIC_DIR / "stockpile.json") if (PUBLIC_DIR / "stockpile.json").exists() else (ROOT_DIR / "stockpile.json")
)
# 本輪庫存讀取是否失敗（壞檔／IO 錯誤）：_load_stockpile 設定。
# 為 True 時結算段必須跳過 stockpile.json 寫回——讀到的 [] 不是真的
# 空庫存，寫回去會把原檔蓋掉（備份已改名留證）。三方審查 F4/F7。
STOCKPILE_LOAD_FAILED = False

# 預排發布「準備模式」（2026-12-27）：環境變數 TRANSBRIEF_DATA_DIR 指定時，
# 三個資料檔改讀寫該目錄——成品先在暫存區產生並驗證，通過後才由
# prepare_edition.py 收進 pending/ 待發區；正式版檔案完全不碰。
# 一鍵停發仍看 repo 根目錄（safeguards.kill_switch_on(ROOT_DIR)），不受影響。
_DATA_DIR_OVERRIDE = os.environ.get("TRANSBRIEF_DATA_DIR", "").strip()
if _DATA_DIR_OVERRIDE:
    _DATA_DIR = Path(_DATA_DIR_OVERRIDE)
    NEWS_JSON_PATH = _DATA_DIR / "news.json"
    ARCHIVE_JSON_PATH = _DATA_DIR / "news_archive.json"
    STOCKPILE_JSON_PATH = _DATA_DIR / "stockpile.json"

# 內部暫存區（2026-12-28 站主拍板）：被編輯驗證擋下的稿子不再憑空
# 消失，存進 holding/holding.json（網站建置不讀、讀者看不到），之後
# 版次的換選與人工組版可撈回（撈回仍須過完整驗證才准刊）。
# 保留上限：savedAt 起算 48 小時（2026-12-31 設計書 v2 改實算，
# 不用日期相減）、總量最多 HOLDING_MAX_ENTRIES 則，舊的先淘汰；
# 已刊過的稿子不進暫存。
HOLDING_DIR = ROOT_DIR / "holding"
HOLDING_JSON_PATH = HOLDING_DIR / "holding.json"
HOLDING_MAX_ENTRIES = 60
HOLDING_RETENTION_HOURS = 48
# 暫存原因類別（2026-12-29 早驗 v2 修訂）：composition_overflow＝配比
# 擠掉、稿本身合格，可直接撈回；evidence_hollow＝證據／路徑問題，
# 撈回仍會被同一套驗證擋下，禁止直接撈回（load_holding_candidates
# 排除），只能等新素材或由定點補稿的新稿取代。舊條目無 reasonClass
# 欄位時視為可撈回（向後相容）。
HOLDING_CLASS_COMPOSITION = "composition_overflow"
HOLDING_CLASS_EVIDENCE = "evidence_hollow"
EARLY_EVIDENCE_REASON = "early_evidence_hollow"

# 出刊紀錄與持久化包（2026-12-31 設計書 v2）：每版一檔獨立紀錄，
# 目錄錨在 repo 根目錄（與 holding 同層級；準備模式下同樣落在根目錄
# 工作區，由 workflow 保存步驟收送，不進 pending 待發成品）。
EDITION_RECORDS_DIR = ROOT_DIR / "edition_records"

# 單則淘汰原因代碼（設計書 v2 設計二 (a)）：新條目一律帶碼，判定與
# 統計只看代碼；reasonClass 改由代碼對映產生（相容欄位）。
# 多重原因時只記優先順序最高者（先擋先記、硬性失效優先、配比最後）。
REASON_CODE_PRIORITY = (
    "DUPLICATE", "STALE", "SRC_DEAD", "LINK_DEAD", "MODEL_FORMAT",
    "ZH_FIELD", "EN_FIELD", "CAT_MISMATCH", "EVIDENCE",
    "CAT_OVER", "SRC_OVER", "ZERO_OVER", "OTHER",
)
REASON_CODES = frozenset(REASON_CODE_PRIORITY)
# 代碼 → reasonClass 對映：證據類歸 evidence_hollow（禁直接撈回），
# 其餘（含配比類與欄位類）歸 composition_overflow。
_REASON_CODE_CLASS = {code: HOLDING_CLASS_COMPOSITION
                      for code in REASON_CODE_PRIORITY}
_REASON_CODE_CLASS["EVIDENCE"] = HOLDING_CLASS_EVIDENCE

# 整版失敗代碼（設計書 v2 設計二 (b)）：整版中止不產生單則淘汰
# 紀錄，改在該版紀錄檔記 editionFailureCode。
EDITION_FAILURE_CODES = frozenset({
    "CONTINENT_FAIL", "COUNT_BELOW_FLOOR", "VALIDATION_FAIL",
    "EXCEPTION_ABORT", "PYTHON_NOT_STARTED", "RECORD_WRITE_FAILED",
    # 系統性事實失敗整版停發（2027-01-01 定案版第 7 步補修）。
    "SYSTEMIC_FACT_FAIL",
})

# 階段耗時鍵集合（設計書 v2 設計三）：固定六段，不增減。
STAGE_TIMING_KEYS = (
    "fetch", "writing", "earlyCheckRescue", "validation", "build",
    "publish",
)

# holding 生命週期事件（EXPIRED）：save_to_holding 清理時 append，
# main() 收尾時收進該版紀錄檔（只記在紀錄、不另存檔）。
HOLDING_LIFECYCLE_EVENTS: list[dict[str, Any]] = []
# 寫稿層逐則攔截紀錄（_normalized_model_story 擋下時 append），
# main() 收尾時收進該版紀錄的淘汰清單。
WRITING_REJECTIONS: list[dict[str, Any]] = []
# 最小事實關發現紀錄（定案版設計五）：擋下與只記錄的都收，
# main() 收尾時收進該版紀錄的 factGateFindings／factGateSummary，
# 供試跑期量測誤判率。
FACT_GATE_FINDINGS: list[dict[str, Any]] = []
# 寫稿淘汰明細（定案版設計三・第 5 步）：_normalized_model_story
# 每次擋下時與 WRITING_REJECTIONS 同步 append 一筆含欄位／子類／
# 證據的明細，供 collect_zone 的修復鏈（直修→影響判定→重寫→
# 淘汰分流）認領；WRITING_REJECTIONS 原格式不變。
DRAFT_REJECTION_DETAILS: list[dict[str, Any]] = []
# 帶錯重寫修復事件（第 5 步）：修復階段 append，main() 收尾時
# 切片彙總進該版紀錄的 draftRepairSummary。
DRAFT_REPAIR_EVENTS: list[dict[str, Any]] = []

# 國際區「未證明與台灣有關」則數上限：單一出處 =
# redesign_rules.PUBLICATION_RULES["max_no_relation"]（2027-01-01
# 定案版第 1 步收斂：舊制 validate 用 3、publish_gate 用 2 雙制
# 並存，是 2027-01-01 早版整版被自家門檻殺掉的原因之一；定案
# 統一為 2，計數走 count_unproven_international 單一函式）。
MAX_NO_TAIWAN_RELATION = PUBLICATION_RULES["max_no_relation"]
PUBLISH_GATE_MAX_NO_RELATION = PUBLICATION_RULES["max_no_relation"]
# NASA 每版最多一則：單一出處 = PUBLICATION_RULES["max_nasa_per_edition"]
# （2027-01-01 三方審查修正 A5 收斂：原散在組版預檢／早驗／救援／最終
# 檢查四處寫死 >1，改讀本常數；池子層與寫稿提示的「累積時 >=1 就停」
# 是選稿層節流、語意不同，不在此收斂範圍）。
MAX_NASA_PER_EDITION = PUBLICATION_RULES["max_nasa_per_edition"]


class ImpactCountError(RuntimeError):
    """國際區「未證明與台灣有關」則數超過上限（換選修法的觸發點）。"""

# 連結網域白名單：只控制原文連結可指向哪些網域，不代表授權狀態。
# 授權分級見 SOURCE_LICENSE_METADATA；紅燈來源已於 2026-12-24 移除
# （RNZ、BBC、ABC Australia、澳洲衛生部、巴西 gov.br）；
# UN News 於 2026-12-24 移除（站主決定不寄通知聯合國）；
# VOA 於 2026-12-25 移除（官方條款限個人非商業使用）。
# Wikinews 於 2026-12-27 移除（全站約 2026-05 起關閉唯讀、產量 0）；
# 同日收錄 EU 執委會 Press Corner（綠燈 CC BY 4.0），目錄對齊驗證版。
ALLOWED_SOURCE_HOSTS: set[str] = {
    "www.nasa.gov", "nasa.gov",
    "www.state.gov", "state.gov",
    "ec.europa.eu", "commission.europa.eu",
    "www.ey.gov.tw", "ey.gov.tw",
    "www.moea.gov.tw", "moea.gov.tw",
    "www.nstc.gov.tw", "nstc.gov.tw",
    "www.noaa.gov", "noaa.gov",
    "www.beehive.govt.nz", "beehive.govt.nz",
    "www.moa.gov.tw", "moa.gov.tw",
    "www.mol.gov.tw", "mol.gov.tw",
    "www.mohw.gov.tw", "mohw.gov.tw",
    "www.moe.gov.tw", "moe.gov.tw", "www.edu.tw", "edu.tw",
    "www.motc.gov.tw", "motc.gov.tw",
    "www.moi.gov.tw", "moi.gov.tw",
    "www.fsc.gov.tw", "fsc.gov.tw",
    "www.cbc.gov.tw", "cbc.gov.tw",
    "www.cdc.gov.tw", "cdc.gov.tw",
    "www.mof.gov.tw", "mof.gov.tw",
    # 氣象署公開頁（警特報頁 www.cwa.gov.tw、地震報告頁 scweb.cwa.gov.tw）；
    # 開放資料 API 主機 opendata.cwa.gov.tw 只作後台抓取，絕不列入
    # 原文連結白名單（API 網址含金鑰，外洩即出事）。
    "www.cwa.gov.tw", "cwa.gov.tw", "scweb.cwa.gov.tw",
    "www.mod.go.jp", "mod.go.jp",
    # 2026-12-28 擴池第三批：領事局（boca.gov.tw）與日本氣象廳電文
    # 主機（www.data.jma.go.jp；JMA 電文 XML 即官方原文文件、網址不含
    # 任何金鑰，與 CWA API 主機的情形不同，得列入原文連結白名單）。
    "www.boca.gov.tw", "boca.gov.tw",
    "www.data.jma.go.jp", "data.jma.go.jp",
    # 2026-12-28 擴池第二批・批次 A 七源的原文主機（FSA 警示頁在
    # alerts.food.gov.uk；CPSC 召回內頁在 www.cpsc.gov）。
    "www.mlit.go.jp", "mlit.go.jp",
    "www.mhlw.go.jp", "mhlw.go.jp",
    "www.caa.go.jp", "caa.go.jp",
    "www.ecdc.europa.eu", "ecdc.europa.eu",
    "www.fda.gov", "fda.gov",
    "www.cpsc.gov", "cpsc.gov",
    "alerts.food.gov.uk",
    "home.treasury.gov", "treasury.gov",
    "www.mof.go.jp", "mof.go.jp",
    "www.ecb.europa.eu", "ecb.europa.eu",
    "www.eea.europa.eu", "eea.europa.eu",
    "www.nsf.gov", "nsf.gov",
    "www.mext.go.jp", "mext.go.jp",
    "www.bunka.go.jp", "bunka.go.jp",
    "www.bundesregierung.de", "bundesregierung.de",
    "www.dol.gov", "dol.gov",
    "www.gov.uk", "gov.uk",
    "globalvoices.org", "www.globalvoices.org", "zht.globalvoices.org",
}

# 紅燈（禁止公開聚合）來源：發布門檻硬擋，補位也不得再用。
RED_LICENSE_SOURCE_IDS = {
    "bbc_china", "bbc_europe", "bbc_africa", "rnz_oceania",
    "abc_oceania", "au_health_oceania", "br_planalto", "br_mdic",
    "un_news", "un_europe", "un_africa", "voa",
}
RED_LICENSE_HOSTS = {
    "bbc.com", "bbc.co.uk", "bbci.co.uk", "feeds.bbci.co.uk",
    "rnz.co.nz", "abc.net.au", "health.gov.au", "gov.br",
    "news.un.org", "un.org", "voanews.com",
}

SOURCE_CATALOG: list[dict[str, str]] = [
    {"id": "tw_ey", "name": "行政院", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3"},
    {"id": "nasa", "name": "NASA", "category": "space", "region": "US", "continent": "North America", "url": "https://www.nasa.gov/news-release/feed/"},
    {"id": "state_dept", "name": "U.S. Department of State", "category": "diplomacy", "region": "US", "continent": "North America", "url": "https://www.state.gov/rss-feed/press-releases/feed/"},
    {"id": "noaa", "name": "NOAA", "category": "science", "region": "US", "continent": "North America", "url": "https://www.noaa.gov/rss.xml"},
    {"id": "dol", "name": "U.S. Department of Labor", "category": "economy", "region": "US", "continent": "North America", "url": "https://www.dol.gov/rss/releases.xml"},
    {"id": "govuk", "name": "GOV.UK", "category": "europe", "region": "GB", "continent": "Europe", "url": "https://www.gov.uk/search/news-and-communications.atom"},
    # Added 2026-12-27（目錄對齊驗證版）：EU 執委會 Press Corner，
    # 接法照驗證版 sources.json 的 eu_commission（RSS、國際區、
    # 綠燈 CC BY 4.0，第三方素材除外）。
    {"id": "eu_commission", "name": "European Commission", "category": "europe", "region": "EU", "continent": "Europe", "url": "https://ec.europa.eu/commission/presscorner/api/rss?language=en"},
    {"id": "global_voices", "name": "Global Voices", "category": "world", "region": "GLOBAL", "continent": "Global", "url": "https://globalvoices.org/feed/"},
    {"id": "beehive", "name": "Beehive (New Zealand Government)", "category": "oceania", "region": "NZ", "continent": "Oceania", "url": "https://www.beehive.govt.nz/rss.xml"},
    {"id": "moea", "name": "經濟部", "category": "economy", "region": "TW", "continent": "Asia", "url": "https://www.moea.gov.tw/Mns/populace/news/NewsRSSdetail.aspx?Kind=1"},
    {"id": "moa", "name": "農業部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.moa.gov.tw/open_data.php?format=rss&func=news_agri"},
    {"id": "nstc", "name": "國家科學及技術委員會", "category": "science", "region": "TW", "continent": "Asia", "url": "https://www.nstc.gov.tw/nstc/rss/news"},
    # Added 2026-12-24: four Taiwan sources could not fill 台灣7 when
    # 經濟部 403s and 國科會 is stale; these three ministry feeds were
    # verified live with fresh (<48h) items the same evening.
    {"id": "mol", "name": "勞動部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.mol.gov.tw/1607/1632/1633/RssList"},
    {"id": "mohw", "name": "衛生福利部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.mohw.gov.tw/rss-16-1.html"},
    {"id": "moe", "name": "教育部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.moe.gov.tw/Rss_News.aspx?n=9E7AC85F1954DDA8"},
    # Added 2026-12-26（擴池第一批，站主批准；授權查證報告
    # 2026-12-26-TransBrief擴池第一批查證報告.md，六個全綠燈）：
    # 交通部/內政部/金管會 feed 已驗證；央行/疾管署無新聞 RSS、
    # 日本防衛省只有索引頁，三者走 HTML 列表頁解析（fetch=html_list）。
    {"id": "motc", "name": "交通部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.motc.gov.tw/ch/app/rss/News"},
    {"id": "moi", "name": "內政部", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.moi.gov.tw/OpenData.aspx?SN=76F358C679FAD4CF"},
    {"id": "fsc", "name": "金融監督管理委員會", "category": "economy", "region": "TW", "continent": "Asia", "url": "https://www.fsc.gov.tw/RSS/Messages?serno=201202290009&language=chinese"},
    {"id": "cbc", "name": "中央銀行", "category": "economy", "region": "TW", "continent": "Asia", "url": "https://www.cbc.gov.tw/tw/lp-302-1.html", "fetch": "html_list", "list_style": "cbc"},
    {"id": "cdc", "name": "疾病管制署", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.cdc.gov.tw/Bulletin/List/MmgtpeidAR5Ooai4-fgHzQ", "fetch": "html_list", "list_style": "cdc"},
    # Added 2026-12-26（擴池第二批，站主批准「8 個全收」）：財政部授權
    # 綠燈（政府資料開放授權條款第 1 版）；RSS 頁 JS 驅動、舊 feed 404，
    # 改走官網「本部新聞」HTML 列表頁（伺服器端渲染，已實測可用）。
    {"id": "mof", "name": "財政部", "category": "economy", "region": "TW", "continent": "Asia", "url": "https://www.mof.gov.tw/multiplehtml/384fb3077bb349ea973e7fc6f13b6974", "fetch": "html_list", "list_style": "mof"},
    # Added 2026-12-27（氣象署收錄，站主交辦；授權查證綠燈——政府資料
    # 開放授權條款第 1 版，平臺使用規範確認可商用、需顯名聲明）：
    # 不是 RSS，是開放資料 API（JSON），走 fetch=cwa_api 自訂抓取；
    # 金鑰只從環境變數 CWA_API_KEY 讀（GitHub Secrets 注入 workflow），
    # 未設定時自動跳過、不報錯。收三組資料集：天氣警特報
    # W-C0033-002、颱風警報 W-C0034-001、顯著有感地震 E-A0015-001
    # （地震門檻：規模 5.0 以上或最大震度 4 級以上，見解析器）。
    # url 欄位是 API 基底網址（不含金鑰），只作抓取用，不是原文連結。
    {"id": "cwa", "name": "中央氣象署", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://opendata.cwa.gov.tw/api/v1/rest/datastore", "fetch": "cwa_api"},
    {"id": "japan_mod", "name": "日本防衛省", "category": "diplomacy", "region": "JP", "continent": "Asia", "url": "https://www.mod.go.jp/js/press/index-en.html", "fetch": "html_list", "list_style": "japan_mod"},
    # Added 2026-12-28（擴池第三批，站主批准；授權查證報告
    # 2026-12-28-國際來源擴充查證-外交部領事局與日本氣象廳.md）：
    # 領事局補「台灣旅客」官方角度（各國天災／安全警示），OGDL 第 1 版
    # 綠燈、標準 RSS；JMA 補日本天災第一手（大雪／颱風／地震／火山），
    # Public Data License 1.0 綠燈，走專用 fetch=jma_feed（只走官方
    # XML feed、只轉述不自發警報、日文由編輯端翻譯整理，條件見解析器）。
    {"id": "boca", "name": "外交部領事事務局", "category": "taiwan", "region": "TW", "continent": "Asia", "url": "https://www.boca.gov.tw/rss-56-1.xml"},
    {"id": "jma", "name": "日本氣象廳", "category": "science", "region": "JP", "continent": "Asia", "url": "https://www.data.jma.go.jp/developer/xml/feed/extra_l.xml", "fetch": "jma_feed"},
    # 國際擴充第二批・批次 A（2026-12-28 站主核准，查證報告同日）：先補
    # 交通／氣象／健康食安盲區。DOT 與 KMA 實測抓取路線受阻（Akamai 403／
    # 列表頁需 JS），證據與後續路線寫在批次報告，不在本批硬上。
    {"id": "mlit", "name": "日本國土交通省", "category": "world", "region": "JP", "continent": "Asia", "url": "https://www.mlit.go.jp/report/press/index.html", "fetch": "html_list", "list_style": "mlit"},
    {"id": "mhlw", "name": "日本厚生勞動省", "category": "science", "region": "JP", "continent": "Asia", "url": "https://www.mhlw.go.jp/stf/news.rdf"},
    {"id": "caa_jp", "name": "日本消費者廳", "category": "world", "region": "JP", "continent": "Asia", "url": "https://www.caa.go.jp/notice/release/", "fetch": "html_list", "list_style": "caa"},
    {"id": "ecdc", "name": "歐洲疾病預防控制中心", "category": "science", "region": "EU", "continent": "Europe", "url": "https://www.ecdc.europa.eu/en/taxonomy/term/1307/feed"},
    {"id": "fda", "name": "美國食品藥物管理局", "category": "science", "region": "US", "continent": "North America", "url": "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/recalls/rss.xml"},
    {"id": "cpsc", "name": "美國消費品安全委員會", "category": "world", "region": "US", "continent": "North America", "url": "https://www.saferproducts.gov/RestWebServices/Recall", "fetch": "cpsc_api"},
    {"id": "fsa", "name": "英國食品標準局", "category": "science", "region": "GB", "continent": "Europe", "url": "https://data.food.gov.uk/food-alerts/id?_sort=-created&_limit=20", "fetch": "fsa_api"},
    # 國際擴充第二批・批次 B（2026-12-28 站主核准）：財經三源。美國
    # 財政部查證報告所列 RSS 已 404，改用官方新聞稿列表頁（實測結構
    # 驗證）；法國政府 info.gouv.fr 對資料中心抓取回 403，與 DOT／KMA
    # 同列待議，不在本批。
    {"id": "treasury", "name": "美國財政部", "category": "economy", "region": "US", "continent": "North America", "url": "https://home.treasury.gov/news/press-releases", "fetch": "html_list", "list_style": "treasury"},
    {"id": "mof_jp", "name": "日本財務省", "category": "economy", "region": "JP", "continent": "Asia", "url": "https://www.mof.go.jp/english/news.rss"},
    {"id": "ecb", "name": "歐洲中央銀行", "category": "economy", "region": "EU", "continent": "Europe", "url": "https://www.ecb.europa.eu/rss/press.xml"},
    # 國際擴充第二批・批次 C（2026-12-28 站主核准）：其餘七源。
    # MEXT 本站列表無逐筆日期且會議噪音重、ILO 列表為 JS 渲染且無
    # feed/API 路線，兩者延後（證據在批次報告），不在本批。
    {"id": "eea", "name": "歐洲環境署", "category": "science", "region": "EU", "continent": "Europe", "url": "https://www.eea.europa.eu/en/newsroom/rss-feeds/eeas-press-releases-rss/rss.xml"},
    {"id": "dfe", "name": "英國教育部", "category": "world", "region": "GB", "continent": "Europe", "url": "https://www.gov.uk/search/news-and-communications.atom?organisations%5B%5D=department-for-education"},
    {"id": "dcms", "name": "英國文化媒體體育部", "category": "world", "region": "GB", "continent": "Europe", "url": "https://www.gov.uk/search/news-and-communications.atom?organisations%5B%5D=department-for-culture-media-and-sport", "title_keywords": ["sport", "football", "olympic", "paralympic", "athlete", "stadium", "tournament", "world cup", "rugby", "cricket", "tennis"]},
    {"id": "nsf", "name": "美國國家科學基金會", "category": "science", "region": "US", "continent": "North America", "url": "https://www.nsf.gov/news", "fetch": "html_list", "list_style": "nsf"},
    {"id": "jp_sports", "name": "日本體育廳", "category": "world", "region": "JP", "continent": "Asia", "url": "https://www.mext.go.jp/sports/b_menu/houdou/index.htm", "fetch": "html_list", "list_style": "jp_sports"},
    {"id": "bunka", "name": "日本文化廳", "category": "world", "region": "JP", "continent": "Asia", "url": "https://www.bunka.go.jp/koho_hodo_oshirase/hodohappyo/index.html", "fetch": "html_list", "list_style": "bunka"},
    {"id": "bpa", "name": "德國聯邦政府", "category": "diplomacy", "region": "DE", "continent": "Europe", "url": "https://www.bundesregierung.de/service/rss/breg-de/1151244/feed.xml"},
]


# 每個編輯區塊都有替補順序；某來源 403、逾時或 XML 失敗，就繼續下一個。
SOURCE_FALLBACK_GROUPS: dict[str, list[str]] = {
    "taiwan": ["tw_ey", "moea", "mol", "mohw", "moe", "nstc", "moa",
               "motc", "moi", "fsc", "cbc", "cdc", "mof", "cwa", "boca"],
    "asia": ["japan_mod", "jma", "mlit", "mhlw", "caa_jp", "mof_jp", "jp_sports", "bunka"],
    "china": ["global_voices"],
    "europe": ["govuk", "eu_commission", "ecdc", "fsa", "ecb", "eea", "dfe", "dcms", "bpa", "global_voices"],
    "africa": ["global_voices"],
    "north_america": ["state_dept", "noaa", "dol", "nasa", "fda", "cpsc", "treasury", "nsf"],
    "south_america": ["global_voices"],
    "oceania": ["beehive", "global_voices"],
}

# 每來源授權 metadata（2026-12-24 官方條款查證）。
# tier: green=可商用附標示；yellow=有限制（強制自撰摘要、不保留來源摘要原文）；
# red=禁止公開聚合（已移除，發布門檻硬擋）。
_TW_LICENSE = {
    "tier": "green", "license_name": "政府資料開放授權條款－第1版",
    "license_url": "https://data.gov.tw/license", "action": "publish",
}
SOURCE_LICENSE_METADATA: dict[str, dict[str, str]] = {
    "tw_ey": dict(_TW_LICENSE), "moea": dict(_TW_LICENSE),
    "mohw": dict(_TW_LICENSE), "moe": dict(_TW_LICENSE),
    # 2026-12-26 擴池第一批：同政府資料開放授權條款，查證報告確認綠燈。
    "motc": dict(_TW_LICENSE), "moi": dict(_TW_LICENSE),
    "fsc": dict(_TW_LICENSE), "cbc": dict(_TW_LICENSE),
    "cdc": dict(_TW_LICENSE),
    # 2026-12-26 擴池第二批：財政部同政府資料開放授權條款，查證報告確認綠燈。
    "mof": dict(_TW_LICENSE),
    # 2026-12-27 收錄：氣象署開放資料平臺使用規範明文依政府資料開放
    # 授權條款第 1 版釋出（可商用、需顯名聲明），查證確認綠燈。
    "cwa": dict(_TW_LICENSE),
    # 2026-12-28 擴池第三批：領事局同政府資料開放授權條款第 1 版
    # （官網政府網站資料開放宣告），查證確認綠燈。
    "boca": dict(_TW_LICENSE),
    # 日本政府標準利用規約第 2.0 版：明文可商用、可翻譯改作、須標示
    # 來源，與 CC BY 4.0 相容（2026-12-26 查證 mod.go.jp/en/notice.html）。
    "japan_mod": {"tier": "green", "license_name": "日本政府標準利用規約第2.0版（與 CC BY 4.0 相容）",
                  "license_url": "https://www.mod.go.jp/en/notice.html", "action": "publish"},
    # 2026-12-28 擴池第三批：JMA 依 Public Data License 1.0（日本政府
    # 標準利用規約，與 CC BY 4.0 相容）釋出，可商用、可翻譯改作、須標示
    # 出處並註明經編輯整理（查證報告 2026-12-28）。使用條件（規約與
    # 日本氣象業務法的界線，非授權打折）：警報只能轉述「日本氣象廳
    # 發布」、不得以本站名義自發警報或預報；只走官方 XML feed、不爬
    # JMA 網站；機關標誌不在授權範圍（本站不用來源 logo，無影響）。
    "jma": {"tier": "green", "license_name": "Public Data License 1.0（日本政府標準利用規約，與 CC BY 4.0 相容）",
            "license_url": "https://www.jma.go.jp/jma/en/copyright.html", "action": "publish"},
    # 2026-12-28 擴池第二批・批次 A（查證報告同日）：交通／健康食安
    # 盲區七源，全綠燈（逐一對官方條款查證）。
    "mlit": {"tier": "green", "license_name": "Public Data License 1.0（日本政府標準利用規約，與 CC BY 4.0 相容）",
             "license_url": "https://www.mlit.go.jp/link.html", "action": "publish"},
    "mhlw": {"tier": "green", "license_name": "Public Data License 1.0（日本政府標準利用規約，與 CC BY 4.0 相容）",
             "license_url": "https://www.mhlw.go.jp/chosakuken/index.html", "action": "publish"},
    "caa_jp": {"tier": "green", "license_name": "Public Data License 1.0（日本消費者廳利用規約，與 CC BY 4.0 相容；規約列明之第三方內容除外）",
               "license_url": "https://www.caa.go.jp/terms_of_use/", "action": "publish"},
    "ecdc": {"tier": "green", "license_name": "ECDC Copyright（自有版權內容可複製、改作、散布，須標示來源；第三方素材除外）",
             "license_url": "https://www.ecdc.europa.eu/en/copyrightInformation", "action": "publish"},
    "fda": {"tier": "green", "license_name": "Public domain（FDA 自製內容；公司代發公告只取事實、內文自寫）",
            "license_url": "https://www.fda.gov/about-fda/about-website/website-policies", "action": "publish"},
    "cpsc": {"tier": "green", "license_name": "Public information（CPSC 網頁文字與召回公告可自由複製散布，須標示來源）",
             "license_url": "https://www.cpsc.gov/About-CPSC/Policies-Statements-and-Directives/Privacy-Policy", "action": "publish"},
    "fsa": {"tier": "green", "license_name": "Open Government Licence v3.0（限文字與數據）",
            "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", "action": "publish"},
    # 2026-12-28 擴池第二批・批次 B（查證報告同日）：財經三源。
    "treasury": {"tier": "green", "license_name": "Public domain（17 U.S.C. §105 聯邦雇員職務作品；第三方素材與徽章除外）",
                 "license_url": "https://home.treasury.gov/subfooter/site-policies-and-notices", "action": "publish"},
    "mof_jp": {"tier": "green", "license_name": "Public Data License 1.0（日本政府標準利用規約，與 CC BY 4.0 相容）",
               "license_url": "https://www.mof.go.jp/english/notice.htm", "action": "publish"},
    # ECB 黃燈：可用但條件多於標示出處——事實自寫、改作註記、收入
    # 付費文件時須告知買方官網可免費取得、具名作者文件須事前書面
    # 授權（本站不取具名文件）。故 action=facts_only。
    "ecb": {"tier": "yellow", "license_name": "ECB Copyright（免費使用，須正確轉載並註明來源、改作須明示、付費文件另有告知義務）",
            "license_url": "https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html",
            "action": "facts_only",
            "note": "條件多於標示出處：事實自寫＋改作註記，具名作者文件不取用"},
    # 2026-12-28 擴池第二批・批次 C（查證報告同日）：六綠一黃。
    "eea": {"tier": "green", "license_name": "CC BY（EEA Legal notice；個別資料項另附條件者逐項看標示，第三方內容除外）",
            "license_url": "https://www.eea.europa.eu/en/legal-notice", "action": "publish"},
    "dfe": {"tier": "green", "license_name": "Open Government Licence v3.0",
            "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", "action": "publish"},
    "dcms": {"tier": "green", "license_name": "Open Government Licence v3.0",
             "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", "action": "publish"},
    "nsf": {"tier": "green", "license_name": "Public domain（NSF 網頁文字，聯邦雇員職務作品；圖片／圖表／logo 不在範圍）",
            "license_url": "https://www.nsf.gov/policies/digital", "action": "publish"},
    "jp_sports": {"tier": "green", "license_name": "Public Data License 1.0（日本政府標準利用規約，與 CC BY 4.0 相容）",
                  "license_url": "https://www.mext.go.jp/sports/b_menu/about_link.htm", "action": "publish"},
    "bunka": {"tier": "green", "license_name": "Public Data License 1.0（文部科學省利用規約適用 bunka.go.jp，與 CC BY 4.0 相容）",
              "license_url": "https://www.mext.go.jp/b_menu/1351168.htm", "action": "publish"},
    # BPA 黃燈：站上無一般開放授權——只用事實、內文自寫、短引文
    # 標出處、圖片完全不取用。
    "bpa": {"tier": "yellow", "license_name": "德國聯邦政府利用條件（無一般開放授權；文字只用事實、圖片須事前同意）",
            "license_url": "https://www.bundesregierung.de/breg-de/mediathek/nutzungsbedingungen-2293262",
            "action": "facts_only",
            "note": "只用事實、內文自寫，圖片完全不取用"},
    # 2026-12-25 複查降黃：網站開放宣告與 RSS 專頁非商業條款矛盾，
    # 強制自撰摘要；農業部宣告未明文採 OGDL，標示改網站資料開放宣告。
    "moa": {"tier": "yellow", "license_name": "農業部網站資料開放宣告",
            "license_url": "https://www.moa.gov.tw/ws.php?id=2446827",
            "action": "facts_only",
            "note": "RSS 頁限非商業與開放宣告矛盾，只用改寫版"},
    "nstc": {**_TW_LICENSE, "tier": "yellow", "action": "facts_only",
             "note": "RSS 頁限個人/非營利非商業與開放宣告矛盾，只用改寫版"},
    "mol": {**_TW_LICENSE, "tier": "yellow", "action": "facts_only",
            "note": "RSS 專頁「僅供閱讀」與開放宣告矛盾，只用改寫版"},
    # 2026-12-27 收錄（對齊驗證版 eu_commission 登錄）：CC BY 4.0 署名，
    # 第三方素材除外；授權頁照驗證版登錄的歐盟執委會法律聲明頁。
    "eu_commission": {"tier": "green", "license_name": "CC BY 4.0（European Commission，第三方素材除外）",
                      "license_url": "https://commission.europa.eu/resources/europa-web-guide/design-content-and-development/privacy-security-and-legal-notices/legal-notice-and-copyright_en", "action": "publish"},
    # 2026-12-27 改回黃燈（照 2026-12-25 複查結論與驗證版登錄）：媒體使用
    # 條款對標誌、背書意象、第三方素材與商用用途有限制，強制自撰摘要。
    "nasa": {"tier": "yellow", "license_name": "NASA 公開資料（原則上無著作權，第三方素材除外）",
             "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
             "action": "facts_only",
             "note": "媒體條款限標誌使用、不暗示背書、第三方素材除外，只用改寫版"},
    "noaa": {"tier": "green", "license_name": "NOAA 公有領域（第三方素材除外）",
             "license_url": "https://www.noaa.gov/noaa-collections/photo-library", "action": "publish"},
    "state_dept": {"tier": "green", "license_name": "美國國務院公有領域（未標示著作權者；第三方照片除外）",
                   "license_url": "https://www.state.gov/copyright-information", "action": "publish"},
    "dol": {"tier": "green", "license_name": "美國勞工部公有領域（第三方內容除外）",
            "license_url": "https://www.dol.gov/general/aboutdol/copyright", "action": "publish"},
    # UN News 已移除：授權需通知聯合國，站主決定不寄通知，故停用。
    "un_news": {"tier": "red", "license_name": "UN News（已停用：需通知聯合國）",
                "license_url": "https://media.un.org/en/copyright_use", "action": "disabled"},
    "un_europe": {"tier": "red", "license_name": "UN News（已停用：需通知聯合國）",
                  "license_url": "https://media.un.org/en/copyright_use", "action": "disabled"},
    "un_africa": {"tier": "red", "license_name": "UN News（已停用：需通知聯合國）",
                  "license_url": "https://media.un.org/en/copyright_use", "action": "disabled"},
    "govuk": {"tier": "green", "license_name": "Open Government Licence v3.0",
              "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", "action": "publish"},
    # VOA 已移除：2026-12-25 複查官方條款限個人非商業使用。
    "voa": {"tier": "red", "license_name": "VOA（已停用：條款限個人非商業使用）",
            "license_url": "https://www.insidevoa.com/a/1686739.html", "action": "disabled"},
    "global_voices": {"tier": "green", "license_name": "CC BY 3.0（Global Voices）",
                      "license_url": "https://globalvoices.org/about/global-voices-attribution-policy/", "action": "publish"},
    # 2026-12-27 改回黃燈（照 2026-12-25 複查結論與驗證版登錄）：Crown
    # copyright 未明文商用與摘要改寫範圍、照片禁用，強制自撰摘要。
    "beehive": {"tier": "yellow", "license_name": "Beehive Crown copyright（免費重製含翻譯，準確＋註明來源）",
                "license_url": "https://www.beehive.govt.nz/copyright",
                "action": "facts_only",
                "note": "未明文商用與摘要改寫範圍、照片禁用，只用改寫版"},
}

def license_metadata(source_id: str) -> dict[str, str]:
    return SOURCE_LICENSE_METADATA.get(str(source_id or ""), {
        "tier": "red", "license_name": "未查證授權", "license_url": "", "action": "disabled",
    })

def license_tier(source_id: str) -> str:
    return license_metadata(source_id)["tier"]


def ordered_source_catalog() -> list[dict[str, str]]:
    by_id = {source["id"]: source for source in SOURCE_CATALOG}
    ordered: list[dict[str, str]] = []
    seen: set[str] = set()
    for group, source_ids in SOURCE_FALLBACK_GROUPS.items():
        for source_id in source_ids:
            source = by_id.get(source_id)
            if source and source_id not in seen:
                ordered.append(source)
                seen.add(source_id)
    for source in SOURCE_CATALOG:
        if source["id"] not in seen:
            ordered.append(source)
            seen.add(source["id"])
    return ordered


def _is_allowed_https_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw.startswith("https://"):
        return False
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_SOURCE_HOSTS


_FEED_PATH_RE = re.compile(r"(?:\.xml$|/feed/?$|/rss(?:/|$)|rss\.xml$|feedformat=|format=rss)", re.I)
# Placeholder / fabricated article ids seen live 2026-12-25
# (news_id=123456, 98765, s=1234567, ABC123DEF4567890): never publish.
_PLACEHOLDER_URL_RE = re.compile(
    r"(?:123456|98765|abcdef|abc123|placeholder|example\.com|xxxx|000000|111111|999999)",
    re.I,
)
# Source id -> hosts its article links may use.  A card naming one
# agency while linking to another (行政院 card -> 農業部 link) is a
# provenance error and must be dropped, not published.
SOURCE_ARTICLE_HOSTS: dict[str, set[str]] = {
    "tw_ey": {"www.ey.gov.tw", "ey.gov.tw"},
    "moea": {"www.moea.gov.tw", "moea.gov.tw"},
    "moa": {"www.moa.gov.tw", "moa.gov.tw"},
    "nstc": {"www.nstc.gov.tw", "nstc.gov.tw"},
    "mol": {"www.mol.gov.tw", "mol.gov.tw"},
    "mohw": {"www.mohw.gov.tw", "mohw.gov.tw"},
    "moe": {"www.moe.gov.tw", "moe.gov.tw", "www.edu.tw", "edu.tw"},
    "motc": {"www.motc.gov.tw", "motc.gov.tw"},
    "moi": {"www.moi.gov.tw", "moi.gov.tw"},
    "fsc": {"www.fsc.gov.tw", "fsc.gov.tw"},
    "cbc": {"www.cbc.gov.tw", "cbc.gov.tw"},
    "cdc": {"www.cdc.gov.tw", "cdc.gov.tw"},
    "mof": {"www.mof.gov.tw", "mof.gov.tw"},
    # 警特報指向氣象署官網警特報頁；地震報告的 Web 欄位指向地震
    # 測報中心（scweb.cwa.gov.tw）的單則報告頁。opendata API 主機
    # 不在此列：故事連結絕不可是 API 網址。
    "cwa": {"www.cwa.gov.tw", "cwa.gov.tw", "scweb.cwa.gov.tw"},
    "japan_mod": {"www.mod.go.jp", "mod.go.jp"},
    "boca": {"www.boca.gov.tw", "boca.gov.tw"},
    "jma": {"www.data.jma.go.jp", "data.jma.go.jp"},
    "mlit": {"www.mlit.go.jp", "mlit.go.jp"},
    "mhlw": {"www.mhlw.go.jp", "mhlw.go.jp"},
    "caa_jp": {"www.caa.go.jp", "caa.go.jp"},
    "ecdc": {"www.ecdc.europa.eu", "ecdc.europa.eu"},
    "fda": {"www.fda.gov", "fda.gov"},
    "cpsc": {"www.cpsc.gov", "cpsc.gov"},
    "fsa": {"alerts.food.gov.uk"},
    "treasury": {"home.treasury.gov"},
    "mof_jp": {"www.mof.go.jp", "mof.go.jp"},
    "ecb": {"www.ecb.europa.eu", "ecb.europa.eu"},
    "eea": {"www.eea.europa.eu", "eea.europa.eu"},
    "dfe": {"www.gov.uk", "gov.uk"},
    "dcms": {"www.gov.uk", "gov.uk"},
    "nsf": {"www.nsf.gov", "nsf.gov"},
    "jp_sports": {"www.mext.go.jp", "mext.go.jp"},
    "bunka": {"www.bunka.go.jp", "bunka.go.jp"},
    "bpa": {"www.bundesregierung.de", "bundesregierung.de"},
    "nasa": {"www.nasa.gov", "nasa.gov"},
    "state_dept": {"www.state.gov", "state.gov"},
    "noaa": {"www.noaa.gov", "noaa.gov"},
    "dol": {"www.dol.gov", "dol.gov"},
    "govuk": {"www.gov.uk", "gov.uk"},
    "eu_commission": {"ec.europa.eu", "commission.europa.eu"},
    "global_voices": {"globalvoices.org", "www.globalvoices.org", "zht.globalvoices.org"},
    "beehive": {"www.beehive.govt.nz", "beehive.govt.nz"},
}
# Feed dc:creator sometimes names the translator, not the author.
AUTHOR_CORRECTIONS = {
    "brazil-bids-farewell-to-the-leader-who-showed-indigenous-peoples-struggle-to-the-world":
        "Ana Magalhães",
}

def source_host_matches(source_id: str, url: str) -> bool:
    hosts = SOURCE_ARTICLE_HOSTS.get(str(source_id or ""))
    if not hosts:
        return True
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return host in hosts

def corrected_author(url: str, author: str) -> str:
    for slug, name in AUTHOR_CORRECTIONS.items():
        if slug in (url or ""):
            return name
    return author


def _normalize_article_url(url: str) -> str:
    """Return a single-article https URL, or '' for feed/invalid URLs.

    Some feeds (e.g. U.S. Department of Labor) give http:// article
    links; those must be upgraded, not replaced with the RSS feed URL.
    """
    # CDATA links (e.g. 交通部 feed) keep a literal "&amp;" after the
    # pre-parse escaping in fetch_feed_articles; unescape so the query
    # string stays usable (?module=news&id=..., not &amp;id=...).
    raw = html.unescape((url or "").strip())
    if raw.startswith("http://"):
        raw = "https://" + raw[len("http://"):]
    if not _is_allowed_https_url(raw):
        return ""
    parsed = urllib.parse.urlparse(raw)
    if _FEED_PATH_RE.search(parsed.path or "") or _FEED_PATH_RE.search(parsed.query or ""):
        return ""
    if _PLACEHOLDER_URL_RE.search(parsed.path or "") or _PLACEHOLDER_URL_RE.search(parsed.query or ""):
        return ""
    # Feed links sometimes contain a doubled slash (ey.gov.tw/Page/...//id);
    # collapse it so the published original link is the canonical article URL.
    clean_path = re.sub(r"/{2,}", "/", parsed.path or "")
    return urllib.parse.urlunparse(parsed._replace(path=clean_path))


_DEAD_PAGE_MARKERS = (
    "page not found", "no news releases found", "404 not found",
    "the page you requested could not be found",
    "網址並不存在", "查無此頁", "查無資料", "找不到您要", "頁面不存在",
    "您所輸入的網址", "內部伺服器錯誤", "internal server error",
)
_LINK_LIVE_CACHE: dict[str, bool] = {}


def _title_tokens(text: str) -> set[str]:
    text = html.unescape(text or "").lower()
    tokens = set(re.findall(r"[a-z0-9]{3,}", text))
    zh = re.findall(r"[\u4e00-\u9fff]", text)
    tokens |= {"".join(zh[i:i+2]) for i in range(len(zh) - 1)}
    return tokens

def article_url_is_live(url: str, timeout: int = 6, expected_title: str = "") -> bool:
    """Return False only for a definitively dead original-article link.

    The URL always comes from the source feed (the model never supplies
    it); this gate drops candidates whose article page is gone (HTTP
    404/410, or a 200 soft-404 page such as DOL's "No News Releases
    found") before they can be selected.  Timeouts, 403/429 and 5xx are
    inconclusive (bot walls / transient errors), so the candidate is
    kept rather than failing the whole edition on a network hiccup.
    """
    if os.environ.get("TRANSBRIEF_SKIP_LINK_CHECK") == "1":
        return True
    cache_key = url + "|" + expected_title
    if cache_key in _LINK_LIVE_CACHE:
        return _LINK_LIVE_CACHE[cache_key]
    live = True
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Range": "bytes=0-32767",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl()
            if not _is_allowed_https_url(final_url):
                live = False
            else:
                body = response.read(32768).decode("utf-8", errors="replace").lower()
                if any(marker in body for marker in _DEAD_PAGE_MARKERS):
                    live = False
                elif expected_title:
                    # 對篇檢查: page <title> must share tokens with the
                    # feed title; a live but unrelated article is dead
                    # for our purposes (廚餘 card -> 颱風救助舊文).
                    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.S)
                    page_title = _strip_html(m.group(1)) if m else ""
                    want, got = _title_tokens(expected_title), _title_tokens(page_title)
                    if want and got and not (want & got):
                        live = False
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410, 500):
            live = False
    except Exception:
        live = True  # inconclusive: keep, do not kill the edition
    _LINK_LIVE_CACHE[cache_key] = live
    return live


def _strip_html(raw: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_date(value: str) -> dt.datetime:
    val = (value or "").strip()
    if val:
        try:
            parsed = email.utils.parsedate_to_datetime(val)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(TZ_TPE)
        except Exception:
            pass
        try:
            iso = val.replace("Z", "+00:00")
            parsed = dt.datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(TZ_TPE)
        except Exception:
            pass
    return dt.datetime.now(TZ_TPE)


def _request_json(request: urllib.request.Request, timeout: int = 30) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = _read_http_error_detail(exc)
        raise RuntimeError(detail) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"網路請求逾時或失敗：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON 解析失敗：{exc}") from exc


def _read_http_error_detail(exc: urllib.error.HTTPError) -> str:
    """Read and print HTTP error body safely without truncating key JSON fields."""
    body = ""
    try:
        raw = exc.read()
        body = raw.decode("utf-8", errors="replace").strip()
    except Exception as read_exc:
        body = f"<failed to read error body: {read_exc}>"
    headers_info = {
        k: v
        for k, v in (exc.headers.items() if exc.headers else [])
        if k.lower() in {"content-type", "x-goog-api-format-version", "retry-after"}
    }
    return (
        f"HTTP {exc.code} {exc.reason} | url={exc.geturl()} | "
        f"headers={headers_info} | body={body[:2000]}"
    )


def _is_daily_token_quota_exhausted(detail: str) -> bool:
    """Return True only for an explicit daily Gemini token quota exhaustion."""
    normalized = re.sub(r"\s+", " ", str(detail).lower())
    markers = (
        "input tokens per day limit exceeded",
        "output tokens per day limit exceeded",
        "tokens per day limit exceeded",
        "daily token limit exceeded",
        "daily quota exceeded",
        "quota exceeded for quota metric",
    )
    return any(marker in normalized for marker in markers)


def fetch_feed_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
        },
    )
    xml_bytes = b""
    last_error = ""
    for fetch_attempt in range(1, 3):
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                xml_bytes = resp.read()
                # Some feeds (e.g. UN News) return gzip even without
                # Accept-Encoding; urllib does not decompress for us.
                if xml_bytes[:2] == b"\x1f\x8b" or "gzip" in (resp.headers.get("Content-Encoding") or ""):
                    xml_bytes = gzip.decompress(xml_bytes)
            break
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code < 500 and exc.code != 429:
                break  # 4xx 重抓也一樣，直接用替補來源
        except Exception as exc:
            last_error = str(exc)
        if fetch_attempt < 2:
            print(f"RETRY: {source['name']} 第 {fetch_attempt}/2 次失敗（{last_error}），繼續重試")
            time.sleep(2)
    if not xml_bytes:
        print(f"SKIP: {source['name']} 重試後仍失敗（{last_error}），自動改用下一個替補來源")
        return []

    # Some government feeds return a UTF-8 BOM or the literal escaped text \ufeff before XML.
    xml_bytes = xml_bytes.lstrip(b"\xef\xbb\xbf\r\n\t ")
    for prefix in (b"\\ufeff", b"\\uFEFF"):
        if xml_bytes.startswith(prefix):
            xml_bytes = xml_bytes[len(prefix):].lstrip()
    stripped_prefix = xml_bytes[:120]
    if not stripped_prefix.startswith(b"<"):
        preview = stripped_prefix.decode("utf-8", errors="replace")
        print(f"SKIP: {source['name']} 回傳非 XML 內容（{preview!r}），自動改用下一個替補來源")
        return []

    try:
        # 容忍少數 RSS 內文未跳脫的 &，但不改動網址與新聞文字本身。
        xml_text = xml_bytes.decode("utf-8", errors="replace")
        xml_text = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9A-Fa-f]+;)", "&amp;", xml_text)
        xml_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", xml_text)
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        print(f"SKIP: {source['name']} XML 解析失敗（{exc}），自動改用下一個替補來源")
        return []

    items: list[dict[str, Any]] = []
    rss_items = root.findall(".//item")
    atom_entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    # RSS 1.0（RDF，如日本厚生勞動省 news.rdf）：item 與欄位都在
    # purl.org/rss/1.0 命名空間下，日期走 dc:date。
    rss1_items = root.findall(".//{http://purl.org/rss/1.0/}item")
    entries = rss_items if rss_items else (atom_entries if atom_entries else rss1_items)

    # 關鍵字過濾源（如 DCMS 只收體育題）：掃描全部條目再挑滿額，
    # 不先截斷——否則前幾筆非目標題材會把名額吃光。
    keywords = [str(k).lower() for k in source.get("title_keywords") or []]
    scan_entries = entries if keywords else entries[:max_items]

    for entry in scan_entries:
        title = _strip_html(
            entry.findtext("title")
            or entry.findtext("{http://www.w3.org/2005/Atom}title")
            or entry.findtext("{http://purl.org/rss/1.0/}title")
            or ""
        )
        link = (
            entry.findtext("link")
            or (entry.find("{http://www.w3.org/2005/Atom}link").attrib.get("href") if entry.find("{http://www.w3.org/2005/Atom}link") is not None else "")
            or entry.findtext("{http://purl.org/rss/1.0/}link")
            or entry.findtext("guid")
            or ""
        ).strip()
        # Never substitute the RSS feed URL for a missing article link:
        # 閱讀原文 must open the single article.
        safe_url = _normalize_article_url(link)
        if not safe_url or not source_host_matches(source["id"], safe_url):
            continue
        desc = _strip_html(
            entry.findtext("description")
            or entry.findtext("summary")
            or entry.findtext("{http://www.w3.org/2005/Atom}summary")
            or entry.findtext("{http://purl.org/rss/1.0/}description")
            or ""
        )
        pub = (
            entry.findtext("pubDate")
            or entry.findtext("updated")
            or entry.findtext("{http://www.w3.org/2005/Atom}updated")
            or entry.findtext("{http://purl.org/dc/elements/1.1/}date")
            or ""
        )
        if not title:
            continue
        if keywords:
            haystack = f"{title} {desc}".lower()
            if not any(keyword in haystack for keyword in keywords):
                continue
        author = _strip_html(
            entry.findtext("{http://purl.org/dc/elements/1.1/}creator")
            or entry.findtext("author")
            or entry.findtext("{http://www.w3.org/2005/Atom}author/{http://www.w3.org/2005/Atom}name")
            or ""
        )
        items.append(
            {
                "sourceId": source["id"],
                "sourceName": source["name"],
                "category": source["category"],
                "region": source["region"],
                "continentHint": source.get("continent", ""),
                "title": title,
                "url": safe_url,
                "description": desc[:600],
                "author": corrected_author(safe_url, author),
                "publishedAt": _parse_date(pub).isoformat(),
            }
        )
        if len(items) >= max_items:
            break
    return items


def _fetch_url_text(source: dict[str, str]) -> str:
    """Fetch one list page as text with the same retry policy as feeds."""
    req = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "text/html, */*",
        },
    )
    last_error = ""
    for fetch_attempt in range(1, 3):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                if raw[:2] == b"\x1f\x8b" or "gzip" in (resp.headers.get("Content-Encoding") or ""):
                    raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code < 500 and exc.code != 429:
                break
        except Exception as exc:
            last_error = str(exc)
        if fetch_attempt < 2:
            print(f"RETRY: {source['name']} 第 {fetch_attempt}/2 次失敗（{last_error}），繼續重試")
            time.sleep(2)
    print(f"SKIP: {source['name']} 列表頁重試後仍失敗（{last_error}），自動改用下一個替補來源")
    return ""


def _html_list_item(source: dict[str, str], title: str, href: str, date_text: str) -> dict[str, Any] | None:
    safe_url = _normalize_article_url(urllib.parse.urljoin(source["url"], href))
    if not title or not safe_url or not source_host_matches(source["id"], safe_url):
        return None
    return {
        "sourceId": source["id"],
        "sourceName": source["name"],
        "category": source["category"],
        "region": source["region"],
        "continentHint": source.get("continent", ""),
        "title": title,
        "url": safe_url,
        "description": "",
        "author": "",
        "publishedAt": _parse_date(date_text).isoformat(),
    }


def parse_html_list_articles(source: dict[str, str], page_html: str, max_items: int = 5) -> list[dict[str, Any]]:
    """Parse a no-RSS official news list page (2026-12-26 擴池第一批).

    Each style targets one verified page structure:
    - cbc:      <time>YYYY-MM-DD</time><a href="/tw/cp-302-..." title="...">
    - cdc:      <a href="/Bulletin/Detail/..." title="..."> followed by
                icon-year/icon-date blocks carrying the release date.
    - japan_mod: index anchors to /js/pdf/<year>/p<YYYYMMDD>_<nn>e.pdf;
                the date comes from the file name, never from page text.
    - mof:      table rows <tr> holding
                <a href="/singlehtml/<node>?cntId=<hex>" title='...'>
                plus a YYYY-MM-DD release date in the same row.
    Links still pass _normalize_article_url + source_host_matches, the
    same gates feed items pass; a page that does not match (layout
    change, bot wall) simply yields no candidates.
    """
    style = source.get("list_style", "")
    items: list[dict[str, Any]] = []
    if style == "cbc":
        pattern = re.compile(
            r"<time>(\d{4}-\d{2}-\d{2})</time>\s*<a href=\"([^\"]+)\" title=\"([^\"]*)\"")
        for date_text, href, title in pattern.findall(page_html):
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "cdc":
        pattern = re.compile(r"<a href=\"(/Bulletin/Detail/[^\"]+)\" title=\"([^\"]*)\"")
        for match in pattern.finditer(page_html):
            tail = page_html[match.end():match.end() + 1500]
            year = re.search(r"icon-year\">(\d{4})\s*-\s*(\d{1,2})<", tail)
            day = re.search(r"icon-date\">(\d{1,2})<", tail)
            if not year or not day:
                continue
            date_text = f"{year.group(1)}-{int(year.group(2)):02d}-{int(day.group(1)):02d}"
            item = _html_list_item(source, _strip_html(match.group(2)), match.group(1), date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "japan_mod":
        pattern = re.compile(
            r"<a href=\"([^\"]*/js/pdf/\d{4}/p(\d{8})_\d+e\.pdf)\"[^>]*>(.*?)</a>", re.S)
        for href, ymd, raw_title in pattern.findall(page_html):
            title = _strip_html(raw_title)
            title = re.sub(
                r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+",
                "", title)
            title = re.sub(r"^Press Release\s*", "", title, flags=re.I)
            date_text = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
            item = _html_list_item(source, title, href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "mof":
        link_pattern = re.compile(
            r"<a href=\"(/singlehtml/[0-9a-f]+\?cntId=[0-9a-f]+)\"\s+title='([^']*)'>")
        date_pattern = re.compile(r"(\d{4}-\d{2}-\d{2})")
        for row in re.findall(r"<tr>(.*?)</tr>", page_html, re.S):
            link = link_pattern.search(row)
            date = date_pattern.search(row)
            if not link or not date:
                continue
            item = _html_list_item(source, _strip_html(link.group(2)),
                                   link.group(1), date.group(1))
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "mlit":
        # 日本國土交通省當月報道發表頁（fetch 層已跟隨 index 的
        # meta-refresh 轉址）：每列為「YYYY年M月D日」＋文章連結＋標題。
        pattern = re.compile(
            r"(\d{4})年(\d{1,2})月(\d{1,2})日.{0,300}?href=\"([^\"]+)\"[^>]*>([^<]{4,120})<", re.S)
        for year, month, day, href, title in pattern.findall(page_html):
            date_text = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "treasury":
        # 美國財政部新聞稿列表（Drupal，屬性常無引號）：<time
        # datetime=YYYY-MM-DDT...> 後接 <h3><a href=/news/press-
        # releases/sbNNNN/>標題</a>；精選區與列表區可能重複同一則，
        # 以網址去重。
        pattern = re.compile(
            r"<time datetime=\"?(\d{4}-\d{2}-\d{2})[^>]*>.*?<a href=\"?(/news/press-releases/[a-z0-9]+/?)(?:\"|\s|>)\"?[^>]*>([^<]+)</a>", re.S)
        seen_urls: set[str] = set()
        for date_text, href, title in pattern.findall(page_html):
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item and item["url"] not in seen_urls:
                seen_urls.add(item["url"])
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "nsf":
        # NSF 新聞列表：teaser 區塊為「摘要 → 日期 div → 標題連結」，
        # 以最近的前置日期配對連結；工具頁與 Podcast 標題排除。
        _month_numbers = {
            "January": 1, "February": 2, "March": 3, "April": 4,
            "May": 5, "June": 6, "July": 7, "August": 8,
            "September": 9, "October": 10, "November": 11, "December": 12,
        }
        date_marks = [
            (m.start(), f"{m.group(3)}-{_month_numbers[m.group(1)]:02d}-{int(m.group(2)):02d}")
            for m in re.finditer(
                r"featured-news-teaser__date\">\s*(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(\d{4})",
                page_html)
        ]
        link_pattern = re.compile(r"<a href=\"(/news/[a-z0-9\-]+)\"[^>]*>(.*?)</a>", re.S)
        for match in link_pattern.finditer(page_html):
            href, raw_title = match.group(1), _strip_html(match.group(2))
            if href.rstrip("/").endswith("media-toolkits"):
                continue
            if len(raw_title) < 15 or raw_title.lower().startswith("podcast"):
                continue
            prior = [d for pos, d in date_marks if pos < match.start()]
            if not prior:
                continue
            item = _html_list_item(source, raw_title, href, prior[-1])
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "jp_sports":
        # 日本體育廳報道發表：<dt>令和N年M月D日</dt><dd><a href>標題
        # </a></dd>；令和年換算西元（令和1年=2019）。
        pattern = re.compile(
            r"<dt>令和(\d+)年(\d{1,2})月(\d{1,2})日</dt>\s*<dd><a href=\"(/sports/b_menu/houdou/[a-z0-9_]+\.html)\">([^<]+)</a>")
        for reiwa, month, day, href, title in pattern.findall(page_html):
            date_text = f"{2018 + int(reiwa):04d}-{int(month):02d}-{int(day):02d}"
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "bunka":
        # 日本文化廳報道發表：<p class="news_list_date">YYYY年M月D日
        # </p><p class="news_list_ttl"><a href>標題</a>。
        pattern = re.compile(
            r"<p class=\"news_list_date\">(\d{4})年(\d{1,2})月(\d{1,2})日</p>\s*<p class=\"news_list_ttl\"><a href=\"(/koho_hodo_oshirase/hodohappyo/\d+\.html)\">([^<]+)</a>")
        for year, month, day, href, title in pattern.findall(page_html):
            date_text = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    elif style == "caa":
        # 日本消費者廳報道發表年頁：<time datetime="YYYY-MM-DD"> 後接
        # <a href="/notice/entry/<id>/" title="...">。
        pattern = re.compile(
            r"<time datetime=\"(\d{4}-\d{2}-\d{2})\"[^>]*>.*?<a href=\"(/notice/entry/\d+/)\" title=\"([^\"]*)\"", re.S)
        for date_text, href, title in pattern.findall(page_html):
            item = _html_list_item(source, _strip_html(title), href, date_text)
            if item:
                items.append(item)
            if len(items) >= max_items:
                break
    return items


def fetch_html_list_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    page_html = _fetch_url_text(source)
    if not page_html:
        return []
    if source.get("list_style") == "mlit":
        # 國土交通省 index 頁只有 meta-refresh 轉址到當月列表頁，
        # 跟隨轉址再抓一次（跨月自動正確，不寫死月份）。
        refresh = re.search(r'http-equiv="refresh" content="0;URL=([^"]+)"', page_html)
        if refresh:
            month_source = dict(source)
            month_source["url"] = urllib.parse.urljoin(source["url"], refresh.group(1))
            month_html = _fetch_url_text(month_source)
            if month_html:
                page_html = month_html
    items = parse_html_list_articles(source, page_html, max_items=max_items)
    if not items:
        print(f"SKIP: {source['name']} 列表頁解析不到新聞（版面變更或被擋），自動改用下一個替補來源")
    return items


# --- 氣象署開放資料 API（2026-12-27 收錄） -----------------------------
# 不是 RSS：opendata.cwa.gov.tw 的 REST datastore（JSON），授權碼以
# Authorization 查詢參數帶入。金鑰只從環境變數 CWA_API_KEY 讀
# （GitHub Secrets 注入兩支 workflow 的抓取步驟），未設定時自動跳過。
# 金鑰不得寫進程式、fixture 或紀錄；錯誤訊息也不得印出請求網址
# （網址含金鑰）。故事的公開連結一律指向氣象署公開頁面（警特報頁／
# 地震報告頁），絕不使用 API 網址。內容只轉述氣象署發布的警特報、
# 颱風警報與地震報告，不自行發布預報（氣象法界線）。
CWA_API_BASE = "https://opendata.cwa.gov.tw/api/v1/rest/datastore"
# 氣象署官網「天氣警特報」公開頁（警特報與颱風警報的故事連結）。
CWA_WARNING_PAGE = "https://www.cwa.gov.tw/V8/C/P/Warning/FIFOWS.html"
# 氣象署官網「最近地震」公開頁（地震報告 Web 欄位缺失時的備援連結）。
CWA_EARTHQUAKE_PAGE = "https://www.cwa.gov.tw/V8/C/E/index.html"
# 顯著有感地震收錄門檻：規模 5.0 以上，或最大震度 4 級以上（站主定案）。
CWA_QUAKE_MIN_MAGNITUDE = 5.0
CWA_QUAKE_MIN_INTENSITY = 4


def _cwa_api_key() -> str:
    return (os.environ.get("CWA_API_KEY") or "").strip()


def _cwa_dataset_url(dataset_id: str, api_key: str) -> str:
    query = urllib.parse.urlencode({"Authorization": api_key, "format": "JSON"})
    return f"{CWA_API_BASE}/{dataset_id}?{query}"


def _fetch_cwa_json(dataset_id: str, api_key: str) -> dict[str, Any]:
    """Fetch one CWA dataset as JSON; {} on any failure (never raises).

    Error output names only the dataset and the HTTP status / exception
    type — the request URL carries the API key and is never printed.
    """
    req = urllib.request.Request(
        _cwa_dataset_url(dataset_id, api_key),
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/json",
        },
    )
    try:
        return _request_json(req, timeout=20)
    except urllib.error.HTTPError as exc:
        print(f"SKIP: 中央氣象署 {dataset_id} 抓取失敗（HTTP {exc.code}），略過此資料集")
    except Exception as exc:  # _request_json wraps network/JSON errors
        print(f"SKIP: 中央氣象署 {dataset_id} 抓取失敗（{type(exc).__name__}），略過此資料集")
    return {}


def _cwa_datetime(value: Any) -> dt.datetime:
    """Parse a CWA timestamp as Taipei time.

    CWA timestamps are Taipei local time and often carry no offset;
    _parse_date treats offset-less values as UTC (8 hours off), so an
    explicit +08:00 is appended first when no offset is present.
    """
    text = str(value or "").strip()
    if not text:
        return dt.datetime.now(TZ_TPE)
    iso = text.replace(" ", "T")
    if not re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", iso):
        iso += "+08:00"
    return _parse_date(iso)


def _as_list(value: Any) -> list:
    """XML->JSON conversions emit a dict for a single element, a list
    for repeated ones; normalise both to a list."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _walk_dicts(node: Any):
    """Yield every dict in a nested JSON structure, depth-first."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_dicts(value)


def _first_text(node: Any, key: str) -> str:
    for sub in _walk_dicts(node):
        value = sub.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _all_texts(node: Any, key: str) -> list[str]:
    out: list[str] = []
    for sub in _walk_dicts(node):
        value = sub.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in out:
            out.append(value.strip())
    return out


def _cwa_item(source: dict[str, str], title: str, url: str,
              description: str, published: dt.datetime) -> dict[str, Any] | None:
    """Build one candidate with the same URL gates feed/list items pass."""
    safe_url = _normalize_article_url(url)
    if not title or not safe_url or not source_host_matches(source["id"], safe_url):
        return None
    return {
        "sourceId": source["id"],
        "sourceName": source["name"],
        "category": source["category"],
        "region": source["region"],
        "continentHint": source.get("continent", ""),
        "title": title,
        "url": safe_url,
        "description": (description or "")[:600],
        "author": "",
        "publishedAt": published.isoformat(),
    }


def parse_cwa_warnings(source: dict[str, str], payload: dict[str, Any],
                       max_items: int = 5) -> list[dict[str, Any]]:
    """Parse W-C0033-002（天氣警特報：各別警特報內容及影響區域）.

    The JSON mirrors the product XML: one dataset node per warning type
    carrying datasetDescription + issueTime + contents/contentText +
    hazardConditions (phenomena/significance/locationName).  The walk
    tolerates the CAP-style envelope some deliveries wrap it in.  A
    warning whose valid end time has passed is skipped.
    """
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    now = dt.datetime.now(TZ_TPE)
    for node in _walk_dicts(payload.get("records") or {}):
        name = str(node.get("datasetDescription") or "").strip()
        issue = str(node.get("issueTime") or "").strip()
        if not name or not issue:
            continue
        if not (_first_text(node, "contentText") or "hazardConditions" in node):
            continue
        end_text = str(node.get("endTime") or "").strip()
        valid = node.get("validTime")
        if not end_text and isinstance(valid, dict):
            end_text = str(valid.get("endTime") or "").strip()
        if end_text and _cwa_datetime(end_text) < now:
            continue  # 特報有效期已過，不再是新聞
        phenomena = _first_text(node, "phenomena")
        significance = _first_text(node, "significance")
        base = f"{phenomena}{significance}" if phenomena else name
        key = (base, issue)
        if key in seen:
            continue
        seen.add(key)
        content = _strip_html(_first_text(node, "contentText"))
        item = _cwa_item(source, f"中央氣象署發布{base}", CWA_WARNING_PAGE,
                         content, _cwa_datetime(issue))
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


def parse_cwa_typhoon(source: dict[str, str], payload: dict[str, Any],
                      max_items: int = 5) -> list[dict[str, Any]]:
    """Parse W-C0034-001（颱風警報，CAP 格式）.

    Each CAP info block carries headline / description / effective /
    areaDesc and usually a web element pointing at the public warning
    page; the typhoon name rides in cwa_typhoon_name.  Only info blocks
    about typhoons are taken.
    """
    items: list[dict[str, Any]] = []
    sent = _first_text(payload, "sent")
    for node in _walk_dicts(payload.get("records") or {}):
        headline = str(node.get("headline") or "").strip()
        if not headline:
            continue
        event = str(node.get("event") or "")
        if "颱風" not in headline and "颱風" not in event:
            continue
        # 颱風中文名在 <typhoon-info> 區塊是元素鍵；在 CAP parameter
        # 形式則是 valueName/value 配對，兩種都收。
        typhoon_name = _first_text(node, "cwa_typhoon_name")
        if not typhoon_name:
            for sub in _walk_dicts(node):
                if "cwa_typhoon_name" in str(sub.get("valueName") or ""):
                    typhoon_name = str(sub.get("value") or "").strip()
                    if typhoon_name:
                        break
        title = headline
        if typhoon_name and typhoon_name not in headline:
            title = f"{typhoon_name}颱風：{headline}"
        description = _strip_html(str(node.get("description") or ""))
        areas = _all_texts(node, "areaDesc")
        if areas:
            area_line = f"警戒區域：{'、'.join(areas)}"
            if area_line not in description:
                description = f"{description}（{area_line}）" if description else area_line
        url = str(node.get("web") or "").strip() or CWA_WARNING_PAGE
        published = _cwa_datetime(node.get("effective") or node.get("onset") or sent)
        item = _cwa_item(source, title, url, description, published)
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


def _cwa_max_intensity(quake: dict[str, Any]) -> tuple[int, str]:
    """Highest AreaIntensity in a quake record ('5強' -> (5, '5強'))."""
    best, best_text = 0, ""
    intensity = quake.get("Intensity")
    areas = intensity.get("ShakingArea") if isinstance(intensity, dict) else None
    for area in _as_list(areas):
        if not isinstance(area, dict):
            continue
        text = str(area.get("AreaIntensity") or "").strip()
        match = re.match(r"(\d+)", text)
        if match and int(match.group(1)) > best:
            best, best_text = int(match.group(1)), text
    return best, best_text


def parse_cwa_earthquakes(source: dict[str, str], payload: dict[str, Any],
                          max_items: int = 5) -> list[dict[str, Any]]:
    """Parse E-A0015-001（顯著有感地震報告）with the站主門檻.

    A report enters the pool only at magnitude >= 5.0 or maximum
    intensity >= 4 （級）; smaller reports are dropped here, not later.
    The public link is the record's own Web field (地震測報中心 report
    page); the API URL is never used as a story link.
    """
    items: list[dict[str, Any]] = []
    records = payload.get("records") or {}
    quakes = records.get("Earthquake") if isinstance(records, dict) else None
    for quake in _as_list(quakes):
        if not isinstance(quake, dict):
            continue
        info = quake.get("EarthquakeInfo") or {}
        magnitude_info = info.get("EarthquakeMagnitude") or {}
        try:
            magnitude = float(magnitude_info.get("MagnitudeValue"))
        except (TypeError, ValueError):
            continue
        max_intensity, max_intensity_text = _cwa_max_intensity(quake)
        if magnitude < CWA_QUAKE_MIN_MAGNITUDE and max_intensity < CWA_QUAKE_MIN_INTENSITY:
            continue
        content = _strip_html(str(quake.get("ReportContent") or ""))
        title = re.sub(r"^\d{1,2}/\d{1,2}-\d{1,2}:\d{2}", "", content).strip().rstrip("。")
        if not title:
            epicenter = info.get("Epicenter") or {}
            location = str(epicenter.get("Location") or "").strip()
            title = f"{location}發生規模 {magnitude:g} 有感地震"
            if max_intensity_text:
                title += f"，最大震度{max_intensity_text}"
        url = str(quake.get("Web") or "").strip() or CWA_EARTHQUAKE_PAGE
        published = _cwa_datetime(
            info.get("OriginTime") or quake.get("OriginTime") or "")
        item = _cwa_item(source, title, url, content, published)
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    return items


# 資料集 -> 解析器（順序即合併優先序：警特報、颱風、地震）。
CWA_DATASET_PARSERS = (
    ("W-C0033-002", parse_cwa_warnings),
    ("W-C0034-001", parse_cwa_typhoon),
    ("E-A0015-001", parse_cwa_earthquakes),
)


def fetch_cwa_api_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    api_key = _cwa_api_key()
    if not api_key:
        print(f"SKIP: {source['name']} 未設定 CWA_API_KEY，自動略過（不影響其他來源）")
        return []
    per_dataset = max(2, max_items // 2)
    warnings: list[dict[str, Any]] = []
    typhoons: list[dict[str, Any]] = []
    quakes: list[dict[str, Any]] = []
    buckets = {"W-C0033-002": warnings, "W-C0034-001": typhoons,
               "E-A0015-001": quakes}
    for dataset_id, parser in CWA_DATASET_PARSERS:
        payload = _fetch_cwa_json(dataset_id, api_key)
        if payload:
            buckets[dataset_id].extend(parser(source, payload, max_items=per_dataset))
    # W-C0033-002 也含颱風警報條目；已有專屬 CAP 颱風警報時，
    # 丟掉警特報那邊的泛用颱風條目，避免同一事件兩則候選。
    if typhoons:
        warnings = [w for w in warnings if w["title"] != "中央氣象署發布颱風警報"]
    items = warnings + typhoons + quakes
    items.sort(key=lambda entry: entry["publishedAt"], reverse=True)
    items = items[:max_items]
    if not items:
        print(f"SKIP: {source['name']} 三組資料集目前無符合門檻的內容，自動改用下一個替補來源")
    return items


# 日本氣象廳（JMA）防災情報 XML feed（fetch=jma_feed，2026-12-28 收錄）。
# 授權：Public Data License 1.0（綠燈，見 SOURCE_LICENSE_METADATA["jma"]）。
# 三個使用條件落進本解析器：①警報只能轉述——候選標題一律冠
# 「日本氣象廳發布：」，本站不以自己名義發警報／預報（比照氣象署
# 「中央氣象署發布Ｘ」作法）；②只走官方 XML feed（長期版：每小時
# 更新、含數日資料，漏抓可回補），不爬 JMA 網站；③feed 僅日文，
# 候選保留日文原文供編輯端翻譯，發布時依授權標示出處並註明經
# 編輯整理。量體極大（長期版隨時 feed 單檔數千則），故先以重大
# 事件關鍵字＋48 小時內＋同標題只留最新一則收斂，再交選稿流程。
JMA_FEED_URLS = (
    "https://www.data.jma.go.jp/developer/xml/feed/extra_l.xml",
    "https://www.data.jma.go.jp/developer/xml/feed/eqvol_l.xml",
)
JMA_MAJOR_KEYWORDS = (
    "特別警報", "大雪", "暴風雪", "なだれ", "雪崩", "台風", "颱風",
    "地震", "震度", "緊急地震速報", "津波", "火山", "噴火",
    "大雨", "洪水", "浸水", "線状降水帯", "竜巻", "高潮", "土砂災害",
)
# 例行火山灰預報（每日定時、非事件）不收。
JMA_ROUTINE_TITLES = {"降灰予報（定時）"}
JMA_RECENT_HOURS = 48
_ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


def _jma_datetime(text: str) -> dt.datetime | None:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(TZ_TPE)


def _jma_item(source: dict[str, str], title: str, url: str,
              description: str, published: dt.datetime) -> dict[str, Any] | None:
    """Build one JMA candidate with gates equivalent to _cwa_item's.

    不走 _normalize_article_url：電文文件的路徑以 .xml 結尾，會被通用
    「feed 網址」正規式誤擋——但電文是單則官方文件、不是 feed。改以
    等效門檻把關：https、主機須符 SOURCE_ARTICLE_HOSTS（data.jma.go.jp）、
    不得等於 feed 本身的網址。
    """
    raw = html.unescape((url or "").strip())
    if raw.startswith("http://"):
        raw = "https://" + raw[len("http://"):]
    if not title or not raw.startswith("https://") or raw in JMA_FEED_URLS:
        return None
    if not source_host_matches(source["id"], raw):
        return None
    return {
        "sourceId": source["id"],
        "sourceName": source["name"],
        "category": source["category"],
        "region": source["region"],
        "continentHint": source.get("continent", ""),
        "title": title,
        "url": raw,
        "description": (description or "")[:600],
        "author": "",
        "publishedAt": published.isoformat(),
    }


def parse_jma_feed(source: dict[str, str], xml_text: str,
                   max_items: int = 5,
                   now: dt.datetime | None = None) -> list[dict[str, Any]]:
    """Parse one JMA Atom feed into major-event candidates.

    Entries are warning/telegraph items: <title> is the product name,
    <content> carries the headline in 【…】 plus the body text, <link>
    points at the official telegraph XML (the story URL).  Filtering:
    routine ashfall forecasts out, older than JMA_RECENT_HOURS out,
    no major-event keyword out, same headline keeps only the newest.
    """
    now = now or dt.datetime.now(TZ_TPE)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    by_headline: dict[str, dict[str, Any]] = {}
    for entry in root.findall("a:entry", _ATOM_NS):
        title = (entry.findtext("a:title", default="", namespaces=_ATOM_NS) or "").strip()
        if not title or title in JMA_ROUTINE_TITLES:
            continue
        published = _jma_datetime(entry.findtext("a:updated", default="", namespaces=_ATOM_NS) or "")
        if published is None or now - published > dt.timedelta(hours=JMA_RECENT_HOURS):
            continue
        content = _strip_html(entry.findtext("a:content", default="", namespaces=_ATOM_NS) or "")
        if not any(keyword in title or keyword in content for keyword in JMA_MAJOR_KEYWORDS):
            continue
        link_el = entry.find("a:link", _ATOM_NS)
        url = (link_el.get("href") if link_el is not None else "") or \
            (entry.findtext("a:id", default="", namespaces=_ATOM_NS) or "")
        headline_match = re.search(r"【([^】]+)】", content)
        headline = headline_match.group(1).strip() if headline_match else title
        # 條件①：只能轉述——標題冠上發布機關，本站不自發警報。
        item = _jma_item(source, f"日本氣象廳發布：{headline}", url,
                         content, published)
        if item is None:
            continue
        previous = by_headline.get(headline)
        if previous is None or item["publishedAt"] > previous["publishedAt"]:
            by_headline[headline] = item
    items = sorted(by_headline.values(),
                   key=lambda entry: entry["publishedAt"], reverse=True)
    return items[:max_items]


def _fetch_jma_xml(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/atom+xml, application/xml, text/xml, */*",
        },
    )
    for attempt in range(1, 3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                if raw[:2] == b"\x1f\x8b" or "gzip" in (resp.headers.get("Content-Encoding") or ""):
                    raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")
        except Exception as exc:  # 單一 feed 失敗不拖垮另一個 feed
            print(f"RETRY: 日本氣象廳 feed 第 {attempt}/2 次失敗（{exc}）：{url}")
            time.sleep(2)
    return ""


def fetch_jma_feed_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for feed_url in JMA_FEED_URLS:
        xml_text = _fetch_jma_xml(feed_url)
        if not xml_text:
            continue
        for item in parse_jma_feed(source, xml_text, max_items=max_items):
            if item["url"] not in seen_urls:
                seen_urls.add(item["url"])
                items.append(item)
    items.sort(key=lambda entry: entry["publishedAt"], reverse=True)
    items = items[:max_items]
    if not items:
        print(f"SKIP: {source['name']} 目前無符合門檻（重大關鍵字／{JMA_RECENT_HOURS} 小時內）的內容，自動改用下一個替補來源")
    return items


# --- CPSC 召回 API 與 FSA 警示 API（2026-12-28 擴池第二批・批次 A） ---
# 兩者皆為免金鑰 JSON API。CPSC 全量回應達數十 MB，必須帶日期窗口
# （滾動 14 天）；故事連結用 API 回傳的 cpsc.gov 召回內頁，不用 API
# 網址。FSA 列表端點在 data.food.gov.uk（只作後台抓取），故事連結
# 用每筆的 alertURL（alerts.food.gov.uk 警示頁）。
CPSC_RECALL_WINDOW_DAYS = 14


def _api_item(source: dict[str, str], title: str, url: str,
              description: str, published: str) -> dict[str, Any] | None:
    safe_url = _normalize_article_url(url)
    if not title or not safe_url or not source_host_matches(source["id"], safe_url):
        return None
    return {
        "sourceId": source["id"],
        "sourceName": source["name"],
        "category": source["category"],
        "region": source["region"],
        "continentHint": source.get("continent", ""),
        "title": title,
        "url": safe_url,
        "description": description[:600],
        "author": "",
        "publishedAt": _parse_date(published).isoformat(),
    }


def fetch_cpsc_api_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    end = dt.datetime.now(dt.timezone.utc)
    start = end - dt.timedelta(days=CPSC_RECALL_WINDOW_DAYS)
    query = urllib.parse.urlencode({
        "format": "json",
        "RecallDateStart": start.strftime("%Y-%m-%d"),
        "RecallDateEnd": end.strftime("%Y-%m-%d"),
    })
    req = urllib.request.Request(
        f"{source['url']}?{query}",
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/json",
        },
    )
    try:
        rows = _request_json(req, timeout=30)
    except Exception as exc:
        print(f"SKIP: {source['name']} API 抓取失敗（{type(exc).__name__}），自動改用下一個替補來源")
        return []
    if not isinstance(rows, list):
        print(f"SKIP: {source['name']} API 回傳格式不符（非陣列），自動改用下一個替補來源")
        return []
    rows.sort(key=lambda row: str(row.get("RecallDate") or ""), reverse=True)
    items: list[dict[str, Any]] = []
    for row in rows:
        item = _api_item(
            source,
            _strip_html(str(row.get("Title") or "")),
            str(row.get("URL") or ""),
            _strip_html(str(row.get("Description") or "")),
            str(row.get("RecallDate") or ""),
        )
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    if not items:
        print(f"SKIP: {source['name']} 近 {CPSC_RECALL_WINDOW_DAYS} 天無召回資料，自動改用下一個替補來源")
    return items


def fetch_fsa_api_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        source["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; TransBrief/1.0; +https://transbriefdaily.github.io/NEWS/)",
            "Accept": "application/json",
        },
    )
    try:
        data = _request_json(req, timeout=30)
    except Exception as exc:
        print(f"SKIP: {source['name']} API 抓取失敗（{type(exc).__name__}），自動改用下一個替補來源")
        return []
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        print(f"SKIP: {source['name']} API 回傳格式不符（無 items），自動改用下一個替補來源")
        return []
    items: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        desc_parts: list[str] = []
        problems = row.get("problem") or []
        if problems and isinstance(problems[0], dict):
            risk = problems[0].get("riskStatement")
            if risk:
                desc_parts.append(str(risk))
        products = row.get("productDetails") or []
        names = [str(p.get("productName")) for p in products
                 if isinstance(p, dict) and p.get("productName")]
        if names:
            desc_parts.append("Products: " + ", ".join(names[:3]))
        item = _api_item(
            source,
            _strip_html(str(row.get("shortTitle") or row.get("title") or "")),
            str(row.get("alertURL") or ""),
            _strip_html(" ".join(desc_parts)),
            str(row.get("created") or ""),
        )
        if item:
            items.append(item)
        if len(items) >= max_items:
            break
    if not items:
        print(f"SKIP: {source['name']} API 無可用警示，自動改用下一個替補來源")
    return items


def fetch_source_articles(source: dict[str, str], max_items: int = 5) -> list[dict[str, Any]]:
    if source.get("fetch") == "html_list":
        return fetch_html_list_articles(source, max_items=max_items)
    if source.get("fetch") == "cwa_api":
        return fetch_cwa_api_articles(source, max_items=max_items)
    if source.get("fetch") == "jma_feed":
        return fetch_jma_feed_articles(source, max_items=max_items)
    if source.get("fetch") == "cpsc_api":
        return fetch_cpsc_api_articles(source, max_items=max_items)
    if source.get("fetch") == "fsa_api":
        return fetch_fsa_api_articles(source, max_items=max_items)
    return fetch_feed_articles(source, max_items=max_items)


def _log_candidate_pool(collected: list[dict[str, Any]]) -> None:
    counts: dict[str, int] = {}
    for entry in collected:
        key = str(entry.get("continentHint") or entry.get("category") or "?")
        counts[key] = counts.get(key, 0) + 1
    print(f"INFO: 候選池 {len(collected)} 則，洲別分布 {counts}", flush=True)


def source_health_summary(health: dict[str, dict[str, Any]]) -> str:
    ok = [f"{name}:{info.get('count', 0)}" for name, info in health.items() if info.get("ok")]
    bad = [name for name, info in health.items() if not info.get("ok")]
    return f"來源健康摘要：成功 {len(ok)} 個（{'、'.join(ok) or '無'}）；失敗/略過 {len(bad)} 個（{'、'.join(bad) or '無'}）"


def collect_diverse_articles() -> list[dict[str, Any]]:
    """Build a geographically balanced candidate pool.

    Every source is fetched once (cached), then candidates are taken
    round-robin across editorial groups so no region can fill the pool
    before the others are even fetched. The old version took up to 7
    Oceania plus 8+ Taiwan items into an 18-item pool and returned before
    China, Europe, Africa, North America or South America were fetched,
    which made the six-continent requirement almost impossible to meet.
    """
    by_id = {source["id"]: source for source in SOURCE_CATALOG}
    cache: dict[str, list[dict[str, Any]]] = {}
    deadline = time.monotonic() + SOURCE_FETCH_BUDGET_SECONDS
    SOURCE_HEALTH.clear()

    def entries_for(source_id: str) -> list[dict[str, Any]]:
        if source_id not in cache:
            source = by_id.get(source_id)
            if source is None:
                cache[source_id] = []
            elif time.monotonic() > deadline:
                print(f"WARN: 來源抓取超過總預算 {SOURCE_FETCH_BUDGET_SECONDS} 秒，略過 {source['name']}，用已抓到的候選池繼續")
                SOURCE_HEALTH[source["name"]] = {"ok": False, "count": 0, "reason": "budget"}
                cache[source_id] = []
            else:
                cache[source_id] = fetch_source_articles(source, max_items=8)
                SOURCE_HEALTH[source["name"]] = {
                    "ok": bool(cache[source_id]),
                    "count": len(cache[source_id]),
                }
        return cache[source_id]

    def finish() -> list[dict[str, Any]]:
        _log_candidate_pool(collected)
        tw_n = sum(1 for e in collected if zone_of_story(e) == "taiwan")
        print(f"INFO: 候選池分區 台灣 {tw_n} 則、國際 {len(collected) - tw_n} 則", flush=True)
        if tw_n < 7:
            print(f"WARN: 台灣候選只有 {tw_n} 則（<7），本版可能需要台灣存檔補位或保留上一版", flush=True)
        print(f"INFO: {source_health_summary(SOURCE_HEALTH)}", flush=True)
        if len(collected) < 14:
            print(f"WARN: 候選池只有 {len(collected)} 則（低於 14），本版可能需要補位或保留上一版", flush=True)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if summary_path:
            try:
                with open(summary_path, "a", encoding="utf-8") as fh:
                    fh.write(f"- 候選池 {len(collected)} 則\n- {source_health_summary(SOURCE_HEALTH)}\n")
            except OSError:
                pass
        return collected

    # Taiwan first with a reserved quota: the old order put Taiwan sixth
    # and the 42-item cap filled up before Taiwan sources were visited,
    # capping Taiwan candidates at 4 and making 台灣7 impossible.
    group_order = [
        "china", "europe", "africa", "south_america",
        "oceania", "north_america", "asia",
    ]
    target_candidates = 42
    collected: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    # 跨版重複比對（網站程式自己弄）：近 6 版已刊新聞以網址、
    # 標題相似度、事件指紋比對；無新進展擋下，有新數字標事件更新。
    history: list[dict[str, Any]] = []
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
        history = edition_ops.history_stories(archive, editions=6)
    except (OSError, json.JSONDecodeError):
        history = []
    per_source: dict[str, int] = {}

    def try_add(entry: dict[str, Any]) -> bool:
        title_key = str(entry.get("title") or "").strip().lower()
        url_key = "url:" + str(entry.get("url") or "").strip().lower()
        if not title_key or title_key in seen_titles or url_key in seen_titles:
            return False
        verdict = edition_ops.duplicate_verdict(entry, history)
        if verdict["duplicate"]:
            DEDUP_STATS["blocked"] += 1
            print(f"SKIP: 跨版重複擋下 {entry.get('title')}（{verdict['reason']}）", flush=True)
            return False
        entry = dict(entry)
        if verdict["is_update"]:
            DEDUP_STATS["event_updates"] += 1
            entry["eventUpdate"] = True
            entry["eventUpdateNote"] = f"事件更新：與已刊「{verdict['matched_title']}」同事件，出現新數字/進展。"
        try:
            published = dt.datetime.fromisoformat(str(entry.get("publishedAt") or ""))
            if published.tzinfo is None:
                published = published.replace(tzinfo=TZ_TPE)
            if (dt.datetime.now(TZ_TPE) - published).total_seconds() > 48 * 3600:
                return False
        except ValueError:
            pass
        if not source_host_matches(str(entry.get("sourceId") or ""), str(entry.get("url") or "")):
            print(f"SKIP: 來源機關與連結網域不一致，淘汰候選 {entry.get('title')}（{entry.get('url')}）", flush=True)
            return False
        if not article_url_is_live(str(entry.get("url") or ""), expected_title=str(entry.get("title") or "")):
            print(f"SKIP: 原文連結已失效，淘汰候選 {entry.get('title')}（{entry.get('url')}）", flush=True)
            return False
        source_id = str(entry.get("sourceId") or "")
        # NASA is capped at one story per edition; cap it in the pool too.
        if source_id == "nasa" and per_source.get("nasa", 0) >= 1:
            return False
        if per_source.get(source_id, 0) >= 4:
            return False
        entry = dict(entry)
        entry["sourceIndex"] = len(collected)
        collected.append(entry)
        seen_titles.add(title_key)
        seen_titles.add(url_key)
        per_source[source_id] = per_source.get(source_id, 0) + 1
        return True

    # Phase 1: reserve Taiwan candidates (round-robin over the four
    # Taiwan sources, per-source cap 4) up to TAIWAN_CANDIDATE_RESERVE.
    for round_index in range(4):
        for source_id in SOURCE_FALLBACK_GROUPS["taiwan"]:
            entries = entries_for(source_id)
            ordered = entries[round_index:] + entries[:round_index]
            for entry in ordered:
                if try_add(entry):
                    break
            if sum(1 for e in collected if zone_of_story(e) == "taiwan") >= TAIWAN_CANDIDATE_RESERVE:
                break
        if sum(1 for e in collected if zone_of_story(e) == "taiwan") >= TAIWAN_CANDIDATE_RESERVE:
            break
    # Phase 2: round-robin the international groups into the rest of
    # the 42-item pool (at least 30 slots remain for international).
    for round_index in range(4):
        added_this_round: set[str] = set()
        for group in group_order:
            for source_id in SOURCE_FALLBACK_GROUPS.get(group, []):
                if source_id in added_this_round:
                    continue
                entries = entries_for(source_id)
                # Prefer the round-th item, then any unused item from this source.
                ordered = entries[round_index:] + entries[:round_index]
                for entry in ordered:
                    if try_add(entry):
                        added_this_round.add(source_id)
                        break
                if len(collected) >= target_candidates:
                    return finish()
    # Fill any remaining space from global sources not in a group above.
    for source in SOURCE_CATALOG:
        for entry in entries_for(source["id"]):
            try_add(entry)
            if len(collected) >= target_candidates:
                return finish()
    return finish()


# ------------------------------------------------------------------
# 共用池子寫稿層（第 2 層第一步，2026-12-29 站主核准）：僅 12:00 版
# 先試池子快照供稿（pool_consume），成功就取代 collect_diverse_
# articles 的現行抓料，後續選稿／寫稿／驗證流程完全不變；失敗、
# 無合格快照或池子路徑出任何例外，一律印一行原因並完整退回現行
# 抓料。07:00／18:00 版不讀快照、不碰帳本（_pool_noon_supply 對
# 非 12:00 版直接回 None）。TRANSBRIEF_POOL_NOON=off 可關閉池子
# 路徑（預設開）。帳本 claim 在選定稿件時、mark_published 在發布
# 成功後，兩者失敗都只 WARN，不擋版——三版必出優先。

def _pool_edition_id(today_str: str, now: dt.datetime) -> str:
    """帳本用 edition_id：沿用池子層時段命名（YYYY-MM-DD-1200，
    時段判定與全站相同，走 edition_ops.slot_for_hour）。"""
    slot = edition_ops.slot_for_hour(now.hour).replace(":", "")
    return f"{today_str}-{slot}"


def _pool_noon_supply(
    now: dt.datetime, today_str: str,
) -> list[dict[str, Any]] | None:
    """12:00 版試用池子快照供稿；回候選清單或 None（走現行抓料）。

    只接管直接出刊路徑：預排準備模式（TRANSBRIEF_DATA_DIR 指定時，
    _DATA_DIR_OVERRIDE 非空）有自己的暫存／切換語意，本步不碰，
    直接回 None 走現行抓料（不讀快照、不印字）。
    """
    if edition_ops.slot_for_hour(now.hour) != "12:00":
        return None
    if _DATA_DIR_OVERRIDE:
        return None
    if os.environ.get("TRANSBRIEF_POOL_NOON", "").strip().lower() == "off":
        print("INFO: 池子寫稿層：TRANSBRIEF_POOL_NOON=off，本版略過池子快照，走現行抓料", flush=True)
        return None
    try:
        import pool_consume
        snapshot, reason = pool_consume.pick_snapshot(now)
        if snapshot is None:
            print(f"INFO: 池子寫稿層：池子快照不採用：{reason}，改用現行抓料", flush=True)
            return None
        candidates, filtered, reason = pool_consume.to_candidates(snapshot)
        if candidates is None:
            print(f"INFO: 池子寫稿層：池子快照不採用：{reason}，改用現行抓料", flush=True)
            return None
        if len(candidates) < ZONE_STORY_MIN * 2:
            print(
                f"INFO: 池子寫稿層：池子快照不採用：帳本過濾後候選僅 "
                f"{len(candidates)} 則，不足每區最低 {ZONE_STORY_MIN} 則"
                "的總量門檻，改用現行抓料", flush=True)
            return None
        print(
            f"INFO: 池子寫稿層：採用快照 slot={snapshot.get('slot')} "
            f"generated_at={snapshot.get('generated_at')}，"
            f"候選 {len(candidates)} 則，帳本濾掉 {filtered} 則",
            flush=True)
        return candidates
    except Exception as exc:  # 池子路徑例外不得讓版次失敗
        print(
            f"INFO: 池子寫稿層：池子快照不採用：池子路徑例外 "
            f"{type(exc).__name__}: {exc}，改用現行抓料", flush=True)
        return None


def _pool_fingerprint_map(
    articles: list[dict[str, Any]],
) -> dict[tuple[int, str, str], str]:
    """池子供稿候選的身分對照表 {(sourceIndex, sourceId, 正規化
    url): fingerprint}；現行抓料的候選沒有 fingerprint → 空表。
    發布標記時以 (sourceIndex, sourceId, url) 三項對照，避免暫存
    撈回稿的舊 sourceIndex 與池子候選撞號誤標。"""
    mapping: dict[tuple[int, str, str], str] = {}
    for article in articles:
        fingerprint = str(article.get("fingerprint") or "").strip()
        idx = article.get("sourceIndex")
        if not fingerprint or not isinstance(idx, int):
            continue
        key = (idx, str(article.get("sourceId") or ""),
               _normalize_article_url(str(article.get("url") or "")))
        mapping[key] = fingerprint
    return mapping


def _pool_claim_selected(
    articles: list[dict[str, Any]], used_indices: set[int],
    fp_map: dict[tuple[int, str, str], str],
    today_str: str, now: dt.datetime,
) -> None:
    """選定稿件時向帳本領稿（2 小時租約）；失敗只 WARN，不擋版。"""
    try:
        import pool_ledger
        edition_id = _pool_edition_id(today_str, now)
        by_index = {int(a["sourceIndex"]): a for a in articles
                    if isinstance(a.get("sourceIndex"), int)}
        claimed = 0
        for idx in sorted(used_indices):
            article = by_index.get(idx)
            if not article:
                continue
            key = (idx, str(article.get("sourceId") or ""),
                   _normalize_article_url(str(article.get("url") or "")))
            fingerprint = fp_map.get(key)
            if not fingerprint:
                continue
            if pool_ledger.claim(
                    fingerprint, edition_id,
                    title=str(article.get("title") or ""),
                    url=str(article.get("url") or "")):
                claimed += 1
            else:
                print(f"WARN: 池子帳本領稿未成功（{fingerprint}），本版照常出刊", flush=True)
        print(f"INFO: 池子寫稿層：選定稿件已向帳本領稿 {claimed} 則", flush=True)
    except Exception as exc:
        print(f"WARN: 池子帳本領稿失敗（不影響出刊）：{exc}", flush=True)


def _pool_mark_published(
    fp_map: dict[tuple[int, str, str], str],
    stories: list[dict[str, Any]],
    today_str: str, now: dt.datetime,
) -> None:
    """發布成功後，把本版實際刊出的池子稿標 published；失敗只
    WARN，不擋版。以 (sourceIndex, sourceId, url) 對照，只標本版
    真正刊出的池子稿（含換選換入者）。"""
    if not fp_map:
        return
    try:
        import pool_ledger
        edition_id = _pool_edition_id(today_str, now)
        marked = 0
        for story in stories:
            idx = story.get("sourceIndex")
            if not isinstance(idx, int):
                continue
            key = (idx, str(story.get("sourceId") or ""),
                   _normalize_article_url(str(story.get("url") or "")))
            fingerprint = fp_map.get(key)
            if fingerprint and pool_ledger.mark_published(fingerprint, edition_id):
                marked += 1
        print(f"INFO: 池子寫稿層：發布後帳本標記已發布 {marked} 則", flush=True)
    except Exception as exc:
        print(f"WARN: 池子帳本發布標記失敗（不影響出刊）：{exc}", flush=True)


def clean_zh_text(value: object) -> str:
    text = str(value or "").strip()
    # validate_news.py rejects Cyrillic/Hebrew/Arabic script in zh fields;
    # drop those characters here so one foreign name cannot kill the edition.
    text = re.sub(r"[\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff]+", "", text)
    # Strip Latin diacritics (Ōpōtiki -> Opotiki): macrons read as garbled
    # text to readers and break TTS pronunciation.
    text = "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )
    text = normalize_zh_numbers(text)
    # Half-width punctuation inside Chinese text (e.g. "凍漲,政府") reads
    # as a typo; convert it when it touches a CJK character. Decimals and
    # English phrases keep their half-width marks.
    for half, full in {",": "，", ";": "；", ":": "：",
                       "?": "？", "!": "！"}.items():
        text = re.sub(rf"(?<=[\u4e00-\u9fff』」）。])\{half}(?=[\u4e00-\u9fff『「（\s]|$)",
                      full, text)
    text = re.sub(r"(?<=[\u4e00-\u9fff』」）])\.(?=[\u4e00-\u9fff『「（\s]|$)", "。", text)
    # Half-width parentheses around Chinese text -> full-width
    text = re.sub(r"\((?=[^)]*[\u4e00-\u9fff])", "（", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff。])\)", "）", text)
    text = text.replace("。），", "），").replace("。),", "），")
    text = re.sub(r"(?<=[\u4e00-\u9fff]),(?=（)", "，", text)
    text = re.sub(r"\s+", " ", text).strip()
    for source, target in {"奈洛بي": "奈洛比", "奈洛بى": "奈洛比"}.items():
        text = text.replace(source, target)
    return text


def _is_zh_text(value: object) -> bool:
    """True when text is predominantly Chinese (not English original)."""
    text = str(value or "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return cjk >= 4 and cjk >= latin


def _zh_summary_from(body: str, title: str) -> str:
    """Derive a Chinese summary from Chinese body text."""
    first = re.split(r"。", str(body or ""))[0].strip()
    if _is_zh_text(first):
        return first + "。" if len(first) <= 110 else first[:110].rstrip("，、；：") + "。"
    return (title + "。") if _is_zh_text(title) else "本則新聞重點請看內文。"


def source_license(source: dict[str, Any]) -> tuple[str, str]:
    """具標示效力的授權文字＋授權條款連結（不是原文連結）。

    source 是候選 dict（sourceId/sourceName/title/publishedAt/author）
    或 catalog dict（id/name）。台灣來源顯名＋第1版聲明；CC BY 來源
    （歐盟執委會）三要素（標示＋授權連結＋標明改寫）；美國來源事實標示。
    """
    sid = str(source.get("sourceId") or source.get("id") or "")
    meta = license_metadata(sid)
    name = str(source.get("sourceName") or source.get("name") or sid).strip()
    title = str(source.get("title") or "").strip()
    author = str(source.get("author") or "").strip()
    year = str(source.get("publishedAt") or "")[:4]
    title_part = f"〈{title}〉" if title else ""
    if sid in TAIWAN_SOURCE_IDS:
        # 農業部宣告未明文採 OGDL，不得標示第1版。
        basis = ("依農業部網站資料開放宣告利用" if sid == "moa"
                 else "依政府資料開放授權條款－第1版利用")
        text = (f"資料來源：{name}" + (f"（{year}）" if year.isdigit() else "")
                + f"{title_part}，{basis}；"
                  "本頁為 TransBrief 摘要改寫")
        return text, meta["license_url"]
    if sid == "eu_commission":
        return (f"來源：{name}{title_part}，{meta['license_name']}，經摘要改寫",
                meta["license_url"])
    if sid == "global_voices":
        who = f"{author}／" if author else ""
        return (f"來源：{who}Global Voices{title_part}，CC BY 3.0，經摘要改寫",
                meta["license_url"])
    if sid.startswith("un_"):
        return (f"來源：UN News{title_part}；本頁為 TransBrief 自撰摘要，"
                "原文見連結", meta["license_url"])
    if sid == "govuk":
        return (f"Source: GOV.UK{title_part}, Open Government Licence v3.0; "
                "summarised by TransBrief", meta["license_url"])
    if sid == "beehive":
        return (f"Source: Beehive, New Zealand Government{title_part}; "
                "summarised by TransBrief", meta["license_url"])
    # 美國聯邦來源：事實性標示，不暗示背書。
    return (f"Source: {name}{title_part}; summarised by TransBrief, "
            f"not endorsed by {name}", meta["license_url"])

BUILTIN_GEMINI_MODELS = (
    # 2026-12-27 晚間探針實測（Actions Run 52110846689）：gemini-2.5-flash-lite 在本專案
    # ListModels 列得到、generateContent 卻回 404（Google 限制 2.5 系列僅供舊用戶），
    # 故第一優先改為實測 HTTP 200 的 gemini-3.5-flash-lite；2.5 保留在名單最後作後備
    # （日後若開放存取可自動啟用），其餘相對順序不變。
    # 2026-12-28 站主決策（帳單核對）：只保留 Lite 級便宜模型。高價模型
    # （gemini-4-hydrogen、gemini-3.8-flash、gemini-3.6-flash、gemini-3-flash-preview、
    # gemini-flash-latest）自輪替移除——2026-12-27 帳單估值 US$64.22 中這幾支占九成，
    # 預付金實際扣款也由它們主導；稿源不足時改走沒料階梯與人工頂版，不再用貴模型硬湊。
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
)


def classify_http_error(code: int) -> str:
    """429=quota (switch model), 404=dead model, 5xx/408=overload (back off)."""
    if code == 429:
        return "quota"
    if code == 404:
        return "dead"
    if code in (408, 500, 502, 503, 504):
        return "overload"
    return "other"


def parse_retry_after(detail: str) -> float | None:
    match = re.search(r"retry-after['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)", str(detail), re.I)
    if not match:
        match = re.search(r"retry in (\d+(?:\.\d+)?)s", str(detail), re.I)
    return float(match.group(1)) if match else None


def backoff_seconds(step: int, retry_after: float | None = None, jitter: float | None = None) -> float:
    """Exponential backoff 5->15->30->60s; Retry-After wins (capped 90s)."""
    if retry_after is not None and retry_after > 0:
        return min(retry_after, 90.0)
    base = (5.0, 15.0, 30.0, 60.0)[min(max(step, 0), 3)]
    return base + (random.uniform(0, 5) if jitter is None else jitter)



def discover_model_v1beta(api_key: str) -> str:
    """Query v1beta and return only a currently listed text-generation model."""
    global DISCOVERED_MODELS
    api_version = "v1beta"
    list_url = f"{GEMINI_BASE_URL}/{api_version}/models?pageSize=1000"
    request = urllib.request.Request(
        list_url,
        headers={"x-goog-api-key": api_key},
    )
    try:
        payload = _request_json(request)
    except RuntimeError as exc:
        # ListModels failing must not abandon the edition: fall back to
        # the built-in known model list (dead ones are excluded on 404).
        print(f"WARN: v1beta ListModels 失敗，改用內建模型清單：{exc}")
        DISCOVERED_MODELS = list(BUILTIN_GEMINI_MODELS)
        preferred = os.environ.get("GEMINI_MODEL", "").strip()
        return preferred if preferred in DISCOVERED_MODELS else DISCOVERED_MODELS[0]

    models = payload.get("models", [])
    supported: list[str] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue
        name = str(item.get("name", "")).removeprefix("models/").strip()
        lowered = name.lower()
        # 只保留文字模型；排除圖片、嵌入、影片、TTS（2.5 系列自 2026-12-27 起為第一優先，不排除）。
        if name and not any(
            tag in lowered for tag in ("embedding", "imagen", "veo", "tts", "audio", "image")
        ):
            supported.append(name)

    DISCOVERED_MODELS = supported[:]
    print(f"INFO: v1beta 可用 generateContent 模型數={len(supported)} -> {supported[:15]}")

    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    if preferred and preferred in supported:
        return preferred

    # 只從本次 API 實際回傳的清單挑選，不呼叫猜測或過時 ID。
    preferred_order = BUILTIN_GEMINI_MODELS
    ordered = [name for name in preferred_order if name in supported]
    # Backup: other Lite models only (2026-12-28 站主決策：高價 Flash 不得經探索
    # 後備路徑回到輪替）；except known 404/429 omni and 2.5 series.
    ordered.extend(name for name in supported if name not in ordered and "flash-lite" in name.lower() and "omni" not in name.lower() and "2.5" not in name)
    if not ordered:
        raise RuntimeError("v1beta 沒有可用的 Gemini 文字生成模型")
    DISCOVERED_MODELS[:] = ordered
    preferred = os.environ.get("GEMINI_MODEL", "").strip()
    if preferred and preferred in ordered:
        return preferred
    if preferred and preferred not in ordered:
        print(f"WARN: GEMINI_MODEL={preferred} 不在本次 API 清單，忽略並改用 {ordered[0]}")
    return ordered[0]


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.IGNORECASE | re.MULTILINE)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise json.JSONDecodeError("No JSON object found", cleaned, 0)
    return json.loads(cleaned[start : end + 1])


_TAIWAN_SOURCE_IDS = {"tw_ey", "moea", "nstc", "moa"}
_CHINA_EVIDENCE = r"中國|china|香港|hong kong|澳門|macau|北京|上海|廣州|深圳|習近平|大陸"
_OCEANIA_EVIDENCE = r"澳洲|澳大利亞|紐西蘭|新西蘭|太平洋|斐濟|薩摩亞|東加|巴布亞|australia|new zealand|pacific|fiji|samoa|tonga|papua"
# Edition is selected by TOPIC, not by region. Regions/continents are
# only where stories are fetched from; they are labelled for readers but
# no longer quota'd. The first four topics mirror the Taiwan-impact
# angles so the closing analysis follows from the stories themselves.
TOPIC_LABELS = {
    "security": ("安全與外交", "Security & diplomacy"),
    "energy": ("能源與物價", "Energy & prices"),
    "finance": ("金融與貿易", "Finance & trade"),
    "tech": ("科技與供應鏈", "Tech & supply chains"),
    "climate": ("氣候與災害", "Climate & disasters"),
    "health": ("健康與社會", "Health & society"),
    "culture": ("文化與生活", "Culture & life"),
}
_TOPIC_ALIASES = {
    "diplomacy": "security", "defense": "security", "defence": "security",
    "military": "security", "politics": "security", "world": "security",
    "economy": "finance", "business": "finance", "trade": "finance",
    "markets": "finance", "labor": "finance", "labour": "finance",
    "science": "tech", "space": "tech", "technology": "tech",
    "environment": "climate", "weather": "climate", "disaster": "climate",
    "society": "health", "education": "health",
    "arts": "culture", "sport": "culture", "sports": "culture",
    "taiwan": "security", "china": "security", "europe": "security",
    "africa": "security", "oceania": "culture", "south_america": "finance",
    "global": "security",
}
_TOPIC_KEYWORDS = {
    "security": r"外交|軍事|國防|戰爭|衝突|攻擊|襲擊|爆炸|入侵|停火|和談|軍隊|武器|制裁|北約|nato|軍演|飛彈|緝毒|毒品|走私|missile|war|military|defen[cs]e|sanction|diplomat|summit|峰會|難民|refugee|attack|explosion|invasion|ceasefire|troops|weapon|bombing|drug|narcotic|trafficking",
    "energy": r"能源|油價|天然氣|電力|電價|石油|再生能源|核能|energy|oil|gas price|electricity|renewable|nuclear|fuel",
    "finance": r"金融|股市|匯率|貿易|關稅|通膨|物價|航空|貨運|market|stock|trade|tariff|inflation|airline|cargo|econom",
    "tech": r"半導體|晶片|供應鏈|人工智慧|\bAI\b|科技|太空|衛星|semiconductor|chip|supply chain|artificial intelligence|satellite|space|nasa|technology",
    "climate": r"氣候|颱風|地震|洪水|乾旱|野火|暴雨|climate|typhoon|earthquake|flood|drought|wildfire|storm|hurricane",
    "health": r"健康|醫療|疫情|病毒|疫苗|醫院|防疫|廚餘|養豬|豬瘟|糧食|農業|植物保護|缺工|就業獎勵|求職|勞工|失業|罷工|health|medical|virus|vaccine|hospital|disease|outbreak|fao|food security|agricultur|plant protection|jobs|strike|labour|labor",
    "culture": r"文化|藝術|電影|音樂|體育|奧運|教育|culture|film|music|sport|olympic|education|festival",
}


def _story_slot(src: dict[str, Any], item: dict[str, Any]) -> str:
    """Map a story to one of the seven topic slots.

    Keyword evidence in the story itself wins over the model's category
    label, which wins over the source's default category.
    """
    title_text = " ".join(str(item.get(k) or "") for k in ("title", "enTitle")) \
        + " " + str(src.get("title") or "")
    body_text = " ".join(str(item.get(k) or "") for k in ("summary", "enSummary")) \
        + " " + str(src.get("description") or "")
    # 分類關鍵字加權（降級品質三招之一）：標題 x3、內文 x1，
    # 詞表補勞動/家庭照顧/職場等易錯詞（友善家庭曾誤標能源）。
    best = edition_ops.weighted_category(title_text, body_text)
    if best:
        return best
    cat = str(item.get("category") or src.get("category") or "").strip().lower()
    if cat in TOPIC_LABELS:
        return cat
    return _TOPIC_ALIASES.get(cat, "culture")

ZONE_STORY_TARGET = PUBLICATION_RULES["zone_story_target"]
ZONE_STORY_MIN = PUBLICATION_RULES["zone_story_min"]  # 彈性門檻（2026-12-26 站主批准）：每區最低 4 則重點版，低於 4 則才不出刊
MAX_SOURCE_PER_ZONE = PUBLICATION_RULES["max_per_zone_source"]
MAX_SOURCE_PER_EDITION = 3
MAX_CATEGORY_PER_ZONE = PUBLICATION_RULES["max_per_zone_category"]  # 與出刊門檻一致（2026-12-26）：每區單一分類最多 2 則，選稿階段先擋，避免整版被門檻退回
MAX_CATEGORY_PER_EDITION = 4
GEMINI_ATTEMPTS_PER_ZONE = 8


def _derived_zone(source: dict[str, Any]) -> str:
    """Derive a story zone from trusted candidate/archive source fields.

    The model's own ``zone`` value is never authoritative.  Taiwan ministry
    source IDs and an explicit TW region are Taiwan-zone; every other
    catalogued candidate is international-zone.
    """
    source_id = str(source.get("sourceId") or source.get("id") or "").strip()
    if source_id in TAIWAN_SOURCE_IDS:
        return "taiwan"
    if str(source.get("region") or "").strip().upper() == "TW":
        return "taiwan"
    return "international"


_VAGUE_IMPACT_RE = re.compile(
    r"將影響全球|可能影響全球|影響全球.{0,6}政策|參與空間|可作為.{0,8}參考|"
    r"值得.{0,4}關注|有助於提升|may affect global|global .{0,20}polic",
    re.I,
)
_IMPACT_PATH_RE = re.compile(
    r"台灣|taiwan", re.I)
_IMPACT_MECHANISM_RE = re.compile(
    r"透過|經由|傳導|供應鏈|進口|出口|訂單|價格|油價|電價|匯率|市場|航線|"
    r"航班|旅客|防疫|疫苗|糧食|飼料|晶片|半導體|能源|關稅|貿易|投資|"
    r"through|via|supply chain|import|export|price|market|trade|tariff|"
    r"energy|flight|touris|food|feed|chip|semiconductor",
    re.I,
)


def impact_has_concrete_path(zh: str, en: str) -> bool:
    """Direct/indirect Taiwan impact needs a named transmission path.

    Template inference ("將影響全球糧食供應鏈政策與台灣參與空間",
    "可作為台灣防疫參考") is rejected so the model must either write
    who/what in Taiwan is affected through which channel, or honestly
    return kind=none and have the block hidden.
    """
    text = f"{zh} {en}"
    if _VAGUE_IMPACT_RE.search(text):
        # Vague framing only survives with a concrete number + mechanism.
        if not (re.search(r"\d", text) and _IMPACT_MECHANISM_RE.search(text)):
            return False
    return bool(_IMPACT_PATH_RE.search(text) and _IMPACT_MECHANISM_RE.search(text))


def _valid_taiwan_score(value: object) -> bool:
    """與台灣關係分數合法值：0–3 的 int（bool 不算）。"""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3


def taiwan_relation_score(story: dict[str, Any]) -> int | None:
    """與台灣關係分數（0–3）——委託 redesign_rules 的唯一出處
    （2027-01-01 地基步收斂：原兩邊各有一份鏡像實作，定義以
    redesign_rules.taiwan_relation_score 為準，本函式只轉呼叫，
    禁止再複製第二份邏輯）。

    定義摘要：優先用寫稿時同一次 Gemini 輸出帶的 ``taiwanScore``
    欄位（0＝無關、1＝間接、2＝明顯、3＝直接）；沒有此欄位的稿子
    由 impact.kind 推導：none→0、indirect→1、direct→2。台灣區稿子
    不適用（kind=local）回傳 None；分數欄位不合法回傳 -1。
    """
    return shared_taiwan_relation_score(story)


def _impact_is_valid(impact: object, zone: str) -> bool:
    """Return whether an impact object is complete and zone-consistent."""
    if not isinstance(impact, dict):
        return False
    kind = str(impact.get("kind") or "").strip()
    relevant = impact.get("relevant")
    zh = str(impact.get("zh") or "").strip()
    en = str(impact.get("en") or "").strip()
    if kind=="none" and relevant is False and not zh and not en: return True
    if not zh or not en or not isinstance(relevant, bool):
        return False
    if zone == "taiwan":
        return kind == "local" and relevant is True
    if kind in ("direct", "indirect"):
        return relevant is True and impact_has_concrete_path(zh, en)
    if kind == "none":
        return relevant is False
    return False


def _normalized_model_story(
    item: dict[str, Any], src: dict[str, Any], zone: str
) -> dict[str, Any] | None:
    """Validate one model story against its trusted candidate source.

    ``sourceId``, ``zone`` and therefore licence treatment are derived from
    ``sourceIndex``.  A model-supplied value that disagrees rejects the
    story instead of being silently trusted or repaired.
    """
    derived_source_id = str(src.get("sourceId") or src.get("id") or "").strip()

    def _reject_draft(code: str, *, field: str = "", subkind: str = "",
                      detail: str = "",
                      fact_findings: list[dict[str, Any]] | None = None
                      ) -> None:
        """出生淘汰的單一出口（定案版設計三・第 5 步）：原
        WRITING_REJECTIONS 紀錄呼叫一字不改，另 append 一筆含
        欄位／子類／來源證據的明細（DRAFT_REJECTION_DETAILS），
        供 collect_zone 修復鏈認領、四段式錯誤訊息組裝。"""
        _note_writing_rejection(derived_source_id,
                                str(item.get("title") or ""), code)
        DRAFT_REJECTION_DETAILS.append({
            "sourceIndex": src.get("sourceIndex"),
            "sourceId": derived_source_id,
            "zone": zone,
            "code": code,
            "field": field,
            "subkind": subkind,
            "detail": detail,
            "factFindings": fact_findings or [],
        })

    if not derived_source_id or _derived_zone(src) != zone:
        _reject_draft("MODEL_FORMAT", field="sourceIndex",
                      subkind="structure",
                      detail="候補來源缺失，或來源分區與本區不符")
        return None
    supplied_source_id = str(item.get("sourceId") or "").strip()
    if supplied_source_id and supplied_source_id != derived_source_id:
        _reject_draft(
            "MODEL_FORMAT", field="sourceId", subkind="identity",
            detail=(f"稿件 sourceId「{supplied_source_id}」與候補來源"
                    f"「{derived_source_id}」不符"))
        return None
    supplied_zone = str(item.get("zone") or "").strip()
    if supplied_zone and supplied_zone != zone:
        _reject_draft(
            "MODEL_FORMAT", field="zone", subkind="identity",
            detail=f"稿件 zone「{supplied_zone}」與本區「{zone}」不符")
        return None
    if not _impact_is_valid(item.get("impact"), zone):
        _imp = item.get("impact") if isinstance(item.get("impact"), dict) else {}
        _reject_draft(
            "EVIDENCE", field="impact", subkind="impact",
            detail=(f"impact 結構或證據未過驗證（kind={_imp.get('kind')!r}、"
                    f"relevant={_imp.get('relevant')!r}、"
                    f"zh 有無={bool(str(_imp.get('zh') or '').strip())}、"
                    f"en 有無={bool(str(_imp.get('en') or '').strip())}）"))
        return None
    # 與台灣關係分數（2026-12-28 站主定案）：國際稿寫稿當下必須由同
    # 一次 Gemini 輸出帶 taiwanScore（0–3），且須與 impact 一致
    # （kind=none ⇔ 0 分；direct/indirect ⇔ 1–3 分）。缺失、超出
    # 0–3 或自相矛盾都是「這一則」不合格——逐則擋下，不整版擋。
    # 台灣區不使用此欄位，一律正規化為 None（貫徹全管線同一規則）。
    if zone == "international":
        score = item.get("taiwanScore")
        if not _valid_taiwan_score(score):
            _reject_draft(
                "MODEL_FORMAT", field="taiwanScore", subkind="score",
                detail=f"taiwanScore 缺失或不在 0–3：{score!r}")
            return None
        impact_kind = str(item["impact"]["kind"]).strip()
        if (impact_kind == "none") != (score == 0):
            _reject_draft(
                "MODEL_FORMAT", field="taiwanScore", subkind="score",
                detail=(f"taiwanScore={score} 與 impact kind={impact_kind} "
                        "不一致（none 必須 0 分、direct/indirect 必須 1–3 分）"))
            return None
    for field in ("title", "summary", "enTitle", "enSummary", "zhContent", "enContent"):
        if not str(item.get(field) or "").strip():
            _reject_draft(
                "ZH_FIELD" if field in ("title", "summary", "zhContent")
                else "EN_FIELD",
                field=field, subkind="empty",
                detail=f"欄位 {field} 空白")
            return None
    # 中文標題混英文字串（2026-12-30 站主核准 B 案）：與 publish_gate
    # 共用 redesign_rules.zh_title_latin_run 同一條規則，寫稿出生就
    # 逐則擋下，不讓缺陷稿進組版、到終驗才拖垮整版（2026-12-30
    # run #9 第 10 則事故）。逐則擋下、不整版擋：缺額由寫稿層既有
    # 備選／補位機制處理。留一行含違規字串的紀錄，避免靜默丟稿。
    from redesign_rules import zh_title_latin_run

    _latin_run = zh_title_latin_run(item.get("title"))
    if _latin_run is not None:
        print(
            f"INFO: 寫稿攔截：來源 {derived_source_id} 中文標題混英文字串"
            f"「{_latin_run}」，本則不採用",
            flush=True)
        _reject_draft(
            "ZH_FIELD", field="title", subkind="latin_title",
            detail=f"中文標題混入未翻譯英文字串「{_latin_run}」")
        return None
    importance = item.get("importance")
    if isinstance(importance, bool) or not isinstance(importance, int):
        _reject_draft(
            "MODEL_FORMAT", field="importance", subkind="importance",
            detail=f"importance 必須是 1–5 的整數，收到 {importance!r}")
        return None
    if not 1 <= importance <= 5:
        _reject_draft(
            "MODEL_FORMAT", field="importance", subkind="importance",
            detail=f"importance 超出 1–5：{importance}")
        return None

    # 最小事實關（定案版設計五・第 2 步）：對來源標題＋摘要跑
    # 譯名／數字／完成狀態比對。明確衝突（blocking）直接擋下、
    # 記 FACT_* 原因碼；其餘發現只記錄不擋，收進出刊紀錄供
    # 試跑期量測誤判率。零新增呼叫、純規則比對。
    try:
        _fact_findings = fact_gate.check_draft(
            item,
            f"{src.get('title') or ''}\n{src.get('description') or ''}")
    except fact_gate.FactGateError:
        raise
    except Exception as exc:
        # 事實關機制本身壞掉（W9）：不是這篇稿有問題，是把關
        # 失效——包成 FactGateError 一路中止本版，不得被寫稿
        # 迴圈的泛用 except 當成模型失敗吞掉。
        raise fact_gate.FactGateError(
            f"事實關執行失敗（來源 {derived_source_id}）：{exc!r}"
        ) from exc
    if _fact_findings:
        _note_fact_gate_findings(
            derived_source_id, str(item.get("title") or ""),
            _fact_findings, "gate",
            story_key=shared_story_id(src))
        _blocking = [f for f in _fact_findings if f.get("blocking")]
        if _blocking:
            _reject_draft(
                str(_blocking[0].get("type") or "FACT_GATE"),
                field=str(_blocking[0].get("field") or ""),
                subkind="fact",
                detail=str(_blocking[0].get("detail") or ""),
                fact_findings=_blocking)
            return None
        # 隔離（2027-01-02 修法包・方式三）：證據不足（verdict=
        # unverifiable）且重大的發現不擋、不進補稿重寫——重寫
        # 修不了錨點問題，刪數字過關正是要避免的傷害。整篇以
        # 專屬代碼 FACT_UNVERIFIABLE 隔離（補稿鏈處置 followup、
        # 不進版面），問題點已逐項寫入出刊紀錄（verdict=
        # unverifiable、quarantine=True）標示待複核；其餘故事
        # 照常組版出刊，不再因一篇無法判定就整版停發。
        _quarantine = [f for f in _fact_findings if f.get("quarantine")]
        if _quarantine:
            _reject_draft(
                "FACT_UNVERIFIABLE",
                field=str(_quarantine[0].get("field") or ""),
                subkind="unverifiable",
                detail=str(_quarantine[0].get("detail") or ""),
                fact_findings=_quarantine)
            return None

    normalized = dict(item)
    normalized["sourceId"] = derived_source_id
    normalized["zone"] = zone
    normalized["category"] = _story_slot(src, item)
    normalized["taiwanScore"] = (
        item.get("taiwanScore") if zone == "international" else None
    )
    normalized["impact"] = {
        "kind": str(item["impact"]["kind"]).strip(),
        "zh": str(item["impact"]["zh"]).strip(),
        "en": str(item["impact"]["en"]).strip(),
        "relevant": item["impact"]["relevant"],
    }
    return normalized


def _call_draft_rewrite(
    zone: str, jobs: list[dict[str, Any]], today: str,
    deadline_obj: Any = None, slim_zone: str | None = None,
) -> tuple[dict[str, dict[str, Any]], int, bool]:
    """帶錯重寫的合批呼叫（定案版設計三・3.2/3.5・第 5 步）。

    同區同輪的待修稿合併成一次呼叫；沿用寫稿的 Lite 模型清單與
    輪替（discover_model_v1beta＋DISCOVERED_MODELS）、GEMINI_STATS
    計數、HTTP 400 關閉 schema 重試——與 _call_english_field_repair
    同一套機制，不新增模型、不繞過。每則 job 附四段式錯誤訊息＋
    來源原文（標題＋摘要，每輪重附），只回傳被點名欄位的修正值；
    impact 永遠不在 job 內（證據不足由程式判定，不呼叫模型）。
    回傳 ({job key: {欄位: 修正值}}, 實際 HTTP 嘗試數, 是否成功
    取得可用回應)。第三值是第 5 步三方審查修正 V5 的計次語意：
    呼叫失敗（429／timeout／schema 失敗／全模型失敗）回
    ok=False——呼叫端不得把失敗寫入快取、不得消耗故事的重寫
    輪次；但合批呼叫次數（note_batch_call）照計，因為 HTTP 嘗
    試確實發生、版本成本上限要擋的是嘗試量。任何失敗回傳空
    dict，絕不丟例外擋出刊。
    """
    if not jobs:
        return {}, 0, True
    # 精簡收斂（規格 5.A (a)）：本區已收斂 → 不發起本次呼叫，
    # 計一次被壓掉的呼叫、回 ok=False（呼叫端照 call_failed 語
    # 意處理：不耗輪次、不寫快取）。deadline_obj 為 None（開關
    # 關閉）時完全不檢查、行為與現行一致。
    if deadline_obj is not None and deadline_obj.check(
            slim_zone or zone, "repair"):
        deadline_obj.note_suppressed_call()
        print(f"INFO: 帶錯重寫：{zone} 區已進入精簡收斂，"
              "略過本次合批呼叫", flush=True)
        return {}, 0, False
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("WARN: 帶錯重寫略過：未設定 GEMINI_API_KEY", flush=True)
        return {}, 0, False
    try:
        first_model = discover_model_v1beta(api_key)
    except Exception as exc:
        print(f"WARN: 帶錯重寫略過：模型探索失敗：{exc}", flush=True)
        return {}, 0, False
    models = list(dict.fromkeys([first_model] + DISCOVERED_MODELS))
    field_properties: dict[str, Any] = {
        name: {"type": "STRING"}
        for name in ("title", "summary", "enTitle", "enSummary",
                     "zhContent", "enContent")
    }
    field_properties.update({
        "taiwanScore": {"type": "INTEGER"},
        "importance": {"type": "INTEGER"},
    })
    response_schema = {
        "type": "OBJECT",
        "properties": {
            "fixes": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "key": {"type": "STRING"},
                        "fields": {
                            "type": "OBJECT",
                            "properties": field_properties,
                        },
                    },
                    "required": ["key", "fields"],
                },
            },
        },
        "required": ["fixes"],
    }
    prompt = {
        "date": today,
        "zone": zone,
        "task": "draft_rewrite",
        "promptVersion": draft_repair.PROMPT_VERSION,
        "jobs": jobs,
        "instructions": (
            "這是帶錯重寫：每則 job 是一份被系統退稿的草稿，附四段式"
            "錯誤訊息（類型／位置／來源證據／允許修正範圍）、來源原文"
            "（sourceTitle＋sourceDescription）與被點名欄位的現值"
            "（current）。只修正 allowedFields 列出的欄位，其他欄位"
            "一律不要回傳、不要更動；impact 不在本次範圍內，不得輸出"
            "impact。修正內容的事實、數字、日期、人名只能來自來源原文"
            "與錯誤訊息的證據，不得新增來源原文沒有的內容。中文欄位"
            "用繁體中文（人名與機構用正確中文譯名、英文縮寫展開）、"
            "英文欄位用英文；數字一律用阿拉伯數字。taiwanScore 必須與"
            "現稿 impact 一致：kind=none 給 0、indirect 給 1 或 2、"
            "direct 給 2 或 3；importance 給 1 到 5 的整數。只回傳有"
            "修正的 job。回傳純 JSON（不要加說明文字）："
            "fixes[{key, fields{欄位: 修正值}}]，key 原樣複製輸入的 key。"
        ),
    }

    def build_body(schema_enabled: bool) -> bytes:
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
            "temperature": 0.2,
        }
        if schema_enabled:
            generation_config["responseSchema"] = response_schema
        return json.dumps(
            {
                "contents": [{"parts": [{"text": json.dumps(prompt, ensure_ascii=False)}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    schema_enabled = True
    pointer = 0
    attempts = 0
    while attempts < 3 and pointer < len(models):
        # 精簡收斂補洞（規格 5.A 新行為 1）：內部重試的「下一
        # 試」前先看 deadline——現行此迴圈無任何 deadline 檢查，
        # 一輪在途最多超支 3×45 秒；補後回到單次呼叫約 45 秒
        # 量級。第 1 試已在途／已發出者照常完成驗收（5.A (b)）。
        if (deadline_obj is not None and attempts >= 1
                and deadline_obj.check(slim_zone or zone, "repair")):
            deadline_obj.note_suppressed_call()
            print(
                f"INFO: 帶錯重寫：{zone} 區修復 deadline 到點，"
                f"停止內部重試（已嘗試 {attempts} 次）",
                flush=True)
            break
        current_model = models[pointer]
        endpoint = f"{GEMINI_BASE_URL}/v1beta/models/{current_model}:generateContent"
        request = urllib.request.Request(
            endpoint,
            data=build_body(schema_enabled),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": api_key,
            },
        )
        attempts += 1
        try:
            GEMINI_STATS["calls"] += 1
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
            response_text = payload["candidates"][0]["content"]["parts"][0]["text"]
            parsed = extract_json_object(response_text)
            fixes_value = parsed.get("fixes")
            if not isinstance(fixes_value, list):
                raise ValueError("fixes 不是清單")
            out: dict[str, dict[str, Any]] = {}
            for fix in fixes_value:
                if (isinstance(fix, dict)
                        and isinstance(fix.get("key"), str)
                        and isinstance(fix.get("fields"), dict)):
                    out[fix["key"]] = fix["fields"]
            print(
                f"INFO: 帶錯重寫：模型 {current_model} 第 {attempts} 次嘗試"
                f"回傳 {len(out)} 則修正",
                flush=True,
            )
            return out, attempts, True
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503):
                GEMINI_STATS[str(exc.code)] += 1
            if exc.code == 400 and schema_enabled:
                schema_enabled = False
                print(
                    f"WARN: 帶錯重寫：模型 {current_model} 不支援結構化輸出"
                    "（HTTP 400），關閉 responseSchema 後重試同模型",
                    flush=True,
                )
                continue
            print(
                f"WARN: 帶錯重寫：模型 {current_model} 失敗"
                f"（HTTP {exc.code}/{classify_http_error(exc.code)}），換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
        except Exception as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            print(
                f"WARN: 帶錯重寫：模型 {current_model} 回應無法使用：{exc}，"
                "換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
    return {}, attempts, False


def call_model(articles: list[dict[str, Any]], today: str) -> dict[str, Any]:
    """Collect Taiwan 7 + international 7 in two independent zone passes.

    Each pass only receives candidates from its own zone.  A 503, timeout,
    malformed JSON response or unusable story in one zone retries only that
    zone; stories already collected for the other zone are preserved.
    Partial results are returned for the caller's transparent fallback
    decision rather than being discarded.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未設定 GEMINI_API_KEY；金鑰只能放在 GitHub Secrets，本次更新停止")

    api_version = "v1beta"
    model = discover_model_v1beta(api_key)
    candidates = list(dict.fromkeys([model] + DISCOVERED_MODELS))
    if not candidates:
        raise RuntimeError("沒有可供 generateContent 使用的已驗證模型")
    print(f"INFO: Gemini 分區呼叫，模型順序 {candidates}")

    articles_by_zone: dict[str, list[dict[str, Any]]] = {
        "taiwan": [],
        "international": [],
    }
    for article in articles:
        if "sourceIndex" in article:
            articles_by_zone[_derived_zone(article)].append(article)

    started = time.monotonic()
    # 精簡收斂 deadline 物件（規格 5.A／5.E）：附加層，不取代
    # 既有檢查；W 預設 720（GEMINI_TIME_BUDGET_SECONDS），開關
    # 關閉時 budget 恆為 720 且物件停用、行為與現行一致。
    _slim_on = _slim_enabled()
    budget_seconds = (
        _slim_write_budget_seconds() if _slim_on
        else GEMINI_TIME_BUDGET_SECONDS)
    slim = SlimDeadline(started, budget_seconds, enabled=_slim_on)
    overall_deadline = slim.overall_deadline
    state: dict[str, Any] = {
        "exhausted_models": set(),
        "dead_models": set(),
        "model_pointer": 0,
        "schema_enabled": True,
        "backoff_step": 0,
        "attempt_log": [],
        "global_source_counts": {},
        "global_category_counts": {},
    }
    # 帶錯重寫 ledger（第 5 步）：本版單一實例，兩區共用計次與
    # 每版呼叫上限；TRANSBRIEF_AUDIT_DIR 有明設時綁定檔案持久
    # 化，同版重跑沿用計次與快取、不重複付費（見 draft_repair）。
    _run_id, _run_attempt = _run_id_attempt()
    _repair_events_mark = len(DRAFT_REPAIR_EVENTS)
    rewrite_ledger = draft_repair.RewriteLedger(today, _run_id)
    rewrite_ledger.bind_persistence(draft_repair.audit_root())
    state["rewrite_ledger"] = rewrite_ledger
    state["run_id"] = _run_id
    state["run_attempt"] = _run_attempt

    def response_schema() -> dict[str, Any]:
        impact_schema = {
            "type": "OBJECT",
            "properties": {
                "kind": {"type": "STRING"},
                "zh": {"type": "STRING"},
                "en": {"type": "STRING"},
                "relevant": {"type": "BOOLEAN"},
            },
            "required": ["kind", "zh", "en", "relevant"],
        }
        story_properties = {
            "sourceIndex": {"type": "INTEGER"},
            "sourceId": {"type": "STRING"},
            "zone": {"type": "STRING"},
            "importance": {"type": "INTEGER"},
            "taiwanScore": {"type": "INTEGER"},
            "impact": impact_schema,
            "continent": {"type": "STRING"},
            "country": {"type": "STRING"},
            "category": {"type": "STRING"},
            "title": {"type": "STRING"},
            "summary": {"type": "STRING"},
            "enTitle": {"type": "STRING"},
            "enSummary": {"type": "STRING"},
            "zhContent": {"type": "STRING"},
            "enContent": {"type": "STRING"},
        }
        analysis_properties = {
            key: {"type": "STRING"}
            for key in ("security", "energy", "finance", "tech", "conclusion")
        }
        return {
            "type": "OBJECT",
            "properties": {
                "hook": {"type": "STRING"},
                "stories": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": story_properties,
                        "required": list(story_properties),
                    },
                },
                "taiwanImpact": {
                    "type": "OBJECT",
                    "properties": analysis_properties,
                    "required": list(analysis_properties),
                },
                "taiwanImpactEn": {
                    "type": "OBJECT",
                    "properties": analysis_properties,
                    "required": list(analysis_properties),
                },
            },
            "required": ["hook", "stories", "taiwanImpact", "taiwanImpactEn"],
        }

    def build_body(
        zone: str,
        zone_articles: list[dict[str, Any]],
        used_indices: set[int],
        collected_count: int,
    ) -> bytes:
        zone_label = "台灣區" if zone == "taiwan" else "國際區"
        impact_rule = (
            "每則 impact 必須是 kind=local、relevant=true，zh 寫在地影響（影響誰、何時、讀者要做什麼），en 寫完整英文在地影響。"
            if zone == "taiwan"
            else "每則 impact 必須完整：kind=direct 或 indirect 時 relevant=true，zh/en 都要寫清對台灣的傳導路徑（影響台灣哪個產業/族群、透過什麼管道、盡量給數字），禁止「將影響全球…」「可作為台灣…參考」「台灣參與空間」等模板推論；寫不出具體路徑就用 kind=none、relevant=false，zh/en 說明為何沒有具體傳導路徑，寧可隱藏不硬湊。不得省略 impact。zhContent/enContent 只寫新聞事實，不要寫「對於台灣而言」分析段，台灣影響只放在 impact。"
        )
        score_rule = (
            "taiwanScore 每則填 0（台灣區不使用此欄位，系統會忽略，不要省略）。"
            if zone == "taiwan"
            else "每則必須給 taiwanScore「與台灣關係分數」：0＝與台灣無關、1＝間接（同產業或同區域背景）、2＝明顯（影響台灣市場、政策或供應鏈）、3＝直接（直接點名台灣或直接衝擊台灣民生）。分數必須與 impact 一致：kind=none 只能給 0，kind=indirect 給 1 或 2，kind=direct 給 2 或 3；分數缺失、超出 0–3 或與 impact 矛盾，該則會被系統逐則退稿。"
        )
        prompt = {
            "date": today,
            "zone": zone,
            "articles": [
                {**article, "derivedZone": zone}
                for article in zone_articles
            ],
            "instructions": (
                f"只可使用提供的 sourceIndex 與其事實，不得自行產生網址、時間、來源或數字。本次只處理{zone_label}，目標選出 {ZONE_STORY_TARGET} 則不同新聞；目前已累積 {collected_count} 則，只回傳尚未選用且能補足的新聞。"
                f"不可使用已選用的 sourceIndex：{sorted(used_indices)}。每個 sourceIndex 只能使用一次。"
                "sourceId 與 zone 必須原樣複製候選資料的 sourceId 與 derivedZone，不可自行更改。"
                "分類只能七類，不硬湊每類一則，分類必須符合標題：security安全與外交、energy能源與物價、finance金融與貿易、tech科技與供應鏈、climate氣候與災害、health健康與社會、culture文化與生活。category必須填這七個主題代碼之一。同一來源本區最多2則，同一分類本區最多3則；NASA最多一則並歸入tech。"
                "選稿先看重要性：影響範圍大、牽動政策/市場/安全/民生的新聞優先；例行公告類小新聞（商品抽查、局部停電、表揚頒獎、活動宣傳、會議花絮）除非沒有其他候選，否則不要選。熱門關鍵字優先（2027-01-02 08:00更新）：晶片管制法案一月二日生效、晶片出口管制現代化法案、高階AI晶片禁售中國、台廠客戶查核成本、經濟部影響中性、美方一百五十天盟友協商、中國反制、美國中國汽車禁令十五年、中國汽車禁至二零四二年、強烈大陸冷氣團、九縣市低溫特報、低溫橙色燈號、新北石門九點一度、合歡山飄雪、下週冷氣團更強低溫七度、一月八日最冷、東部海域規模四點九地震、最大震度二級、普發現金一萬元、總預算爭議、一月二十日預登記、一月二十六日首批入帳、兒少成長津貼一月四日申請、成長津貼分流登記、新生兒跌破十萬、元旦寶寶、少子化、最低工資三萬零九百元、軍公教調薪百分之四、文化幣開領、文化幣限平日領取、水庫光電板移滯洪池、環團反彈、核三重啟三原則、賴清德否認內閣改組、台灣就是台灣、豪豬法案、對台軍售十五天、台股封關大漲、CES展一月六日、台積電法說一月十四日、MyData紙本通知、桃機疏運航勤互援、林姿妙更裁、信大水泥案。含近期熱門關鍵字者可優先，但不得犧牲重要性與事實正確性。"
                "continent依新聞實際發生地正確標示，優先遵循 continentHint；只能使用Asia、Europe、Africa、North America、South America、Oceania。"
                "年份、日期數字、版本號、金額、百分比一律用阿拉伯數字（如2027年、1.0版、47%），禁止寫成中文數字（二○二七年、一。零版、百分之四十七）。"
                "用自己的文字撰寫繁體中文與英文標題、摘要與內文，不要逐字複製或逐句翻譯title或description。中文標題與hook盡量全中文，英文縮寫展開為中文名稱。摘要一句話不超過60字；zhContent寫兩段共180到300字；enContent寫90到140個英文單字。每則給importance重要度1到5。"
                + impact_rule
                + score_rule
                + "hook要具體點出本區最重要的兩三件事。taiwanImpact與taiwanImpactEn仍須提供五個欄位，只能根據本次回傳新聞推論；security/energy/finance/tech每段開頭標【直接影響】、【間接影響】或【無直接關聯】，英文對應[Direct impact]/[Indirect impact]/[No direct link]，並寫明原因與傳導路徑，無具體影響就標無直接關聯，不要寫套話。"
                "回傳純JSON（不要加說明文字）：hook, stories[{sourceIndex,sourceId,zone,importance,taiwanScore,impact{kind,zh,en,relevant},continent,country,category,title,summary,enTitle,enSummary,zhContent,enContent}], taiwanImpact{security,energy,finance,tech,conclusion}, taiwanImpactEn{security,energy,finance,tech,conclusion}。不足7則也要回傳已找到的，不要捏造。"
            ),
        }
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
            "temperature": 0.2,
        }
        if state["schema_enabled"]:
            generation_config["responseSchema"] = response_schema()
        return json.dumps(
            {
                "contents": [{"parts": [{"text": json.dumps(prompt, ensure_ascii=False)}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    def collect_zone(zone: str, zone_deadline: float) -> dict[str, Any]:
        zone_label = "台灣區" if zone == "taiwan" else "國際區"
        zone_articles = articles_by_zone[zone]
        source_map = {
            int(article["sourceIndex"]): article
            for article in zone_articles
            if isinstance(article.get("sourceIndex"), int)
        }
        collected: list[dict[str, Any]] = []
        collected_indices: set[int] = set()
        # 已寫好但未選入的稿子（超過每區目標、或被來源／分類上限擋下）
        # 不再直接丟棄：留作本版「換選修法」的備選池（同一次回應就
        # 產生的內容，不新增任何 Gemini 呼叫），上限同每區目標則數。
        spares: list[dict[str, Any]] = []
        spare_indices: set[int] = set()

        def offer_spare(normalized: dict[str, Any], source_index: int) -> None:
            if source_index in spare_indices or len(spares) >= ZONE_STORY_TARGET:
                return
            spares.append(normalized)
            spare_indices.add(source_index)

        # 寫稿出生淘汰的修復登記表（定案版設計三・第 5 步）：主
        # 迴圈逐稿認領 DRAFT_REJECTION_DETAILS 中屬於該稿的明細，
        # attempts 迴圈用盡仍缺額時由修復階段依固定順序處理。
        # 以 sourceIndex 為鍵：同一候補多次淘汰合併成一筆（第 5
        # 步三方審查修正 V1——保留全部錯誤代碼、主明細取最嚴重
        # 者，不再只留最後一筆）。
        repair_registry: dict[int, dict[str, Any]] = {}
        # V12：出現過 blocking 事實錯誤的候補索引——後續 attempts
        # 以 build_body 的 used_indices 排除機制不再讓模型重選
        # （黏住的不只是修復鏈，連重選都排除）。
        sticky_indices: set[int] = set()

        def _write_quarantine_now(entry: dict[str, Any],
                                  detail: dict[str, Any]) -> None:
            """淘汰當下即時寫稽核快照（V2）：不等修復階段——本區
            後來補滿、修復階段不啟動時，捏造稿也留得下快照。同
            draft 重寫同一檔名＝更新 findings、不重複寫檔。寫入
            失敗只 WARN、不擋出刊。"""
            try:
                entry["quarantine_path"] = (
                    draft_repair.write_quarantine_snapshot(
                        draft_repair.audit_root(),
                        run_id=state["run_id"],
                        run_attempt=state["run_attempt"],
                        story_id=entry["story_id"],
                        cluster=entry["cluster"],
                        draft_id=(f"{detail.get('sourceId') or ''}:"
                                  f"{entry['src'].get('sourceIndex')}"),
                        attempt=state["rewrite_ledger"].rounds_used(
                            entry["cluster"]) + 1,
                        model=str(entry.get("model") or ""),
                        detail=detail, item=entry["item"]))
                entry["quarantine_written"] = True
            except Exception as exc:
                print(f"WARN: 稽核快照即時寫入失敗（不擋出刊）：{exc}",
                      flush=True)

        def _register_rejection(item: dict[str, Any],
                                src: dict[str, Any], model_name: str,
                                detail: dict[str, Any]) -> None:
            """認領一筆出生淘汰進登記表：同候補合併（V1）、
            blocking 事實錯誤黏住 cluster＋排除重選（V1/V12）、
            並在淘汰當下寫稽核快照（V2）。"""
            ledger = state["rewrite_ledger"]
            source_index = int(src.get("sourceIndex"))
            entry = repair_registry.get(source_index)
            if entry is None:
                entry = {
                    "item": item, "src": src, "zone": zone,
                    "model": model_name, "details": [],
                    "cluster": ledger.cluster_for(src),
                    "story_id": shared_story_id(src),
                    "accepted": False, "routed": False,
                    "quarantine_written": False,
                }
                repair_registry[source_index] = entry
            entry["item"] = item
            entry["model"] = model_name
            entry["details"].append(detail)
            entry["detail"] = draft_repair.primary_detail(
                entry["details"])
            entry["codes"] = [str(d.get("code") or "")
                              for d in entry["details"]]
            entry["sticky_major"] = any(
                draft_repair.is_major_fact_error(d)
                for d in entry["details"])
            if draft_repair.is_major_fact_error(detail):
                ledger.mark_sticky(entry["cluster"])
                sticky_indices.add(source_index)
                _write_quarantine_now(entry, detail)
            elif ledger.is_sticky(entry["cluster"]):
                # 同 cluster 的其他來源稿：cluster 已黏住，本稿
                # 也排除重選（重寫排除在修復階段以 is_sticky 把關）。
                sticky_indices.add(source_index)

        def _mark_source_accepted(source_index: int) -> None:
            """同來源後來產出合格稿（收錄或備選）→ 登記表舊稿
            作廢：不進修復鏈、不計淘汰（其故事已出刊）。淘汰
            當下已寫的稽核快照保留——那是壞稿本身的稽核軌跡。"""
            entry = repair_registry.get(source_index)
            if entry is not None:
                entry["accepted"] = True

        def accept_story(normalized: dict[str, Any],
                         source_index: int) -> bool:
            """收納一則已通過出生驗證的稿：目標／來源／分類上限
            擋下 → 進備選池；否則收進 collected 並計數。主迴圈與
            第 5 步修復階段共用同一套收納規則（原主迴圈邏輯抽出
            、行為不變）。回傳 True 表示收進 collected。"""
            sid = normalized["sourceId"]
            category = normalized["category"]
            if (len(collected) >= ZONE_STORY_TARGET
                    or zone_source_counts.get(sid, 0) >= MAX_SOURCE_PER_ZONE
                    or state["global_source_counts"].get(sid, 0) >= MAX_SOURCE_PER_EDITION
                    or (sid == "nasa" and state["global_source_counts"].get(sid, 0) >= 1)
                    or zone_category_counts.get(category, 0) >= MAX_CATEGORY_PER_ZONE
                    or state["global_category_counts"].get(category, 0) >= MAX_CATEGORY_PER_EDITION):
                offer_spare(normalized, source_index)
                return False
            collected.append(normalized)
            collected_indices.add(source_index)
            zone_source_counts[sid] = zone_source_counts.get(sid, 0) + 1
            zone_category_counts[category] = zone_category_counts.get(category, 0) + 1
            state["global_source_counts"][sid] = (
                state["global_source_counts"].get(sid, 0) + 1
            )
            state["global_category_counts"][category] = (
                state["global_category_counts"].get(category, 0) + 1
            )
            return True

        zone_source_counts: dict[str, int] = {}
        zone_category_counts: dict[str, int] = {}
        metadata: dict[str, Any] = {}
        last_detail = ""
        overload_retried: set[str] = set()
        # 無進展停止計數（規格 5.C・步驟 3）：本區連續「呼叫
        # 成功但新增 0 則」的 attempt 次數。
        zero_gain_streak = 0
        if slim.enabled:
            slim.no_progress[zone] = {
                "triggered": False, "finalStreak": 0,
                "stoppedAtAttempt": None,
            }

        if not zone_articles:
            print(f"WARN: {zone_label}沒有候選新聞，保留另一區成果並交由補位判斷", flush=True)
            return {"stories": [], "spares": [], "hook": "", "taiwanImpact": {}, "taiwanImpactEn": {}}

        for attempt in range(GEMINI_ATTEMPTS_PER_ZONE):
            if len(collected) >= ZONE_STORY_TARGET:
                break
            available = [
                name for name in candidates
                if name not in state["exhausted_models"]
                and name not in state["dead_models"]
            ]
            if not available:
                print(f"WARN: {zone_label}所有 Gemini 模型額度皆已耗盡或不存在，保留已累積 {len(collected)}/7", flush=True)
                break
            slim.zone_counts[zone] = len(collected)
            if slim.check(zone, "write"):
                # 精簡收斂（規格 5.A）：本區到點且未寫滿 → 壓掉
                # 這一次（含之後）呼叫，計一次被壓掉的呼叫。
                if len(collected) < ZONE_STORY_TARGET:
                    slim.note_suppressed_call()
                print(f"WARN: {zone_label} 寫稿預算到點，進入精簡收斂，保留已累積 {len(collected)}/7", flush=True)
                break
            if time.monotonic() > zone_deadline:
                print(f"WARN: {zone_label} Gemini 階段超過本區時間預算，保留已累積 {len(collected)}/7", flush=True)
                break

            current_model = available[state["model_pointer"] % len(available)]
            state["model_pointer"] += 1
            endpoint = f"{GEMINI_BASE_URL}/{api_version}/models/{current_model}:generateContent"
            request = urllib.request.Request(
                endpoint,
                # V12：黏住的事實錯誤候補一併列入「不可使用」，
                # 模型後續 attempts 不再重選同一候補同錯重犯。
                data=build_body(zone, zone_articles,
                                collected_indices | sticky_indices,
                                len(collected)),
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "x-goog-api-key": api_key,
                },
            )
            print(
                f"INFO: Gemini {zone_label}第 {attempt + 1}/{GEMINI_ATTEMPTS_PER_ZONE} 次，"
                f"嘗試模型 {current_model}，已累積 {len(collected)}/7",
                flush=True,
            )
            try:
                GEMINI_STATS["calls"] += 1
                with urllib.request.urlopen(request, timeout=45) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                response_text = payload["candidates"][0]["content"]["parts"][0]["text"]
                parsed = extract_json_object(response_text)
                returned_stories = parsed.get("stories")
                if not isinstance(returned_stories, list):
                    raise ValueError("stories 不是清單")
                if isinstance(parsed.get("hook"), str) and parsed["hook"].strip():
                    metadata["hook"] = parsed["hook"]
                for key in ("taiwanImpact", "taiwanImpactEn"):
                    if isinstance(parsed.get(key), dict) and parsed[key]:
                        metadata[key] = parsed[key]

                added_this_round = 0
                for item in returned_stories:
                    if not isinstance(item, dict):
                        continue
                    source_index = item.get("sourceIndex")
                    if isinstance(source_index, bool) or not isinstance(source_index, int):
                        continue
                    src = source_map.get(source_index)
                    if not src or source_index in collected_indices or source_index in spare_indices:
                        continue
                    _detail_mark = len(DRAFT_REJECTION_DETAILS)
                    normalized = _normalized_model_story(item, src, zone)
                    if normalized is None:
                        # 出生淘汰：認領屬於本稿的淘汰明細，登記
                        # 進修復鏈（第 5 步）；修復在 attempts 迴
                        # 圈用盡仍缺額時才啟動，這裡只登記不處理
                        # （重大事實錯誤的分流與黏住在登記當下就
                        # 生效，見 _register_rejection）。
                        if len(DRAFT_REJECTION_DETAILS) > _detail_mark:
                            _register_rejection(
                                item, src, current_model,
                                DRAFT_REJECTION_DETAILS[-1])
                        continue
                    _mark_source_accepted(source_index)
                    if accept_story(normalized, source_index):
                        added_this_round += 1

                last_detail = (
                    f"本次新增 {added_this_round} 則，{zone_label}累積 "
                    f"{len(collected)}/{ZONE_STORY_TARGET}"
                )
                print(f"INFO: 模型 {current_model} {last_detail}", flush=True)
                # 無進展停止（規格 5.C・步驟 3）：走到這裡代表
                # 本次呼叫成功（回應可解析且結構符合預期）——
                # 去重後新增合格稿（收進 collected）0 則才累
                # 加，連續 2 次停本區寫稿迴圈；有新增即歸零。
                # 呼叫失敗（429／逾時／解析／格式失敗）走各
                # except 路徑、不經此處：不累加、也不歸零。
                # 修復呼叫不計（不在本迴圈）；重新選稿不重置
                # （它不發新呼叫，已停的區不復活）。開關關閉
                # 時不計數、行為與現行一致。
                if slim.enabled:
                    if added_this_round > 0:
                        zero_gain_streak = 0
                    else:
                        zero_gain_streak += 1
                    slim.no_progress[zone] = {
                        "triggered": zero_gain_streak >= 2,
                        "finalStreak": zero_gain_streak,
                        "stoppedAtAttempt": (
                            attempt + 1 if zero_gain_streak >= 2
                            else None),
                    }
                    if zero_gain_streak >= 2:
                        print(
                            f"WARN: {zone_label}連續 2 次呼叫成功但"
                            "新增 0 則，無進展停止本區寫稿迴圈"
                            "（既有候選、修復與組版照常）",
                            flush=True)
                        break
                continue
            except urllib.error.HTTPError as exc:
                try:
                    detail = _read_http_error_detail(exc)
                except Exception:
                    detail = repr(exc)
                last_detail = detail
                kind = classify_http_error(exc.code)
                if exc.code in (429, 503):
                    GEMINI_STATS[str(exc.code)] += 1
                state["attempt_log"].append(f"{zone}:{current_model}:HTTP{exc.code}/{kind}")
                if exc.code == 400 and state["schema_enabled"]:
                    state["schema_enabled"] = False
                    state["model_pointer"] -= 1
                    print(
                        f"WARN: 模型 {current_model} 不支援結構化輸出（HTTP 400），"
                        f"關閉 responseSchema 後只重試{zone_label}",
                        flush=True,
                    )
                    continue
                if kind == "quota":
                    state["exhausted_models"].add(current_model)
                    print(
                        f"WARN: 模型 {current_model} 額度耗盡（HTTP 429），"
                        f"換模型繼續{zone_label}；已耗盡 {sorted(state['exhausted_models'])}",
                        flush=True,
                    )
                    continue
                if kind == "dead":
                    state["dead_models"].add(current_model)
                    print(f"WARN: 模型 {current_model} 不存在（HTTP 404），本時段永久排除", flush=True)
                    continue
                if kind == "overload":
                    wait = backoff_seconds(state["backoff_step"], parse_retry_after(detail))
                    state["backoff_step"] += 1
                    retry_same = current_model not in overload_retried
                    if retry_same:
                        overload_retried.add(current_model)
                        state["model_pointer"] -= 1
                    print(
                        f"WARN: 模型 {current_model} 塞車（HTTP {exc.code}），退避 {wait:.0f} 秒後"
                        f"{'重試同模型' if retry_same else '換模型'}，只重試{zone_label}",
                        flush=True,
                    )
                    time.sleep(min(wait, max(0.0, zone_deadline - time.monotonic())))
                    continue
                print(
                    f"WARN: 模型 {current_model} {zone_label}失敗"
                    f"（第 {attempt + 1}/{GEMINI_ATTEMPTS_PER_ZONE} 次）：HTTP {exc.code}，換下一個模型",
                    flush=True,
                )
                continue
            except (urllib.error.URLError, TimeoutError) as exc:
                last_detail = str(exc)
                state["attempt_log"].append(f"{zone}:{current_model}:network")
                print(
                    f"WARN: 模型 {current_model} {zone_label}網路錯誤"
                    f"（第 {attempt + 1}/{GEMINI_ATTEMPTS_PER_ZONE} 次），退避後換模型：{exc}",
                    flush=True,
                )
                time.sleep(
                    min(
                        backoff_seconds(state["backoff_step"]),
                        max(0.0, zone_deadline - time.monotonic()),
                    )
                )
                state["backoff_step"] += 1
                continue
            except fact_gate.FactGateError:
                # 事實關機制失效（W9）：不是模型回應失敗，換模型
                # 重試也修不好——直接往上拋中止本版。
                raise
            except Exception as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                last_detail = repr(exc)
                state["attempt_log"].append(f"{zone}:{current_model}:unusable")
                print(
                    f"WARN: 模型 {current_model} {zone_label}回應無法使用"
                    f"（第 {attempt + 1}/{GEMINI_ATTEMPTS_PER_ZONE} 次）：{exc}，"
                    "保留本區已累積與另一區成果，換模型重試本區",
                    flush=True,
                )
                continue

        # ── 第 5 步修復階段（定案版設計三）：attempts 迴圈用盡仍
        # 缺額時才啟動。固定順序：程式直修 → impact 程式判定 →
        # 合批帶錯重寫 → 淘汰分流。零呼叫的步驟先行，花錢的重寫
        # 是最後手段；全程受每版呼叫上限（ledger）與本區截止時
        # 間約束，到點未修完的稿直接淘汰、不拖出刊。
        def _repair_event(kind: str, entry: dict[str, Any],
                          **extra: Any) -> None:
            detail = entry["detail"]
            event = {
                "kind": kind,
                "zone": zone,
                "cluster": entry.get("cluster", ""),
                "storyId": entry.get("story_id", ""),
                "sourceId": detail.get("sourceId", ""),
                "code": detail.get("code", ""),
                "field": detail.get("field", ""),
                "signature": draft_repair.error_signature(detail),
            }
            event.update(extra)
            DRAFT_REPAIR_EVENTS.append(event)

        def _repair_revalidate(entry: dict[str, Any],
                               candidate_item: dict[str, Any]
                               ) -> dict[str, Any] | None:
            """以原出生閘門重驗一份修過的稿（含事實關）：過了回
            normalized；沒過回 None 並把新淘汰明細併入登記
            （V1：全部代碼保留、主明細取最嚴重者）；重驗冒出新
            的 blocking 事實錯誤 → cluster 立即黏住（V7：視同重
            大錯誤，不進下一輪重寫），分流由淘汰步寫稽核區。"""
            mark = len(DRAFT_REJECTION_DETAILS)
            normalized = _normalized_model_story(
                candidate_item, entry["src"], zone)
            if normalized is None:
                if len(DRAFT_REJECTION_DETAILS) > mark:
                    new_detail = DRAFT_REJECTION_DETAILS[-1]
                    entry["item"] = candidate_item
                    entry.setdefault("details", []).append(new_detail)
                    entry["detail"] = draft_repair.primary_detail(
                        entry["details"])
                    entry["codes"] = [str(d.get("code") or "")
                                      for d in entry["details"]]
                    if draft_repair.is_major_fact_error(new_detail):
                        entry["sticky_major"] = True
                        state["rewrite_ledger"].mark_sticky(
                            entry.get("cluster", ""))
                return None
            return normalized

        def _apply_rewrite_fields(item: dict[str, Any],
                                  detail: dict[str, Any],
                                  fields: dict[str, Any]
                                  ) -> dict[str, Any] | None:
            """把重寫回傳值併入稿件：只准動 allowedFields 內的欄
            位，型別不符或空白的值丟棄；一個可用值都沒有 → None。
            其他欄位（含 impact）一律原樣——欄位鎖定在此落實。"""
            allowed = draft_repair.allowed_rewrite_fields(detail)
            merged = dict(item)
            applied = False
            for field in allowed:
                if field not in fields:
                    continue
                value = fields[field]
                if field in ("taiwanScore", "importance"):
                    if isinstance(value, bool) or not isinstance(value, int):
                        continue
                elif not isinstance(value, str) or not value.strip():
                    continue
                merged[field] = value
                applied = True
            return merged if applied else None

        def _rewrite_rounds(pending: list[dict[str, Any]],
                            ledger: draft_repair.RewriteLedger,
                            phase_started: float
                            ) -> list[dict[str, Any]]:
            """合批帶錯重寫：同區同輪一次呼叫；每故事 ≤2 輪
            （ledger 以 cluster 計次，換來源不重置）；同（日期,
            cluster, 錯誤簽名, 來源內容 hash, 規則版本）先查快取，
            命中不重複付費、命中後仍走完整出生閘門重驗（V5）。
            cluster 黏住（曾出現 blocking 事實錯誤）者整批排除
            重寫（V1）。呼叫失敗不消耗輪次、不寫快取（V5）。
            回傳仍未修成的稿（交淘汰分流）。"""
            pool: list[dict[str, Any]] = []
            passthrough: list[dict[str, Any]] = []
            for entry in pending:
                if (draft_repair.allowed_rewrite_fields(entry["detail"])
                        and not ledger.is_sticky(entry["cluster"])):
                    pool.append(entry)
                else:
                    passthrough.append(entry)
            # 迴圈離開原因（步驟 2 消費）：deadline＝時間到點
            # （含精簡收斂鎖定）；phase_cap／budget＝既有上限，
            # 語意與現行相同、不記 skipped_slim。
            rounds_exit = ""
            round_no = 0
            for round_no in range(
                    1, draft_repair.REWRITE_MAX_ROUNDS_PER_STORY + 1):
                # 觀測新鮮度（F12・ChatGPT 建議）：每輪開頭同步
                # 本區已收稿數，收斂觸發時的 zoneCounts 快照才
                # 反映修復期間的進度（repair_phase 開頭只同步
                # 過一次）。
                slim.zone_counts[zone] = len(collected)
                if not pool or len(collected) >= ZONE_STORY_TARGET:
                    break
                if slim.check(zone, "repair") or (
                        time.monotonic() > zone_deadline):
                    rounds_exit = "deadline"
                    print(
                        f"INFO: 帶錯重寫：{zone_label}修復階段到達時間上限，"
                        "未修完的稿直接淘汰",
                        flush=True)
                    break
                if (time.monotonic() - phase_started
                        > draft_repair.REWRITE_PHASE_MAX_SECONDS):
                    rounds_exit = "phase_cap"
                    print(
                        f"INFO: 帶錯重寫：{zone_label}修復階段到達時間上限，"
                        "未修完的稿直接淘汰",
                        flush=True)
                    break
                if ledger.budget_left() <= 0:
                    print(
                        "INFO: 帶錯重寫：本版合批呼叫已達硬上限"
                        f"（{draft_repair.REWRITE_MAX_BATCH_CALLS_PER_EDITION} 次），"
                        "未修完的稿直接淘汰",
                        flush=True)
                    break
                jobs: list[dict[str, Any]] = []
                job_entries: dict[str, dict[str, Any]] = {}
                for entry in list(pool):
                    cluster = entry["cluster"]
                    if (ledger.rounds_used(cluster)
                            >= draft_repair.REWRITE_MAX_ROUNDS_PER_STORY):
                        # 輪次用盡的明確記帳（四態之一）：先前
                        # 輪次可能來自同版重跑沿用的 ledger，
                        # 本輪沒有事件可稽——在此補一筆 exhausted
                        # 終態。獨立 kind（F6・Claude 必修 5）：
                        # 不再寄生 rewrite_outcome＋cached=True
                        # （那會在開關關閉時也寫入、且進
                        # summarize 的 rewrite_outcome 母體污染
                        # rewriteStories 等指標）；round 以
                        # ledger 實際輪次標記（跨 run 正確）。
                        _repair_event(
                            "rewrite_exhausted", entry,
                            outcome="exhausted",
                            round=ledger.rounds_used(cluster),
                            signatureBefore=draft_repair.error_signature(
                                entry["detail"]),
                            signatureAfter=None)
                        pool.remove(entry)
                        passthrough.append(entry)
                        continue
                    detail = entry["detail"]
                    signature = draft_repair.error_signature(detail)
                    source_hash = draft_repair.source_content_hash(
                        entry["src"])
                    cached = ledger.cache_get(
                        cluster, signature, source_hash)
                    if cached is not None:
                        merged = _apply_rewrite_fields(
                            entry["item"], detail, cached)
                        normalized = (
                            _repair_revalidate(entry, merged)
                            if merged is not None else None)
                        if normalized is not None:
                            entry["accepted"] = True
                            accept_story(
                                normalized,
                                int(entry["src"]["sourceIndex"]))
                            _repair_event(
                                "rewrite_outcome", entry,
                                outcome="accepted", cached=True,
                                cacheHit=True,
                                round=ledger.rounds_used(cluster),
                                signatureBefore=signature,
                                signatureAfter="accepted")
                            pool.remove(entry)
                            continue
                        _repair_event(
                            "rewrite_outcome", entry,
                            outcome="cache_stale", cached=True,
                            round=ledger.rounds_used(cluster),
                            signatureBefore=signature,
                            signatureAfter=draft_repair.error_signature(
                                entry["detail"]))
                        detail = entry["detail"]
                        if not draft_repair.allowed_rewrite_fields(detail):
                            # 快取重驗冒出不可重寫的新錯誤（例如
                            # blocking 事實錯誤，V7）：不建 job、
                            # 直接交淘汰分流。
                            pool.remove(entry)
                            passthrough.append(entry)
                            continue
                    feedback = draft_repair.build_error_feedback(
                        detail, entry["item"], entry["src"])
                    allowed = draft_repair.allowed_rewrite_fields(detail)
                    key = (f"{cluster}#"
                           f"{entry['src'].get('sourceIndex')}")
                    jobs.append({
                        "key": key,
                        "error": {
                            name: feedback[name]
                            for name in ("type", "position",
                                         "sourceEvidence", "allowedScope")
                        },
                        "sourceTitle": str(entry["src"].get("title") or ""),
                        "sourceDescription": str(
                            entry["src"].get("description") or ""),
                        "allowedFields": allowed,
                        "current": {
                            name: entry["item"].get(name) for name in allowed
                        },
                    })
                    job_entries[key] = entry
                if not jobs:
                    break
                stats_before = GEMINI_STATS["calls"]
                suppressed_before = (
                    slim.suppressed_calls if slim.enabled else 0)
                results, _attempts, call_ok = _call_draft_rewrite(
                    zone, jobs, today,
                    deadline_obj=slim if slim.enabled else None,
                    slim_zone=zone)
                actual_model_calls = GEMINI_STATS["calls"] - stats_before
                if (slim.enabled and _attempts == 0
                        and slim.suppressed_calls > suppressed_before):
                    # 精簡收斂把呼叫整個壓掉（F3／F5・三方審查
                    # 修正）：_call_draft_rewrite 入口檢查到本區
                    # 已收斂、一次 HTTP 都沒發。舊行為有兩漏：
                    # (1) rounds_exit 仍為空——尤其發生在最後
                    # 一輪時，迴圈後 skipped_slim 記帳整段不觸
                    # 發、被跳過的稿漏記終態；(2) 呼叫端仍無條
                    # 件扣合批預算並寫 rewrite_call 事件，把
                    # 「沒發生的呼叫」記成成本。修正：視同
                    # deadline 到點離開迴圈（未處理稿仍留在
                    # pool，迴圈後由 skipped_slim 記帳），不扣
                    # 批次預算、不寫 rewrite_call 事件。
                    rounds_exit = "deadline"
                    print(
                        f"INFO: 帶錯重寫：{zone_label}已進入精簡"
                        "收斂，本輪合批呼叫被壓掉，未處理稿記"
                        "skipped_slim",
                        flush=True)
                    break
                ledger.note_batch_call()
                DRAFT_REPAIR_EVENTS.append({
                    "kind": "rewrite_call", "zone": zone,
                    "jobs": len(jobs), "round": round_no,
                    "actualModelCalls": actual_model_calls,
                    "callOk": call_ok,
                })
                if not call_ok:
                    # 呼叫層失敗（429/timeout/schema/全模型失敗）：
                    # 不消耗任何故事的重寫輪次、不寫快取（V5）；
                    # 本輪 job 全部視為「未判定」留待下一輪重試
                    # （outcome 的 signatureAfter=None 不進重犯率
                    # 分母）。合批呼叫次數照計（嘗試確實發生）。
                    next_pool = []
                    for entry in job_entries.values():
                        _repair_event(
                            "rewrite_outcome", entry,
                            outcome="call_failed", cached=False,
                            round=ledger.rounds_used(entry["cluster"]),
                            signatureBefore=draft_repair.error_signature(
                                entry["detail"]),
                            signatureAfter=None)
                        next_pool.append(entry)
                    pool = next_pool
                    continue
                # 計次以故事（cluster）為單位：同事件多稿同批
                # 只算一輪，換來源不重置、也不雙計（定案 3.4）。
                # 只有成功取得回應的呼叫才計輪次（V5）。
                for _cluster in {entry["cluster"]
                                 for entry in job_entries.values()}:
                    ledger.note_round(_cluster)
                next_pool: list[dict[str, Any]] = []
                for key, entry in job_entries.items():
                    cluster = entry["cluster"]
                    signature_before = draft_repair.error_signature(
                        entry["detail"])
                    normalized = None
                    fields = results.get(key)
                    if fields:
                        merged = _apply_rewrite_fields(
                            entry["item"], entry["detail"], fields)
                        if merged is not None:
                            normalized = _repair_revalidate(entry, merged)
                    if normalized is not None:
                        allowed = draft_repair.allowed_rewrite_fields(
                            entry["detail"])
                        ledger.cache_put(
                            cluster, signature_before,
                            {name: merged[name] for name in allowed
                             if name in merged},
                            draft_repair.source_content_hash(
                                entry["src"]))
                        entry["accepted"] = True
                        accept_story(
                            normalized, int(entry["src"]["sourceIndex"]))
                        _repair_event(
                            "rewrite_outcome", entry, outcome="accepted",
                            cached=False,
                            round=ledger.rounds_used(cluster),
                            signatureBefore=signature_before,
                            signatureAfter="accepted")
                    else:
                        # round 以 ledger 實際輪次標記（F6）：
                        # rewrite_outcome_states 的 failed→
                        # exhausted 判定看事件 round 欄位，本迴
                        # 圈的 round_no 不是跨 run 累計值（同版
                        # 重跑沿用 ledger 時會誤判），改記呼叫
                        # 後的累計輪次才正確。
                        _repair_event(
                            "rewrite_outcome", entry, outcome="failed",
                            cached=False,
                            round=ledger.rounds_used(cluster),
                            signatureBefore=signature_before,
                            signatureAfter=draft_repair.error_signature(
                                entry["detail"]))
                        if draft_repair.allowed_rewrite_fields(
                                entry["detail"]):
                            next_pool.append(entry)
                        else:
                            passthrough.append(entry)
                # 本輪 job 內的稿：修成者已收納、未修成者在
                # next_pool；job 外的稿在建 job 階段已全部分流
                # （快取收納或輪次用盡），pool 直接換成 next_pool。
                pool = next_pool
            if rounds_exit == "deadline" and slim.converged_for(zone):
                # skipped_slim 終態（規格 5.B・步驟 2）：因精簡
                # 收斂沒被嘗試重寫的故事——不耗輪次、不記失敗
                # ／用盡，獨立記帳（kind=rewrite_skipped，不污染
                # 既有 rewrite_outcome 指標）；稿件本身照常進
                # 階段 3 淘汰分流（重大錯誤隔離等原規則不變）。
                # 逐筆先查輪次（F4・Claude 必修 4 前半）：pool
                # 裡可能混著輪次早已用盡的稿（例如同版重跑沿
                # 用 ledger、或收斂發生在建 job 之前）——整批
                # 無差別記 skipped_slim 會蓋掉 exhausted 終態
                # （四態優先序 skipped_slim＞exhausted），且灌
                # 大 suppressed_rewrites 造成 slimMode 誤判。
                # 已用盡者改記 exhausted 終態（F6 獨立 kind）、
                # 不計 suppressed_rewrites；只有真的因收斂沒試
                # 過的才記 skipped_slim。
                for entry in pool:
                    # detail 型別防呆（F10・Gemini）：非 dict
                    # 視為 {}，不得讓記帳本身拋錯擋出刊。
                    detail = entry.get("detail")
                    if not isinstance(detail, dict):
                        detail = {}
                    cluster = entry.get("cluster", "")
                    if (ledger.rounds_used(cluster)
                            >= draft_repair.REWRITE_MAX_ROUNDS_PER_STORY):
                        DRAFT_REPAIR_EVENTS.append({
                            "kind": "rewrite_exhausted",
                            "zone": zone,
                            "cluster": cluster,
                            "storyId": entry.get("story_id", ""),
                            "sourceId": detail.get("sourceId", ""),
                            "code": detail.get("code", ""),
                            "field": detail.get("field", ""),
                            "signature": draft_repair.error_signature(
                                detail),
                            "outcome": "exhausted",
                            "round": ledger.rounds_used(cluster),
                            "signatureBefore": draft_repair.error_signature(
                                detail),
                            "signatureAfter": None,
                        })
                        continue
                    DRAFT_REPAIR_EVENTS.append({
                        "kind": "rewrite_skipped",
                        "zone": zone,
                        "cluster": cluster,
                        "storyId": entry.get("story_id", ""),
                        "sourceId": detail.get("sourceId", ""),
                        "code": detail.get("code", ""),
                        "field": detail.get("field", ""),
                        "signature": draft_repair.error_signature(
                            detail),
                        "outcome": "skipped_slim",
                        "round": round_no,
                    })
                    slim.note_suppressed_rewrite()
            return passthrough + pool

        def _route_eliminated(entry: dict[str, Any],
                              ledger: draft_repair.RewriteLedger) -> None:
            """淘汰分流（定案 3.7）：捏造/事實錯誤 → 隔離稽核區；
            證據不足非捏造 → 留底待延續區；其餘只留紀錄統計。
            寫入失敗只 WARN、不擋出刊。每筆登記只分流一次
            （routed 旗標把關，V2 計數口徑：不重複計）。"""
            if entry.get("routed"):
                return
            entry["routed"] = True
            detail = entry["detail"]
            route = draft_repair.elimination_route(detail)
            extra: dict[str, Any] = {}
            try:
                if route == "quarantine":
                    extra["storedAs"] = draft_repair.write_quarantine_snapshot(
                        draft_repair.audit_root(),
                        run_id=state["run_id"],
                        run_attempt=state["run_attempt"],
                        story_id=entry["story_id"],
                        cluster=entry["cluster"],
                        draft_id=(f"{detail.get('sourceId') or ''}:"
                                  f"{entry['src'].get('sourceIndex')}"),
                        attempt=ledger.rounds_used(entry["cluster"]) + 1,
                        model=str(entry.get("model") or ""),
                        detail=detail, item=entry["item"])
                elif route == "followup":
                    extra["storedAs"] = draft_repair.write_followup_entry(
                        draft_repair.audit_root(),
                        run_id=state["run_id"],
                        story_id=entry["story_id"],
                        cluster=entry["cluster"],
                        src=entry["src"], item=entry["item"],
                        detail=detail)
            except Exception as exc:
                print(f"WARN: 留底分流寫入失敗（不擋出刊）：{exc}",
                      flush=True)
            _repair_event("eliminated", entry, route=route, **extra)
            print(
                f"INFO: 帶錯重寫淘汰：{zone_label}來源 "
                f"{detail.get('sourceId')} 代碼 {detail.get('code')} → {route}",
                flush=True)

        def repair_phase() -> None:
            if len(collected) >= ZONE_STORY_TARGET or not repair_registry:
                return
            slim.zone_counts[zone] = len(collected)
            ledger = state["rewrite_ledger"]
            phase_started = time.monotonic()
            # 登記表已在認領當下以 sourceIndex 合併（V1）、
            # cluster／story_id 也已在認領時算好，這裡只處理
            # 尚未被合格稿頂替（accepted）、尚未分流（routed）
            # 的登記稿。
            remaining: list[dict[str, Any]] = []
            # 階段 1：程式直修＋impact 程式判定（零呼叫）
            for entry in repair_registry.values():
                if entry["accepted"] or entry["routed"]:
                    continue
                detail = entry["detail"]
                handled = False
                if draft_repair.repair_route(detail) in (
                        "direct_fix", "rewrite"):
                    fixed, changed = draft_repair.apply_term_fixes(
                        entry["item"],
                        draft_repair.source_text_of(entry["src"]))
                    if changed:
                        normalized = _repair_revalidate(entry, fixed)
                        if normalized is not None:
                            entry["accepted"] = True
                            accept_story(
                                normalized,
                                int(entry["src"]["sourceIndex"]))
                            _repair_event("direct_fix", entry,
                                          outcome="accepted")
                            handled = True
                        else:
                            _repair_event("direct_fix", entry,
                                          outcome="failed")
                if handled:
                    continue
                if draft_repair.repair_route(
                        entry["detail"]) == "impact_program":
                    if zone == "international":
                        if not fact_gate.source_anchor_sufficient(
                                draft_repair.source_text_of(
                                    entry["src"])):
                            # 薄來源不准程式降級（2027-01-01 定案
                            # 版第 7 步・部分收緊，補修驗收落差
                            # #2）：來源錨點（標題＋摘要）薄到只有
                            # 登陸頁程度時，程式「沒料可判」、不得
                            # 代替模型判定無影響——不降級，稿件照
                            # 原路徑進淘汰分流（EVIDENCE → 待延續
                            # 區，證據不足非捏造）。注意：本收緊
                            # 只擋「薄來源＋降級」組合；厚來源的
                            # 內文未錨定主張（落差 #3）不在本步
                            # 範圍、仍屬另案，不得解讀為已修復。
                            _repair_event(
                                "impact_downgrade", entry,
                                outcome="skipped_thin_anchor")
                            print(
                                f"INFO: impact 程式降級略過：來源 "
                                f"{detail.get('sourceId')} 錨點不足"
                                f"（<{fact_gate.MIN_DOWNGRADE_ANCHOR_CHARS}"
                                " 字），不降級、進待延續區分流",
                                flush=True)
                        else:
                            downgraded = (
                                draft_repair.downgrade_impact_to_none(
                                    entry["item"]))
                            normalized = _repair_revalidate(
                                entry, downgraded)
                            if normalized is not None:
                                entry["accepted"] = True
                                accept_story(
                                    normalized,
                                    int(entry["src"]["sourceIndex"]))
                                _repair_event(
                                    "impact_downgrade", entry,
                                    outcome="accepted")
                                continue
                            _repair_event(
                                "impact_downgrade", entry,
                                outcome="failed")
                    # 台灣區 impact 不合格沒有程式判定路徑（台灣區
                    # 必須 local）：直接進淘汰分流（待延續區）。
                remaining.append(entry)
            # 階段 2：合批帶錯重寫
            remaining = _rewrite_rounds(remaining, ledger, phase_started)
            # 階段 3：淘汰分流
            for entry in remaining:
                _route_eliminated(entry, ledger)

        def _sweep_unrouted() -> None:
            """區嘗試結束的留底收尾（第 5 步三方審查修正 V2）：
            修復階段沒跑（本區已補滿）或未及處理的登記稿，在此
            依最終主明細分流、各計一次 eliminated——quarantine
            快照在淘汰當下已寫（未寫成的在此補寫）、followup 在
            此寫入；已被合格稿頂替的來源（accepted）不計淘汰。
            eliminated 計數口徑（V2 定版）：登記表內最終未被收
            的稿，每筆恰計一次（修復鏈階段 3 或本收尾，routed
            旗標防重複）。"""
            ledger = state["rewrite_ledger"]
            for entry in repair_registry.values():
                if entry["accepted"] or entry["routed"]:
                    continue
                route = draft_repair.elimination_route(entry["detail"])
                if route == "quarantine":
                    if not entry["quarantine_written"]:
                        _write_quarantine_now(entry, entry["detail"])
                    _repair_event("eliminated", entry, route=route,
                                  storedAs=entry.get("quarantine_path"))
                elif route == "followup":
                    stored = None
                    try:
                        stored = draft_repair.write_followup_entry(
                            draft_repair.audit_root(),
                            run_id=state["run_id"],
                            story_id=entry["story_id"],
                            cluster=entry["cluster"],
                            src=entry["src"], item=entry["item"],
                            detail=entry["detail"])
                    except Exception as exc:
                        print(f"WARN: 留底分流寫入失敗（不擋出刊）"
                              f"：{exc}", flush=True)
                    _repair_event("eliminated", entry, route=route,
                                  storedAs=stored)
                else:
                    _repair_event("eliminated", entry, route=route)
                entry["routed"] = True

        repair_phase()
        _sweep_unrouted()

        if len(collected) < ZONE_STORY_TARGET:
            print(
                f"WARN: {zone_label} Gemini 只累積 {len(collected)}/{ZONE_STORY_TARGET} 則，"
                f"保留 partial 供補位判斷。最後狀態：{last_detail}",
                flush=True,
            )
        return {
            "stories": collected,
            "spares": spares,
            "hook": metadata.get("hook", ""),
            "taiwanImpact": metadata.get("taiwanImpact", {}),
            "taiwanImpactEn": metadata.get("taiwanImpactEn", {}),
        }

    taiwan_deadline = min(
        overall_deadline,
        started + budget_seconds / 2,
    )
    taiwan_result = collect_zone("taiwan", taiwan_deadline)
    slim.zone_counts["taiwan"] = len(taiwan_result["stories"])
    international_result = collect_zone("international", overall_deadline)
    slim.zone_counts["international"] = len(
        international_result["stories"])

    stories = taiwan_result["stories"] + international_result["stories"]
    spares = taiwan_result.get("spares", []) + international_result.get("spares", [])
    print(
        "INFO: Gemini 分區累積完成："
        f"台灣 {len(taiwan_result['stories'])}/7、"
        f"國際 {len(international_result['stories'])}/7；"
        f"已寫好未選入備選 {len(spares)} 則（換選修法用）；"
        f"嘗試摘要 {' '.join(state['attempt_log']) or '無失敗紀錄'}；"
        f"耗盡={sorted(state['exhausted_models'])} "
        f"不存在={sorted(state['dead_models'])}",
        flush=True,
    )
    rewrite_ledger.save()
    _slim_summary = slim.summary()
    # 重寫四態記帳（規格 5.B／5.G・步驟 2）：只計本 run 的事件
    # 切片，與 draftRepairSummary 內的 rewriteOutcomeStates 同值。
    _slim_summary["rewriteOutcomeStates"] = (
        draft_repair.rewrite_outcome_states(
            DRAFT_REPAIR_EVENTS[_repair_events_mark:]))
    return {
        "stories": stories,
        "spares": spares,
        # 精簡收斂觀測彙總（規格 5.G）：步驟 4 接進出刊紀錄與
        # news.json 頂層旗標；此處先隨結果回傳。
        "slim": _slim_summary,
        "hook": taiwan_result.get("hook") or international_result.get("hook") or "",
        "taiwanImpact": {
            **(taiwan_result.get("taiwanImpact") or {}),
            **(international_result.get("taiwanImpact") or {}),
        },
        "taiwanImpactEn": {
            **(taiwan_result.get("taiwanImpactEn") or {}),
            **(international_result.get("taiwanImpactEn") or {}),
        },
    }


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise



_VALID_CONTINENTS = {"Asia", "Europe", "Africa", "North America", "South America", "Oceania"}


def _resolve_continent(src: dict[str, str], item: dict[str, Any], zh_title: str, zh_summary: str) -> str:
    """Pick the story continent from content evidence, not only the source home.

    A U.S. State Department release about Iran is an Asia story; labelling it
    North America used to make the whole edition fail geographic validation.
    """
    text = f"{zh_title} {zh_summary} {item.get('country', '')}".lower()
    if re.search(r"伊朗|iran", text):
        return "Asia"
    if re.search(r"古巴|cuba", text):
        return "North America"
    if str(src.get("sourceId")) in {"tw_ey", "moea", "nstc", "moa"}:
        return "Asia"
    ai_continent = str(item.get("continent") or "").strip()
    if ai_continent in _VALID_CONTINENTS:
        return ai_continent
    source_continent = str(src.get("continentHint") or src.get("continent") or "").strip()
    return source_continent if source_continent in _VALID_CONTINENTS else "Asia"


def _fill_impact(value: object, fallback_text: str) -> dict[str, str]:
    """Ensure the five taiwanImpact fields exist so validation cannot fail
    only because the model omitted one field."""
    impact = value if isinstance(value, dict) else {}
    return {
        key: str(impact.get(key) or "").strip() or fallback_text
        for key in ("security", "energy", "finance", "tech", "conclusion")
    }


def validate_editorial_set(stories: list[dict[str, Any]], allow_degraded: bool = False) -> None:
    """Topic-based edition checks.

    Regions are only where stories are fetched from, so there is no
    continent/Taiwan/China/Oceania quota any more. What must hold:
    each zone between ZONE_STORY_MIN and ZONE_STORY_TARGET stories
    (flexible gate: full 7+7 when supply allows, focused edition down
    to 4 per zone, never padded with old stories), at least five
    distinct topics, no topic or source dominating, and stories from
    at least three continents so the edition stays global. Geography
    labels must still be truthful.
    """
    tw_n = sum(1 for s in stories if zone_of_story(s) == "taiwan")
    intl_n = sum(1 for s in stories if zone_of_story(s) == "international")
    if not (ZONE_STORY_MIN <= tw_n <= ZONE_STORY_TARGET
            and ZONE_STORY_MIN <= intl_n <= ZONE_STORY_TARGET):
        raise RuntimeError(
            f"分區必須每區 {ZONE_STORY_MIN}–{ZONE_STORY_TARGET} 則"
            f"（目標 {ZONE_STORY_TARGET} 則），目前台灣 {tw_n} 則、國際 {intl_n} 則")
    for index, story in enumerate(stories, 1):
        zone = zone_of_story(story)
        if story.get("zone") in ("taiwan", "international") and story["zone"] != zone:
            raise RuntimeError(
                f"第{index}則 zone 與來源推導不一致：{story['zone']} != {zone}"
            )
        if not _impact_is_valid(story.get("impact"), zone):
            raise RuntimeError(f"第{index}則 impact 缺失或與{zone}區不一致")
        if zone == "international" and taiwan_relation_score(story) == -1:
            raise RuntimeError(f"第{index}則與台灣關係分數不合法（須為 0–3 整數）")
    for item in stories:
        sid0 = str(item.get("sourceId", "")).strip()
        host0 = (urllib.parse.urlparse(str(item.get("url") or "")).hostname or "").lower()
        if not _normalize_article_url(str(item.get("url") or "")) or not source_host_matches(sid0, str(item.get("url") or "")):
            raise RuntimeError(f"原文連結門檻：假編號或機關不一致不得發布（{sid0} {item.get('url')}）")
        if sid0 in RED_LICENSE_SOURCE_IDS or any(
            host0 == h or host0.endswith("." + h) for h in RED_LICENSE_HOSTS
        ):
            raise RuntimeError(f"授權門檻：紅燈來源不得發布（{sid0 or host0}）")
    source_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    continents: set[str] = set()
    for item in stories:
        sid = str(item.get("sourceId", "")).strip()
        cat = str(item.get("category", {}).get("zh", item.get("category", ""))).strip()
        source_counts[sid] = source_counts.get(sid, 0) + 1
        category_counts[cat] = category_counts.get(cat, 0) + 1
        continent = str(item.get("continent", "")).strip()
        if continent:
            continents.add(continent)
        text = " ".join([
            str(item.get("country", "")),
            str(item.get("title", {}).get("zh", "")),
            str(item.get("title", {}).get("en", "")),
            str(item.get("summary", {}).get("zh", "")),
            str(item.get("content", {}).get("zh", "")),
        ]).lower()
        if re.search(r"伊朗|iran", text) and continent != "Asia":
            raise RuntimeError("地理驗證失敗：伊朗新聞必須歸入 Asia，不可標成 Europe")
        if re.search(r"古巴|cuba", text) and continent != "North America":
            raise RuntimeError("地理驗證失敗：古巴新聞必須歸入 North America")
    # 「未證明與台灣有關」則數走單一計數函式（2027-01-01 地基步
    # 收斂，定案版設計一・4）：count_unproven_international 計
    # impact_state 的 none＋insufficient 兩態，上限讀
    # PUBLICATION_RULES["max_no_relation"]（=MAX_NO_TAIWAN_RELATION），
    # 與 publish_gate 同一把尺，禁止再自寫第二套計數。
    zero_n = count_unproven_international(stories)
    if zero_n > MAX_NO_TAIWAN_RELATION and not allow_degraded:
        raise ImpactCountError(f"國際區未證明與台灣有關 {zero_n} 則過多（上限{MAX_NO_TAIWAN_RELATION}），換選有傳導路徑的新聞，不硬湊模板")
    if len(category_counts) < PUBLICATION_RULES["min_categories"]:
        raise RuntimeError(f"主題太集中：14 則至少要涵蓋 5 個主題（{category_counts}）")
    # 單一來源／單一分類不得占滿一區（2026-12-26 站主規則）：每區每來源
    # 最多 2 則、每區每分類最多 2 則，與 publish_gate／check_build 共用
    # redesign_rules.zone_concentration_errors 同一套邏輯（取代舊版整版
    # 來源 ≤3／主題 ≤4 的寬鬆檢查；主題 ≥5 下限保留不動）。
    concentration_errors = zone_concentration_errors(stories)
    if concentration_errors:
        raise RuntimeError("；".join(concentration_errors))
    if len(continents) < PUBLICATION_RULES["min_continents"]:
        raise RuntimeError(f"來源地太集中：至少要來自 3 個洲（{sorted(continents)}）")

def _category_zh(item: dict[str, Any]) -> str:
    category = item.get("category", {})
    return str(category.get("zh", category) if isinstance(category, dict) else category).strip()


def select_fallback_candidates(
    existing_stories: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    needed: int,
) -> list[dict[str, Any]]:
    """Greedy topic-first fallback selection with validation pre-check.

    Candidates are pre-filtered dicts carrying ``_filler`` (the story to
    publish), ``_date_rank`` (0 = newest) and ``_order``.  Missing topics
    outrank missing continents, which outrank recency.  Several greedy
    orderings are simulated; the first whose completed set passes
    ``validate_editorial_set`` wins.  If none can pass, return [] so the
    caller keeps the previous edition instead of publishing a set that
    validation would reject anyway.
    """
    if needed <= 0 or needed > MAX_FALLBACK_STORIES:
        return []
    # Zone quotas: fillers may only fill their own zone's shortfall
    # (台灣缺補台灣、國際缺補國際). An imbalanced full set cannot be fixed.
    zone_needed = {
        zone: max(0, 7 - sum(1 for s in existing_stories if zone_of_story(s) == zone))
        for zone in ("taiwan", "international")
    }
    if sum(zone_needed.values()) != needed:
        return []
    all_topics = {label[0] for label in TOPIC_LABELS.values()}

    def greedy(topic_weight: int, continent_weight: int) -> list[dict[str, Any]]:
        picked: list[dict[str, Any]] = []
        used_keys = {
            (str(i.get("sourceId", "")), str(i.get("url", "")))
            for i in existing_stories
        }
        pool = list(candidates)
        while len(picked) < needed and pool:
            current = existing_stories + [c["_filler"] for c in picked]
            topics = {_category_zh(i) for i in current}
            continents = {str(i.get("continent", "")).strip() for i in current}
            source_counts: dict[str, int] = {}
            category_counts: dict[str, int] = {}
            for i in current:
                source_counts[str(i.get("sourceId", ""))] = source_counts.get(str(i.get("sourceId", "")), 0) + 1
                category_counts[_category_zh(i)] = category_counts.get(_category_zh(i), 0) + 1

            def score(c: dict[str, Any]) -> tuple:
                filler = c["_filler"]
                cat = _category_zh(filler)
                cont = str(filler.get("continent", "")).strip()
                return (
                    topic_weight if cat in (all_topics - topics) else 0,
                    continent_weight if cont and cont not in continents else 0,
                    -category_counts.get(cat, 0),
                    -int(c.get("_date_rank", 0)),
                    -int(c.get("_order", 0)),
                )

            picked_zone_counts = {
                zone: sum(1 for p in picked if zone_of_story(p["_filler"]) == zone)
                for zone in ("taiwan", "international")
            }
            best = None
            for c in pool:
                filler = c["_filler"]
                if picked_zone_counts[zone_of_story(filler)] >= zone_needed[zone_of_story(filler)]:
                    continue
                key = (str(filler.get("sourceId", "")), str(filler.get("url", "")))
                if key in used_keys:
                    continue
                if source_counts.get(key[0], 0) >= 3:
                    continue
                if category_counts.get(_category_zh(filler), 0) >= 4:
                    continue
                if best is None or score(c) > score(best):
                    best = c
            if best is None:
                break
            picked.append(best)
            pool.remove(best)
            used_keys.add((str(best["_filler"].get("sourceId", "")), str(best["_filler"].get("url", ""))))
        return [c["_filler"] for c in picked]

    for topic_weight, continent_weight in ((100, 10), (100, 0), (10, 100), (0, 0)):
        fillers = greedy(topic_weight, continent_weight)
        if len(fillers) < needed:
            continue
        try:
            validate_editorial_set(existing_stories + fillers)
        except RuntimeError:
            continue
        return fillers
    return []


def load_recent_fallback_stories(
    today: str,
    existing_stories: list[dict[str, Any]],
    needed: int,
    prioritize_missing_continents: bool = True,
) -> list[dict[str, Any]]:
    """Use recent verified archive stories only as transparent last-resort fillers.

    Topic-first: fillers first cover topics missing from the new stories,
    then missing continents, then recency (48 hours, newest first).  At
    most MAX_FALLBACK_STORIES fillers; more than that keeps the previous
    edition.  A pre-check simulates the completed set against
    ``validate_editorial_set`` before anything is published.
    """
    if needed <= 0 or needed > MAX_FALLBACK_STORIES or not ARCHIVE_JSON_PATH.exists():
        if needed > MAX_FALLBACK_STORIES:
            print(f"WARN: 需要補位 {needed} 則，超過上限 {MAX_FALLBACK_STORIES} 則，保留上一版")
        return []
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(archive, list):
        return []
    fallback_hosts = {
        "nstc.gov.tw",
        "ey.gov.tw", "moea.gov.tw", "moa.gov.tw", "mol.gov.tw",
        "mohw.gov.tw", "moe.gov.tw", "edu.tw", "nasa.gov", "noaa.gov",
        "state.gov", "dol.gov", "beehive.govt.nz", "gov.uk",
        "globalvoices.org",
    }
    used_keys = {
        (str(item.get("sourceId", "")), str(item.get("url", "")))
        for item in existing_stories
    }
    fallback_use_counts: dict[tuple[str, str], int] = {}
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        for archived in (edition.get("newsList") or edition.get("stories") or []):
            if not isinstance(archived, dict):
                continue
            archived_source = archived.get("source") if isinstance(archived.get("source"), dict) else {}
            archived_key = (
                str(archived.get("sourceId") or archived_source.get("id") or "").strip(),
                str(archived.get("url") or archived_source.get("url") or "").strip(),
            )
            if archived_key[0] and archived_key[1] and archived.get("isFallback"):
                fallback_use_counts[archived_key] = fallback_use_counts.get(archived_key, 0) + 1
    try:
        current_date = dt.date.fromisoformat(today)
    except ValueError:
        return []
    archive_dates: set[str] = set()
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        edition_date = str(edition.get("editionDate", "")).strip()
        try:
            if current_date - dt.timedelta(days=2) <= dt.date.fromisoformat(edition_date) <= current_date:
                archive_dates.add(edition_date)
        except ValueError:
            continue
    ordered_dates = sorted(
        archive_dates,
        key=lambda value: current_date - dt.date.fromisoformat(value),
    )
    date_rank = {value: index for index, value in enumerate(ordered_dates)}

    candidates: list[dict[str, Any]] = []
    order = 0
    for edition in archive:
        if not isinstance(edition, dict):
            continue
        allowed_date = str(edition.get("editionDate", ""))
        if allowed_date not in date_rank:
            continue
        archived_stories = edition.get("newsList") or edition.get("stories") or []
        if not isinstance(archived_stories, list):
            continue
        for archived in archived_stories:
            order += 1
            if not isinstance(archived, dict):
                continue
            source = archived.get("source") if isinstance(archived.get("source"), dict) else {}
            source_url = _normalize_article_url(str(archived.get("url") or source.get("url") or "").strip())
            if not source_url:
                continue
            parsed_host = (urllib.parse.urlparse(source_url).hostname or "").lower()
            if not any(parsed_host == host or parsed_host.endswith("." + host) for host in fallback_hosts):
                continue
            source_id = str(archived.get("sourceId") or source.get("id") or "").strip()
            key = (source_id, source_url)
            if not source_id or key in used_keys:
                continue
            if fallback_use_counts.get(key, 0) >= 3:
                continue
            if not source_host_matches(source_id, source_url):
                continue
            if not article_url_is_live(source_url, expected_title=str(archived.get("originalTitle") or "")):
                continue
            filler = copy.deepcopy(archived)
            filler_text = json.dumps(filler, ensure_ascii=False).lower()
            if re.search(r"伊朗|iran", filler_text):
                filler["continent"] = "Asia"
            elif re.search(r"古巴|cuba", filler_text):
                filler["continent"] = "North America"
            elif str(filler.get("continent") or "") not in _VALID_CONTINENTS:
                continue
            # 48-hour rule on the story's own publish time, not just
            # the archive edition date.
            published_raw = str(archived.get("publishedAt") or source.get("publishedAt") or "").strip()
            try:
                published_at = dt.datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=TZ_TPE)
                if (dt.datetime.now(TZ_TPE) - published_at).total_seconds() > 48 * 3600:
                    continue
            except ValueError:
                pass
            filler["zone"] = zone_of_story({**archived, "sourceId": source_id})
            filler.setdefault("importance", 3)
            if not _impact_is_valid(filler.get("impact"), filler["zone"]):
                continue
            filler["isFallback"] = True
            filler["fallbackFromEditionDate"] = allowed_date
            filler["fallbackReason"] = "本時段新來源不足，依缺主題優先、日期由近到遠使用歷史新聞補位"
            filler["sourceId"] = source_id
            filler["url"] = source_url
            filler_source = filler.get("source") if isinstance(filler.get("source"), dict) else {}
            filler_source["url"] = source_url
            filler_source["status"] = "verified"
            filler["source"] = filler_source
            editorial = filler.get("editorial") if isinstance(filler.get("editorial"), dict) else {}
            editorial["verified"] = True
            editorial["note"] = "編輯備註：本則為歷史新聞補位，依缺主題優先選取，非本時段新抓取新聞。"
            filler["editorial"] = editorial
            candidates.append({"_filler": filler, "_date_rank": date_rank[allowed_date], "_order": order})

    fillers = select_fallback_candidates(existing_stories, candidates, needed)
    if not fillers:
        print("WARN: 補位預檢無法通過編輯驗證（主題/來源/洲別），保留上一版")
        return []
    for index, filler in enumerate(fillers):
        filler["id"] = f"{today}-fallback-{len(existing_stories)+index+1}-{filler.get('sourceId','')}"
    topics = sorted({_category_zh(i) for i in existing_stories + fillers})
    print(f"INFO: 補位 {len(fillers)} 則（主題優先），補完主題 {topics}")
    return fillers

def load_latest_archive_context() -> dict[str, Any]:
    """Load the newest archive edition's generated context for fallback-only runs."""
    if not ARCHIVE_JSON_PATH.exists():
        return {}
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(archive, list):
        return {}
    for edition in archive:
        if isinstance(edition, dict) and isinstance(edition.get("taiwanImpact"), dict):
            return edition
    return {}



def _strip_latin(text: str) -> str:
    """中文欄位去英文混排（保留數字）：門檻禁中文標題混英文。"""
    text = re.sub(r"[A-Za-z][A-Za-z0-9&./-]*", "", str(text or ""))
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"（\s*）|\(\s*\)", "", text)
    return text.strip(" ，、；：·-")


def _strip_cjk(text: str) -> str:
    """英文欄位去中文混排：門檻禁英文混中文。"""
    text = re.sub(r"[\u4e00-\u9fff]+", "", str(text or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip(" ,;:·-")


# 降級版台灣影響傳導管道：依原文關鍵字優先，否則依主題。
# 措辭一律條件式＋註明原文未提台灣，不宣稱已發生影響。
_IMPACT_CHANNELS = [
    (r"tariff|trade|export|import|關稅|貿易|出口|進口", "貿易與關稅", "trade and tariffs"),
    (r"chip|semiconductor|supply chain|晶片|半導體|供應鏈", "供應鏈與訂單", "supply chains and orders"),
    (r"oil|energy|gas|electricity|油價|能源|天然氣|電價", "能源價格", "energy prices"),
    (r"food|grain|feed|agricultur|糧食|飼料|農業", "糧食進口與價格", "food imports and prices"),
    (r"flight|airline|travel|touris|航班|航線|旅客|旅遊", "航線與旅客往來", "flights and travel"),
    (r"virus|disease|vaccine|health|疫情|疫苗|防疫|疾病", "防疫與疫苗", "disease control and vaccines"),
    (r"market|stock|investment|price|市場|股市|投資|價格", "市場與投資", "markets and investment"),
    (r"military|security|war|diplomat|軍事|安全|外交", "區域安全與供應鏈", "regional security and supply chains"),
]
_TOPIC_CHANNELS = {
    "security": ("區域安全與供應鏈", "regional security and supply chains"),
    "energy": ("能源價格", "energy prices"),
    "finance": ("貿易與市場", "trade and markets"),
    "tech": ("供應鏈與訂單", "supply chains and orders"),
    "climate": ("糧食進口與價格", "food imports and prices"),
    "health": ("防疫與疫苗", "disease control and vaccines"),
    "culture": ("航線與旅客往來", "flights and travel"),
}


def _impact_channel(title: str, desc: str, topic: str) -> tuple[str, str]:
    text = f"{title} {desc}"
    for pattern, zh, en in _IMPACT_CHANNELS:
        if re.search(pattern, text, re.I):
            return zh, en
    return _TOPIC_CHANNELS.get(topic, ("貿易與市場", "trade and markets"))


def template_story_item(src: dict[str, Any]) -> dict[str, Any]:
    """標準格式降級模板：Gemini 未回應時，用來源資料填滿欄位。

    語言分離（2026-12-25 修混排）：中文欄位只放中文、英文欄位只放
    英文，來源名用中英對照表；英文原文標題不進中文欄位，改以主題
    ＋來源中文名組誠實的降級標題，原文標題保留在英文欄位。
    台灣影響補齊：國際則一律給條件式傳導路徑（原文提台灣才 direct，
    否則 indirect 並註明原文未提台灣），使無影響則數不超門檻上限，
    不宣稱已發生影響、不編造數字。
    """
    zone = _derived_zone(src)
    sid = str(src.get("sourceId") or "")
    title = str(src.get("title") or "").strip()
    desc = str(src.get("description") or "").strip()
    source_zh = SOURCE_ZH_NAMES.get(sid) or _strip_latin(src.get("sourceName") or "") or "來源機關"
    source_en = SOURCE_EN_NAMES.get(sid) or _strip_cjk(src.get("sourceName") or "") or "the source"
    topic = _story_slot(src, {})
    topic_zh, topic_en = TOPIC_LABELS.get(topic, ("文化與生活", "Culture & life"))
    date_part = str(src.get("publishedAt") or "")[:10]
    if _is_zh_text(title):
        zh_title = _strip_latin(clean_zh_text(title)) or f"{topic_zh}最新消息（{source_zh}）"
        en_title = edition_ops.en_title_from_zh(title, topic_en, source_en)
    else:
        en_title = _strip_cjk(title) or f"{topic_en} update from {source_en}"
        # 保留原文數字作區別，避免同來源同主題標題重複被去重擋下。
        zh_title = edition_ops.zh_title_from_en(title, topic_zh, source_zh)
        if date_part and not re.search(r"\d", zh_title):
            zh_title += f"（{date_part}）"
    if _is_zh_text(desc):
        # 抽取式摘要：整句挑選，不截斷句子/單字。
        zh_summary = _strip_latin(edition_ops.extractive_summary(clean_zh_text(desc), zh_title)) \
            or _strip_latin(_zh_summary_from(desc, zh_title))
        zh_body = _strip_latin(edition_ops.extractive_summary(
            clean_zh_text(desc), zh_title, max_chars=600, max_sentences=6))
        en_summary = en_title.rstrip(".") + "."
    elif zone == "taiwan":
        zh_summary = f"{source_zh}發布最新消息，詳情請看原文。"
        zh_body = zh_summary
        en_summary = en_title.rstrip(".") + "."
    else:
        zh_summary = (f"本則為降級版：人工智慧服務未回應，依{source_zh}"
                      "原文標題與摘要整理，詳情請看原文。")
        zh_body = zh_summary
        en_summary = edition_ops.extractive_summary(_strip_cjk(desc), en_title, max_chars=400) or en_title.rstrip(".") + "."
    if not _is_zh_text(zh_summary):
        zh_summary = f"{source_zh}發布最新消息，詳情請看原文。"
    if not _is_zh_text(zh_body):
        zh_body = zh_summary
    en_summary = _strip_cjk(en_summary) or en_title.rstrip(".") + "."
    if zone == "taiwan":
        impact = {
            "kind": "local", "relevant": True,
            "zh": f"{source_zh}發布此消息，相關民眾與單位請留意原文說明與辦理時程。",
            "en": "Taiwan readers and relevant organisations should follow the original source for details and timing.",
        }
    else:
        channel_zh, channel_en = _impact_channel(title, desc, topic)
        mentions_taiwan = bool(re.search(r"台灣|taiwan", f"{title} {desc}", re.I))
        if mentions_taiwan:
            impact = {
                "kind": "direct", "relevant": True,
                "zh": f"原文提及台灣，後續可能透過{channel_zh}傳導到台灣，實際影響請以原文與後續發展為準。",
                "en": f"The original report mentions Taiwan; effects may reach Taiwan through {channel_en}. See the original source for details.",
            }
        else:
            impact = {
                "kind": "indirect", "relevant": True,
                "zh": (f"編輯分析（降級版）：原文未提台灣；若後續發展牽動{channel_zh}，"
                       f"可能透過{channel_zh}傳導到台灣，目前尚無已確認的台灣影響。"),
                "en": (f"Editorial note (degraded edition): the original report does not mention Taiwan; "
                       f"if later developments affect {channel_en}, effects could reach Taiwan through "
                       f"{channel_en}, but no confirmed Taiwan impact is claimed."),
            }
    # Claude P0：降級版翻譯/影響不套句硬填，影響空白隱藏。
    impact = {"kind": "none", "relevant": False, "zh": "", "en": ""}
    item_out = {
        "sourceIndex": src.get("sourceIndex"),
        "sourceId": sid,
        "zone": zone,
        "title": zh_title, "enTitle": en_title,
        "summary": zh_summary, "enSummary": en_summary,
        "zhContent": zh_body, "enContent": en_summary,
        "importance": 3, "impact": impact,
        "_degraded": True,
    }
    # 降級模板稿走同一套最小事實關（定案版設計五・3），但只記錄
    # 不擋：模板稿是程式抽取式組裝、不是模型捏造，擋它只會打斷
    # 降級梯次；發現收進紀錄供量測。
    try:
        _tpl_findings = fact_gate.check_draft(
            item_out, f"{title}\n{desc}")
    except fact_gate.FactGateError:
        raise
    except Exception as exc:
        # 同寫稿門檻（W9）：事實關機制失效要中止本版，不得
        # 因為模板稿只記錄不擋就把機制故障也吞掉。
        raise fact_gate.FactGateError(
            f"事實關執行失敗（模板稿，來源 {sid}）：{exc!r}"
        ) from exc
    if _tpl_findings:
        _note_fact_gate_findings(sid, zh_title, _tpl_findings,
                                 "template",
                                 story_key=shared_story_id(src))
    return item_out


def template_fill_items(articles: list[dict[str, Any]],
                        existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """降級模板補位（2027-01-01 定案版設計一・第 4 步）：只補缺稿的
    區、每區補到安全墊為止，廢止舊行為「未用候補全量轉模板」。

    舊行為在 2027-01-01 早版出事：只差 1 則，卻把剩餘 29 則候補全
    轉成模板稿，國際區未證明則數被衝爆上限、整版被自己的閘門殺掉。

    缺口在函式內計算（諮詢定案：計算與執行同處，避免呼叫點計數與
    函式實際資料不一致）：安全墊目標 = PUBLICATION_RULES 的
    zone_story_min + 1（現行 5 則；合格 AI 稿不受此限、照常可到
    zone_story_target）。existing 是已產出稿件（含先前補入的模板
    稿——重複呼叫時它們照樣計入則數，gap 歸零，冪等不重複補）；
    逐稿以 sourceIndex 對回候補、用 _derived_zone 判區（與
    template_story_item 同一推導；對不回候補才退回 zone_of_story）。

    國際區另受可行性公式限制（定案版設計一・2 寫死）：可出刊則數
    ≤ proven 稿數 + max_no_relation。模板稿一律未證明
    （impact_state = insufficient），故補位額度
    allowance = max(0, proven 數 + max_no_relation − 國際區目前
    總則數），實際補入 = min（缺口， allowance, 候補數）。公式以
    總則數與 proven 數推導，AI 稿裡的未證明稿同樣佔額，不只數
    模板稿。台灣區無此限制，allowance 即缺口本身。

    候補挑選維持既有來源/主題多樣性排序，不新增任何評分或呼叫。
    """
    from redesign_rules import impact_state

    target = PUBLICATION_RULES["zone_story_min"] + 1
    by_index = {a.get("sourceIndex"): a for a in articles
                if isinstance(a, dict)}
    used: set[Any] = set()
    zone_counts = {"taiwan": 0, "international": 0}
    proven_intl = 0
    for item in existing:
        if not isinstance(item, dict):
            continue
        used.add(item.get("sourceIndex"))
        src = by_index.get(item.get("sourceIndex"))
        zone = (_derived_zone(src) if src is not None
                else zone_of_story(item))
        zone_counts[zone] += 1
        if zone == "international" and impact_state(item) == "proven":
            proven_intl += 1
    gaps = {
        "taiwan": max(0, target - zone_counts["taiwan"]),
        "international": min(
            max(0, target - zone_counts["international"]),
            max(0, proven_intl + PUBLICATION_RULES["max_no_relation"]
                - zone_counts["international"])),
    }
    pool = [a for a in articles if a.get("sourceIndex") not in used]
    picked: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    remaining = list(pool)
    while remaining and (gaps["taiwan"] > 0 or gaps["international"] > 0):
        def score(a: dict[str, Any]) -> tuple:
            cat = _story_slot(a, {})
            return (source_counts.get(str(a.get("sourceId")), 0),
                    category_counts.get(cat, 0))
        remaining.sort(key=score)
        chosen = remaining.pop(0)
        zone = _derived_zone(chosen)
        if gaps[zone] <= 0:
            continue  # 該區已補到安全墊：跳過，不轉模板
        picked.append(template_story_item(chosen))
        gaps[zone] -= 1
        sid = str(chosen.get("sourceId"))
        source_counts[sid] = source_counts.get(sid, 0) + 1
        cat = _story_slot(chosen, {})
        category_counts[cat] = category_counts.get(cat, 0) + 1
    return picked


def _load_stockpile() -> list[dict[str, Any]]:
    # 壞檔不再靜默吞掉：改名備份 stockpile.corrupt-<時間戳>.json 留證
    # 後回空清單（2026-12-31 定案，stockpile.load_entries）；入庫端
    # （pool_fetch）讀到 corrupt 旗標會中止本輪，絕不寫空檔覆蓋。
    # 讀取失敗（壞檔／IO）時另設模組旗標 STOCKPILE_LOAD_FAILED，
    # 結算段據此跳過寫回，避免把 [] 蓋回原檔（審查 F4/F7）。
    global STOCKPILE_LOAD_FAILED
    now = dt.datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S") \
        + f"-{now.microsecond // 1000:03d}"
    entries, status = stockpile.load_entries(STOCKPILE_JSON_PATH, stamp=stamp)
    STOCKPILE_LOAD_FAILED = bool(
        status.get("corrupt") or status.get("io_error"))
    if status.get("corrupt"):
        print(f"ERROR: 常備庫存檔損壞，已備份為 {status.get('backup') or '（改名失敗）'}"
              "，本輪視為無庫存、結算不寫回", flush=True)
    elif status.get("io_error"):
        print("ERROR: 常備庫存檔讀取失敗（IO），本輪視為無庫存、"
              "結算不寫回", flush=True)
    return entries


def _settle_stockpile(stock_entries: list[dict[str, Any]],
                      used_ids: list[str], edition_id: str,
                      used_at: str, today_str: str) -> bool:
    """出刊後庫存結算：標記用過＋清過期＋寫回 stockpile.json。

    本輪讀取曾失敗（STOCKPILE_LOAD_FAILED，壞檔／IO）時跳過寫回
    並回 False——手上的清單是讀失敗後的 []，寫回去會把原檔蓋成
    空庫存（審查 F4）。寫檔本身失敗不擋出刊（穩定優先），回 False。
    """
    if STOCKPILE_LOAD_FAILED:
        print("ERROR: 本輪庫存讀取失敗（壞檔/IO），跳過庫存結算寫回，"
              "避免以空清單覆蓋原檔", flush=True)
        return False
    stock_entries = stockpile.mark_used(
        stock_entries, used_ids, edition_id, used_at)
    stock_entries = stockpile.purge_expired(stock_entries, today_str)
    try:
        atomic_write_json(STOCKPILE_JSON_PATH, stock_entries)
        print(f"INFO: 常備庫存結算：本版用 {len(used_ids)} 則、"
              f"庫存共 {len(stock_entries)} 則（入庫由池子層執行）")
        return True
    except Exception as exc:  # 庫存寫入失敗不擋出刊（穩定優先）
        print(f"WARN: 常備庫存存檔失敗（不影響出刊）：{exc}")
        return False


def _load_current_news_stories() -> list[dict[str, Any]]:
    """目前 news.json 的故事清單（取用端去重用）：人工上傳版次不會
    寫 news_archive.json，庫存取用時要把目前版的網址一併排除，
    否則可能與目前版重複出刊（2026-12-31 定案）。"""
    try:
        data = json.loads(NEWS_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    return [s for s in (data.get("newsList") or data.get("stories") or [])
            if isinstance(s, dict)]


def _load_history_stories(editions: int = 6) -> list[dict[str, Any]]:
    try:
        archive = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
        return edition_ops.history_stories(archive, editions=editions)
    except (OSError, json.JSONDecodeError):
        return []


def _stockpile_injection(entries: list[dict[str, Any]],
                         history: list[dict[str, Any]],
                         today_str: str,
                         next_index: int,
                         ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """連假/缺稿模式的候選注入：把合格庫存稿還原成候選＋模板稿，
    附加在本時段候選與稿件之後（新稿優先，庫存只補缺）。

    注入前再驗一次原文連結存活與來源網域（庫存放了幾天，連結可能
    已失效）；驗不過的條目本版不用。回傳 (額外候選, 額外稿件)。
    真正用不用、用幾則，由出刊前的 trim_stock_stories 決定：
    只補到每區最低則數，多注入的不出刊、也不標記用過。
    """
    extra_candidates: list[dict[str, Any]] = []
    extra_items: list[dict[str, Any]] = []
    for zone in ("taiwan", "international"):
        for entry in stockpile.eligible_entries(entries, zone, history, today_str):
            if not source_host_matches(str(entry.get("sourceId") or ""),
                                       str(entry.get("url") or "")):
                print(f"SKIP: 庫存稿來源網域不一致，不用：{entry.get('title')}", flush=True)
                continue
            if not article_url_is_live(str(entry.get("url") or ""),
                                        expected_title=str(entry.get("title") or "")):
                print(f"SKIP: 庫存稿原文連結已失效，不用：{entry.get('title')}", flush=True)
                continue
            candidate = {
                "sourceIndex": next_index,
                "sourceId": entry.get("sourceId"),
                "sourceName": entry.get("sourceName"),
                "title": entry.get("title"),
                "description": entry.get("description"),
                "url": entry.get("url"),
                "publishedAt": entry.get("publishedAt"),
                "region": entry.get("region"),
                "continentHint": entry.get("continentHint"),
                "category": entry.get("category"),
                "author": entry.get("author"),
            }
            next_index += 1
            item = template_story_item(candidate)
            item["_stockpile"] = True
            item["stockId"] = entry.get("stockId")
            extra_candidates.append(candidate)
            extra_items.append(item)
    if extra_items:
        print(f"INFO: 常備庫存注入 {len(extra_items)} 則候選（僅在新稿不足每區"
              f" {ZONE_STORY_MIN} 則時補到最低則數）", flush=True)
    return extra_candidates, extra_items



def enrich_stories(
    stories: list[dict[str, Any]],
    enrich_articles: list[dict[str, Any]],
    today_str: str,
    now: dt.datetime,
) -> tuple[list[dict[str, Any]], set[int]]:
    """把候選稿件（Gemini 稿＋降級模板＋庫存稿）轉成發布格式。

    回傳 (enriched_stories, used_indices)。原為 main() 內嵌邏輯，
    2026-12-28 抽出供「換選修法」重跑同一套轉換（行為逐字不變：
    濃縮迴圈的三個 pass_mode 現行未實際分流，原樣保留）。
    """
    source_map = {a["sourceIndex"]: a for a in enrich_articles}
    enriched_stories: list[dict[str, Any]] = []
    used_indices: set[int] = set()
    used_sources: set[str] = set()
    used_categories: set[str] = set()
    used_titles: set[str] = set()
    source_use_counts: dict[str, int] = {}
    category_use_counts: dict[str, int] = {}
    zone_use_counts: dict[str, int] = {"taiwan": 0, "international": 0}

    for pass_mode in ("strict", "relax_category", "allow_same_source"):
        for item in stories:
            if not isinstance(item, dict):
                continue
            idx = item.get("sourceIndex")
            src = source_map.get(idx)
            if not src or not isinstance(idx, int) or idx in used_indices:
                continue
            # sourceId/zone/licence are derived from the trusted candidate;
            # a model-supplied mismatch rejects the story.
            sid = str(src.get("sourceId") or src.get("id") or "").strip()
            supplied_sid = str(item.get("sourceId") or "").strip()
            story_zone = _derived_zone(src)
            supplied_zone = str(item.get("zone") or "").strip()
            if not sid or (supplied_sid and supplied_sid != sid):
                continue
            if supplied_zone and supplied_zone != story_zone:
                continue
            if not _impact_is_valid(item.get("impact"), story_zone):
                continue
            # Category is derived from title/body keyword evidence, not
            # the model's label (FAO->文化, 緝毒->金融 errors came from
            # trusting the label over the story itself).
            cat = _story_slot(src, item)
            # 與分區累積一致：全版單一來源最多3則、單一類別最多4則。
            if source_use_counts.get(sid, 0) >= MAX_SOURCE_PER_EDITION:
                continue
            if sid == "nasa" and source_use_counts.get(sid, 0) >= 1:
                continue
            if category_use_counts.get(cat, 0) >= MAX_CATEGORY_PER_EDITION:
                continue
            if zone_use_counts[story_zone] >= ZONE_STORY_TARGET:
                continue

            story_id = f"{today_str}-{len(enriched_stories) + 1}"
            zh_title = clean_zh_text(item.get("title") or src["title"])
            en_title = str(item.get("enTitle") or src["title"]).strip()
            dedupe_key = f"{sid}:{zh_title}"
            if dedupe_key in used_titles:
                continue
            used_titles.add(dedupe_key)

            # Never let the English source description fill a zh field:
            # the model sometimes returns summary in English (or omits
            # it), which previously published English text as the
            # Chinese summary on the home/today/impact pages.
            zh_body = clean_zh_text(item.get("zhContent") or "")
            zh_summary = clean_zh_text(item.get("summary") or "")
            if item.get("_degraded"):
                # 降級版語言分離：中文欄位去英文、英文欄位去中文，
                # 否則發布門檻（中文標題混英文／英文混中文）擋下整版。
                zh_title = _strip_latin(zh_title)
                zh_summary = _strip_latin(zh_summary)
                zh_body = _strip_latin(zh_body)
                en_title = _strip_cjk(en_title)
            if not _is_zh_text(zh_summary):
                zh_summary = _zh_summary_from(zh_body, zh_title)
            if not _is_zh_text(zh_body):
                zh_body = zh_summary
            en_summary = str(item.get("enSummary") or "").strip()
            # 黃燈來源強制自撰摘要：不得保留來源摘要原文，
            # 模型沒給或照抄 description 時只用英文標題組句。
            _desc_norm = re.sub(r"\s+", " ", str(src.get("description") or "")).strip().lower()
            _sum_norm = re.sub(r"\s+", " ", en_summary).strip().lower()
            if license_tier(sid) == "yellow" and (
                not en_summary or _is_zh_text(en_summary)
                or (_desc_norm and _sum_norm and (_sum_norm in _desc_norm or _desc_norm in _sum_norm))
            ):
                en_summary = en_title.rstrip(".") + "."
            elif not en_summary or _is_zh_text(en_summary):
                en_summary = str(src["description"] or en_title).strip()
            en_body = str(item.get("enContent") or "").strip()
            if not en_body or _is_zh_text(en_body):
                en_body = en_summary
            if item.get("_degraded"):
                en_summary = _strip_cjk(en_summary) or en_title.rstrip(".") + "."
                en_body = _strip_cjk(en_body) or en_summary
            source_name = str(src["sourceName"]).strip()
            raw_url = str(src.get("url") or "").strip()
            source_url = _normalize_article_url(raw_url)
            if not source_url or not source_host_matches(sid, source_url):
                continue
            accessed_at = now.isoformat(timespec="seconds")
            published_at = str(src.get("publishedAt") or accessed_at).strip()

            used_indices.add(idx)
            used_sources.add(sid)
            used_categories.add(cat)
            source_use_counts[sid] = source_use_counts.get(sid, 0) + 1
            category_use_counts[cat] = category_use_counts.get(cat, 0) + 1
            zone_use_counts[story_zone] += 1

            license_text, license_url = source_license(src)
            enriched_stories.append(
                {
                    "id": story_id,
                    "sourceIndex": idx,
                    "sourceId": sid,
                    "region": src["region"],
                    "continent": _resolve_continent(src, item, zh_title, zh_summary),
                    "country": (
                        str(item.get("country") or "").strip()
                        or {"TW": "Taiwan", "CN": "China", "AU": "Australia", "NZ": "New Zealand", "EU": "Europe", "BR": "Brazil", "AF": "Africa", "SA": "South America", "US": "United States"}.get(src.get("region", ""), "")
                    ),
                    "url": source_url,
                    "zone": story_zone,
                    "importance": max(1, min(5, int(item.get("importance") or 3))) if str(item.get("importance") or "").isdigit() else 3,
                    "impact": {
                        "kind": str(item["impact"]["kind"]).strip(),
                        "zh": str(item["impact"]["zh"]).strip(),
                        "en": str(item["impact"]["en"]).strip(),
                        "relevant": item["impact"]["relevant"],
                    },
                    # 與台灣關係分數一路帶進 news.json／archive：國際
                    # Gemini 稿帶寫稿時的分數；台灣區與非 Gemini 稿
                    # （降級模板／庫存）一律 None（版面不顯示此欄位）。
                    "taiwanScore": (
                        item.get("taiwanScore")
                        if story_zone == "international"
                        and _valid_taiwan_score(item.get("taiwanScore"))
                        else None
                    ),
                    "publishedAt": published_at,
                    "category": {"zh": TOPIC_LABELS[cat][0], "en": TOPIC_LABELS[cat][1]},
                    "title": {"zh": zh_title, "en": en_title},
                    "summary": {"zh": zh_summary, "en": en_summary},
                    "content": {"zh": zh_body, "en": en_body},
                    "source": {
                        "id": sid,
                        "name": source_name,
                        "zh": SOURCE_ZH_NAMES.get(sid) or _strip_latin(source_name) or source_name,
                        "en": SOURCE_EN_NAMES.get(sid) or _strip_cjk(source_name) or source_name,
                        "url": source_url,
                        "publishedAt": published_at,
                        "accessedAt": accessed_at,
                        "status": "verified",
                        # license and attribution both hold the full
                        # attribution statement (validate_news requires
                        # attribution non-empty under REQUIRE_OPEN_LICENSE);
                        # build_site dedupes identical text at display.
                        "license": license_text,
                        "licenseUrl": license_url,
                        "attribution": license_text,
                        "author": corrected_author(source_url, str(src.get("author") or "").strip()),
                    },
                    "degraded": bool(item.get("_degraded")),
                    "fromStockpile": bool(item.get("_stockpile")),
                    "stockId": str(item.get("stockId") or ""),
                    "editorial": {
                        "verified": True,
                        "note": ("降級版：人工智慧服務未回應，依來源原文標題與摘要照標準格式整理。"
                                 if item.get("_degraded") else
                                 "編輯分析：依公開來源整理，供雙語閱讀參考。"),
                    },
                }
            )
            if len(enriched_stories) == 14:
                break
        if len(enriched_stories) == 14:
            break

    seen_source_names: set[str] = set()
    deduped_stories: list[dict[str, Any]] = []
    for story in enriched_stories:
        name = str(story.get("source", {}).get("name", "")).strip().lower()
        if name and list(seen_source_names).count(name) >= 3:
            continue
        seen_source_names.add(name)
        deduped_stories.append(story)
    enriched_stories = deduped_stories
    return enriched_stories, used_indices


def _published_story_keys() -> set[tuple[str, str]]:
    """已刊過的 (sourceId, url) 集合：現行 news.json＋archive 全部版次。

    暫存區去重用：刊過的稿子不再進暫存、暫存撈回時也跳過已刊的。
    """
    keys: set[tuple[str, str]] = set()
    for path in (NEWS_JSON_PATH, ARCHIVE_JSON_PATH):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        payloads = data if isinstance(data, list) else [data]
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            for story in payload.get("newsList") or payload.get("stories") or []:
                if not isinstance(story, dict):
                    continue
                source = story.get("source") if isinstance(story.get("source"), dict) else {}
                sid = str(story.get("sourceId") or source.get("id") or "").strip()
                url = str(story.get("url") or source.get("url") or "").strip()
                if sid and url:
                    keys.add((sid, url))
    return keys


def _story_key(story: dict[str, Any]) -> tuple[str, str]:
    # 委託 redesign_rules.story_key（唯一出處，2027-01-01 地基步收斂）。
    return shared_story_key(story)


def _parse_saved_at(entry: dict[str, Any]) -> dt.datetime | None:
    """解析 holding 條目的存入時間；savedAt 缺失時以 editionDate
    當日 00:00（台北）回退；都解析不出回傳 None（視為無法判定）。

    savedAt 有值卻無法解析、或兩個欄位都無法解析時，記一筆
    INVALID_SAVED_AT 告警（只 log、不刪條目）：這類條目在保留期
    判定上保守不淘汰（_holding_entry_expired 回 False），靠告警
    讓人工查得到，不讓壞資料靜默永久留存（外評 ChatGPT P2-1）。
    """
    raw = str(entry.get("savedAt") or "")
    if raw:
        try:
            parsed = dt.datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=TZ_TPE)
            return parsed
        print(
            f"WARN: INVALID_SAVED_AT：暫存條目 savedAt 無法解析"
            f"（{raw!r}），改以 editionDate 回退判定、不刪除",
            flush=True)
    try:
        day = dt.date.fromisoformat(str(entry.get("editionDate") or ""))
    except ValueError:
        print(
            "WARN: INVALID_SAVED_AT：暫存條目 savedAt 與 editionDate "
            "都無法解析，保留不淘汰（請人工檢查）",
            flush=True)
        return None
    return dt.datetime(day.year, day.month, day.day, tzinfo=TZ_TPE)


def _holding_entry_expired(entry: dict[str, Any], now: dt.datetime) -> bool:
    """48 小時實算（設計書 v2）：now − savedAt > 48h 才算到期；
    恰滿 48:00 仍保留。時間無法解析時保守不淘汰（不誤殺）。"""
    saved = _parse_saved_at(entry)
    if saved is None:
        return False
    return (now - saved) > dt.timedelta(hours=HOLDING_RETENTION_HOURS)


def _note_holding_expired(entry: dict[str, Any], now: dt.datetime) -> None:
    """holding 條目到期淘汰時記一筆 EXPIRED 生命週期事件（只進
    該版出刊紀錄，不另存檔、不算淘汰碼）。"""
    story = entry.get("story") if isinstance(entry.get("story"), dict) else {}
    title = story.get("title") if isinstance(story.get("title"), dict) else {}
    HOLDING_LIFECYCLE_EVENTS.append({
        "event": "EXPIRED",
        "storyId": str(story.get("id") or ""),
        "sourceId": str(story.get("sourceId") or ""),
        "titleZh": str(title.get("zh") or ""),
        "savedAt": str(entry.get("savedAt") or ""),
        "expiredAt": now.isoformat(timespec="seconds"),
    })


def reason_class_for_code(reason_code: str | None) -> str:
    """由單則淘汰代碼對映 reasonClass（相容欄位）；未知代碼保守
    歸 composition_overflow（不誤殺可回收的好稿）。"""
    if not reason_code:
        return HOLDING_CLASS_COMPOSITION
    return _REASON_CODE_CLASS.get(str(reason_code),
                                  HOLDING_CLASS_COMPOSITION)


def pick_reason_code(codes: list[str]) -> str | None:
    """多重原因取優先順序最高者（REASON_CODE_PRIORITY）；空回 None。"""
    valid = [c for c in codes if c in REASON_CODES]
    if not valid:
        return None
    return min(valid, key=REASON_CODE_PRIORITY.index)


def holding_retrieve_enabled() -> bool:
    """暫存撈回開關（設計書 v2，站主 B 拍板）：環境變數
    TRANSBRIEF_HOLDING_RETRIEVE 明示啟用才開，預設關閉。
    關閉時 main 流程不得把 holding 候選併入備選池。"""
    return os.environ.get(
        "TRANSBRIEF_HOLDING_RETRIEVE", "").strip().lower() in (
            "1", "true", "yes", "on")


def records_fail_test_active() -> bool:
    """故意失敗測試開關（設計書 v2）：雙重條件——環境變數
    TRANSBRIEF_RECORDS_FAIL_TEST=1，且 GITHUB_REF 存在且不是
    main（外評 ChatGPT P2-3：只封 main 不夠，ref 缺失時也不該
    啟用）。在 main 上誤設變數時拒絕啟用並印警告，主流程照常。"""
    if os.environ.get("TRANSBRIEF_RECORDS_FAIL_TEST", "").strip() != "1":
        return False
    ref = os.environ.get("GITHUB_REF", "").strip()
    if not ref:
        print(
            "WARN: TRANSBRIEF_RECORDS_FAIL_TEST 已設定但 GITHUB_REF "
            "不存在，拒絕啟用（無法證明不在 main 上），主流程照常。",
            flush=True)
        return False
    if ref == "refs/heads/main":
        print(
            "WARN: TRANSBRIEF_RECORDS_FAIL_TEST 在 main 上拒絕啟用"
            "（故意失敗測試只准在分支上跑），主流程照常運行。",
            flush=True)
        return False
    return True


def _note_writing_rejection(source_id: str, title_zh: str,
                            reason_code: str) -> None:
    """寫稿層逐則攔截紀錄：收進該版出刊紀錄的淘汰清單。"""
    WRITING_REJECTIONS.append({
        "storyId": "",
        "sourceId": str(source_id or ""),
        "titleZh": str(title_zh or ""),
        "stage": "writing",
        "reasonCode": reason_code,
    })


def _note_fact_gate_findings(source_id: str, title_zh: str,
                             findings: list[dict[str, Any]],
                             mode: str,
                             story_key: str = "") -> None:
    """最小事實關發現紀錄：每條 finding 一筆，mode 是 gate（寫稿
    門檻）或 template（降級模板稿、只記錄不擋）。storyKey 是
    候補的穩定故事身分（story_id，以來源 URL 為準；第 7 步審查
    修正 W3）——系統性停發計數以它去重，同一候補重寫後改了
    草稿標題也只計一則；titleZh 只是顯示用、會隨重寫變動。"""
    for finding in findings:
        FACT_GATE_FINDINGS.append({
            "storyId": "",
            "storyKey": str(story_key or ""),
            "sourceId": str(source_id or ""),
            "titleZh": str(title_zh or ""),
            "type": str(finding.get("type") or ""),
            "field": str(finding.get("field") or ""),
            "detail": str(finding.get("detail") or ""),
            "blocking": bool(finding.get("blocking")),
            # 三態判定（2027-01-02 修法包 G1）：verdict＝
            # conflict／unverifiable／""（無判定，如 FACT_STATE）；
            # quarantine＝證據不足待複核的隔離標記（方式三）。
            "verdict": str(finding.get("verdict") or ""),
            "quarantine": bool(finding.get("quarantine")),
            "mode": mode,
        })


def load_holding() -> list[dict[str, Any]]:
    """讀取內部暫存區（holding/holding.json）；不存在或壞檔回傳 []。"""
    try:
        data = json.loads(HOLDING_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


_EVIDENCE_REASON_MARKERS = (
    "無具體傳導路徑", "模板推論", "impact 缺失", "證據空話",
    EARLY_EVIDENCE_REASON,
)
_COMPOSITION_REASON_MARKERS = (
    "0 分", "則數", "個洲", "主題", "集中", "NASA", "連結", "授權",
)


def _holding_reason_class(reason: str) -> str:
    """依被擋原因文字判定暫存原因類別（save_to_holding 未明示時用）。

    只有「純證據／路徑問題」才判 evidence_hollow；同時出現配比類
    訊號、或兩類都分不出時，一律 composition_overflow——保守不誤殺
    可回收的好稿（整批存入時批內通常混有合格稿，只有早驗逐則剔除
    的稿能精確標成 evidence_hollow，且該路徑會明示 reason_class）。
    """
    text = str(reason or "")
    if (any(m in text for m in _EVIDENCE_REASON_MARKERS)
            and not any(m in text for m in _COMPOSITION_REASON_MARKERS)):
        return HOLDING_CLASS_EVIDENCE
    return HOLDING_CLASS_COMPOSITION


def save_to_holding(
    stories: list[dict[str, Any]],
    *,
    reason: str,
    today_str: str,
    slot: str,
    now: dt.datetime,
    reason_class: str | None = None,
    reason_code: str | None = None,
) -> int:
    """把被驗證擋下的發布格式稿件存進內部暫存區，連同被擋原因。

    每則存 {savedAt, editionDate, slot, reason, reasonClass, story}；
    呼叫端有給 reason_code（設計書 v2 單則淘汰代碼）時另存
    reasonCode，且 reasonClass 改由代碼對映產生（呼叫端明示
    reason_class 時以明示為準）。去重：已刊過（news.json／archive
    有同 sourceId+url）的不進、暫存內已有的不重複進。保留上限：
    savedAt 起算 48 小時實算（到期記 EXPIRED 生命週期事件）、
    總量最多 HOLDING_MAX_ENTRIES 則（舊的先淘汰）。
    回傳實際新增則數。
    暫存是保命機制，不能反過來擋出刊流程：任何失敗只印 WARN。
    """
    if reason_class is None:
        if reason_code:
            reason_class = reason_class_for_code(reason_code)
        else:
            reason_class = _holding_reason_class(reason)
    try:
        entries = load_holding()
        published = _published_story_keys()
        known = {
            _story_key(entry["story"])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("story"), dict)
        }
        added = 0
        for story in stories:
            if not isinstance(story, dict):
                continue
            key = _story_key(story)
            if not key[0] or not key[1] or key in published or key in known:
                continue
            new_entry: dict[str, Any] = {
                "savedAt": now.isoformat(timespec="seconds"),
                "editionDate": today_str,
                "slot": slot,
                "reason": str(reason),
                "reasonClass": reason_class,
                "story": story,
            }
            if reason_code:
                new_entry["reasonCode"] = str(reason_code)
            entries.append(new_entry)
            known.add(key)
            added += 1
        kept_entries: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if _holding_entry_expired(entry, now):
                _note_holding_expired(entry, now)
                continue
            kept_entries.append(entry)
        entries = kept_entries
        if len(entries) > HOLDING_MAX_ENTRIES:
            entries = entries[-HOLDING_MAX_ENTRIES:]
        atomic_write_json(HOLDING_JSON_PATH, entries)
        if added:
            print(
                f"INFO: 內部暫存區：新增 {added} 則被擋稿件"
                f"（原因：{reason}），目前共 {len(entries)} 則",
                flush=True,
            )
        return added
    except Exception as exc:  # 暫存寫入失敗不擋出刊流程（穩定優先）
        print(f"WARN: 內部暫存區寫入失敗（不影響出刊流程）：{exc}", flush=True)
        return 0


def load_holding_candidates(
    today_str: str, now: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """撈回候選：保留期內、未刊過的暫存稿（發布格式）。

    供之後版次的換選與人工組版使用；撈回不刪除，真正刊出後由
    consume_holding 移除。撈回的稿子仍須過完整驗證才准刊。
    reasonClass == evidence_hollow 的條目禁止直接撈回（撈回仍會被
    同一套驗證擋下、只會空轉）；無此欄位的舊條目視為可撈回。
    保留期以 savedAt 實算 48 小時（設計書 v2）；now 未給時以
    today_str 當日 00:00（台北）為基準時刻。
    """
    if now is None:
        try:
            day = dt.date.fromisoformat(today_str)
        except ValueError:
            return []
        now = dt.datetime(day.year, day.month, day.day, tzinfo=TZ_TPE)
    published = _published_story_keys()
    candidates: list[dict[str, Any]] = []
    for entry in load_holding():
        if not isinstance(entry, dict):
            continue
        if entry.get("reasonClass") == HOLDING_CLASS_EVIDENCE:
            continue
        if _holding_entry_expired(entry, now):
            continue
        story = entry.get("story")
        if not isinstance(story, dict):
            continue
        if _story_key(story) in published:
            continue
        candidates.append(story)
    return candidates


def consume_holding(stories: list[dict[str, Any]]) -> None:
    """稿件正式刊出後從暫存區移除，避免日後被重複撈回。"""
    keys = {_story_key(story) for story in stories if isinstance(story, dict)}
    keys.discard(("", ""))
    if not keys:
        return
    try:
        entries = load_holding()
        kept = [
            entry for entry in entries
            if not (isinstance(entry, dict)
                    and isinstance(entry.get("story"), dict)
                    and _story_key(entry["story"]) in keys)
        ]
        if len(kept) != len(entries):
            atomic_write_json(HOLDING_JSON_PATH, kept)
            print(f"INFO: 內部暫存區：移除 {len(entries) - len(kept)} 則已刊稿件", flush=True)
    except Exception as exc:  # 同 save_to_holding：不擋出刊
        print(f"WARN: 內部暫存區移除已刊稿失敗（不影響出刊）：{exc}", flush=True)


def reselect_for_impact(
    enriched_stories: list[dict[str, Any]],
    spare_enriched: list[dict[str, Any]],
    *,
    today_str: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None:
    """換選修法（純函數：不呼叫 Gemini、不寫檔）。

    國際區與台灣關係 0 分則數超過發布門檻上限
    （PUBLISH_GATE_MAX_NO_RELATION）時，從備選池（分數 ≥1 的國際稿，
    同版 spares 與暫存區撈回稿都在 spare_enriched 裡，呼叫端決定
    順序）換選／移出超額的 0 分稿。

    2026-12-29 改版（run #113 教訓）：舊版只照重要度由低到高挑一組
    處理組、只驗移出後則數，移完的組合可能撞其他門檻（實例：移出
    最低重要度 3 則後剩餘只涵蓋 2 個洲，被「至少 3 個洲」擋下，整版
    保留上一版）。新版全列舉候選組合（處理組 × 換入組合），依決定性
    排序逐組在深拷貝上跑完整預檢（validate_editorial_set＋
    publish_gate＋NASA 每版最多一則），第一組全過者勝出；全滅回傳
    None（呼叫端走暫存區＋保留上一版）。排序鍵：(a) 純移出少者優先
    (b) 換入稿分數總和高者優先 (c) 處理組重要度總和低者優先
    (d) 換入稿重要度總和高者優先 (e) 稿件在原清單的索引組合裁決
    平手（不用 id()）。原始輸入絕不修改：重編 story id 只發生在
    拷貝上；回傳的新清單是拷貝，換出／換入回傳原始物件。
    預檢上限 5000 組（決定性順序）。
    """
    from redesign_rules import publish_gate

    def _importance(story: dict[str, Any]) -> int:
        return int(story.get("importance") or 3)

    def _score(story: dict[str, Any]) -> int:
        return taiwan_relation_score(story) or 0

    # 0 分國際稿：連同在原清單的索引一起記下，組合列舉與平手裁決
    # 都用索引，不用 id()。
    zero_entries = [
        (index, story) for index, story in enumerate(enriched_stories)
        if zone_of_story(story) == "international"
        and taiwan_relation_score(story) == 0
    ]
    excess = len(zero_entries) - PUBLISH_GATE_MAX_NO_RELATION
    if excess <= 0:
        return None
    # 備選池：分數 ≥1 的國際稿，照 (−分數, −重要度) 排序只取前 6 則；
    # 同時記下在 spare_enriched 的原始索引供平手裁決。
    pool_entries = [
        (index, story) for index, story in enumerate(spare_enriched)
        if zone_of_story(story) == "international" and _score(story) >= 1
    ]
    pool_entries.sort(key=lambda entry: (-_score(entry[1]),
                                         -_importance(entry[1])))
    pool_entries = pool_entries[:6]
    pool = [story for _, story in pool_entries]

    intl_total = sum(1 for s in enriched_stories
                     if zone_of_story(s) == "international")
    plan_swap = min(excess, len(pool))
    plan_drop = excess - plan_swap
    print(
        f"INFO: 換選診斷：國際區 0 分 {len(zero_entries)} 則、需處理 {excess} 則、"
        f"備選可用 {len(pool)} 則、換入 {plan_swap} 則、純移出 {plan_drop} 則、"
        f"國際區 {intl_total} → {intl_total - plan_drop} 則")
    if intl_total - plan_drop < ZONE_STORY_MIN:
        print(
            f"INFO: 換選放棄：移出後國際區僅 {intl_total - plan_drop} 則，"
            f"低於每區最低 {ZONE_STORY_MIN} 則")
        return None

    # 全列舉候選組合：處理組（zero_entries 任選 excess 則）× 換入數
    # swap_k（0..min(excess, len(pool))）× pool 任選 swap_k 則。
    # 國際區移出後則數 < ZONE_STORY_MIN 的組合直接跳過不預檢。
    zero_pos_by_index = {index: pos for pos, (index, _) in enumerate(zero_entries)}
    plan: list[tuple[tuple, tuple[int, ...], tuple[int, ...]]] = []
    for handled in itertools.combinations(range(len(zero_entries)), excess):
        # 處理組內照重要度由低到高（同重要度以原清單索引）排序，
        # 前 swap_k 則與換入稿依序配對替換，其餘純移出。
        handled_by_importance = tuple(sorted(
            handled,
            key=lambda pos: (_importance(zero_entries[pos][1]),
                             zero_entries[pos][0])))
        handled_importance_sum = sum(
            _importance(zero_entries[pos][1]) for pos in handled)
        handled_key = tuple(zero_entries[pos][0] for pos in handled)
        for swap_k in range(min(excess, len(pool_entries)) + 1):
            drops = excess - swap_k
            if intl_total - drops < ZONE_STORY_MIN:
                continue
            for swap_pos in itertools.combinations(
                    range(len(pool_entries)), swap_k):
                sort_key = (
                    drops,
                    -sum(_score(pool_entries[pos][1]) for pos in swap_pos),
                    handled_importance_sum,
                    -sum(_importance(pool_entries[pos][1]) for pos in swap_pos),
                    handled_key,
                    tuple(pool_entries[pos][0] for pos in swap_pos),
                )
                plan.append((sort_key, handled_by_importance, swap_pos))
    plan.sort(key=lambda item: item[0])

    precheck_limit = 5000
    tried = 0
    capped = False
    fail_reasons: dict[str, int] = {}
    for _key, handled_by_importance, swap_pos in plan:
        if tried >= precheck_limit:
            capped = True
            break
        tried += 1
        paired = {
            handled_by_importance[i]: pool_entries[swap_pos[i]][1]
            for i in range(len(swap_pos))
        }
        handled_set = set(handled_by_importance)
        candidate: list[dict[str, Any]] = []
        for index, story in enumerate(enriched_stories):
            pos = zero_pos_by_index.get(index)
            if pos is not None and pos in handled_set:
                if pos in paired:
                    candidate.append(copy.deepcopy(paired[pos]))
                continue
            candidate.append(copy.deepcopy(story))
        for new_index, story in enumerate(candidate, 1):
            story["id"] = f"{today_str}-{new_index}"
        try:
            validate_editorial_set(candidate, allow_degraded=False)
        except RuntimeError as exc:
            reason = str(exc)
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        gate_errors = publish_gate(candidate)
        if gate_errors:
            reason = str(gate_errors[0])
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        if sum(1 for s in candidate if s.get("sourceId") == "nasa") > MAX_NASA_PER_EDITION:
            reason = "NASA 超過每版最多一則"
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        swapped_out = [zero_entries[pos][1] for pos in handled_by_importance]
        swapped_in = [pool_entries[pos][1] for pos in swap_pos]
        print(
            f"INFO: 換選搜尋：共試 {tried} 組，勝出組合換入 {len(swapped_in)} 則、"
            f"純移出 {len(swapped_out) - len(swapped_in)} 則")
        return candidate, swapped_out, swapped_in

    reason_stats = "、".join(
        f"{reason}×{count}"
        for reason, count in sorted(
            fail_reasons.items(), key=lambda item: (-item[1], item[0])))
    if capped:
        print(
            f"INFO: 換選搜尋：達預檢上限 {precheck_limit} 組"
            f"（共 {len(plan)} 組，未試完），無組合通過預檢（{reason_stats}）")
    else:
        print(
            f"INFO: 換選搜尋：共試 {tried} 組，全部試完仍無組合通過預檢"
            f"（{reason_stats}）")
    return None


def _constrained_story_stats(story: dict[str, Any]) -> tuple[int, int, int]:
    """受約束重新選稿的單稿偏好統計：(AI 稿 1/0, 有影響證據 1/0,
    關係分數)。有影響證據走第 1 步 impact_state 三態（proven 才算），
    不另寫第二套判定；台灣區 impact_state 為 None → 0。"""
    from redesign_rules import impact_state

    is_ai = 0 if (story.get("_degraded") or story.get("degraded")) else 1
    proven = 1 if impact_state(story) == "proven" else 0
    return is_ai, proven, taiwan_relation_score(story) or 0


def reselect_constrained(
    stories: list[dict[str, Any]],
    spares: list[dict[str, Any]],
    *,
    today_str: str,
    max_precheck: int = 3000,
    max_iterations: int = 20000,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """受約束重新選稿（定案版設計二・二級組版罰，2027-01-01 第 3 步）。

    純函數：不呼叫 Gemini、不寫檔、不改輸入（候選一律深拷貝、比照
    reselect_for_impact 重編 id）。組版因配比類問題（國際區未證明
    超額、單一來源／類別集中）擋下時，把整版當組合問題：嫌疑稿
    （未證明稿＋超限組內稿）與合格備選（spares，呼叫端給的備選池）
    組成候選計劃，依偏好序（總則數多 → AI 稿多 → 有影響證據稿多
    → 關係分數總和高）排序後逐組跑完整重驗（validate_editorial_set
    ＋publish_gate＋NASA 上限，與終驗同一套），第一組全過者即偏好
    序下的最優可行解。偏好鍵可由計劃描述直接算出（剔除／換入的
    加減），故不需試完全部才知道最優。

    剔除護欄：換入只能替換被剔除的位置（|換入| ≤ |剔除|，版面則
    數只減不增）；純剔除計劃的結果則數必少於同剔除數的換入計劃，
    偏好排序天然把替換排在剔除之前；且任何計劃都要通過完整重驗
    （含每區則數下限、類別、洲數、未證明上限）才算可行——「剔除
    後仍可行」由重驗本身保證。二級只准替換／剔除，不改稿件文字。

    搜尋上限（防指數爆炸；2027-01-01 三方審查修正 S1/S2 改版）：
    每區嫌疑 ≤7、每區備選 ≤6、每區剔除 ≤4（此三截斷會縮小搜尋
    空間，發生時 diag["truncated"] 據實標記、searchComplete=False、
    optimalityProven 不得宣稱）。每區計劃選項全數生成不截斷——
    最壞值驗算：嫌疑 7、備選 6、剔除 0..4 時
    Σ C(7,r)·Σ_{k≤r} C(6,k) = 1+49+462+1470+1995 = 3977 組／區。
    全域計劃（兩區笛卡兒積，最壞 3977² ≈ 1580 萬組）不預先物化，
    改以 heapq 惰性合併：兩區選項各自已依偏好鍵排序，合併鍵為
    兩區 delta 的分量和（字典序單調），逐組產出描述子；逐組先以
    描述子算兩區則數做預篩（不建候選、不計 precheck），過預篩才
    深拷貝建候選＋完整重驗。迭代（描述子產出）≤max_iterations
    （預設 20000：每組迭代只是 O(1) 算術＋heap 操作，20000 組
    遠低於 1 秒，此上限是 heap 前沿的記憶體／時間護欄，約為
    precheck 上限的 6.7 倍）、完整重驗 ≤max_precheck（預設
    3000，與 reselect_for_impact 的 5000 組預檢同量級）。任一
    上限達限 → diag["capped"]=True、searchComplete=False，原因
    清單明示不排除搜尋範圍外有可行組合（不假裝無解）。

    回傳 (result, diag)：result 成功為 {"stories", "removed",
    "added"}（removed／added 為原始物件，stories 為深拷貝新清單）、
    失敗為 None；diag = {"prechecks", "plans", "iterations",
    "capped", "truncated", "searchComplete", "optimalityProven",
    "failReasons", "reasons"}，失敗時 reasons 為無解原因清單
    （_reselect_conflict_reasons，以未截斷的完整備選清單計算）。
    """
    from redesign_rules import is_unproven_international, publish_gate

    diag: dict[str, Any] = {
        "prechecks": 0, "plans": 0, "iterations": 0, "capped": False,
        "truncated": {"suspects": False, "spares": False},
        "searchComplete": True, "optimalityProven": False,
        "failReasons": {}, "reasons": []}

    original_errors: list[str] = []
    try:
        validate_editorial_set(stories, allow_degraded=False)
    except RuntimeError as exc:
        original_errors.append(str(exc))
    try:
        original_errors.extend(publish_gate(stories))
    except Exception as exc:  # pragma: no cover
        original_errors.append(f"發布門檻檢查失敗：{exc}")

    # ---- 備選池：排除已在版內者、去重、分區排序；完整清單留給
    # 無解原因分析（容量數字必須以未截斷資料計算，S2），搜尋用
    # 池截斷 ≤6 並據實標記 truncated。排序鍵：有影響證據優先 →
    # AI 稿優先（S5：避免模板備選在截斷時擠掉 AI 備選）→ 關係
    # 分數高 → 重要度高 → 原索引。----
    current_keys = {_story_key(s) for s in stories}
    full_spare_by_zone: dict[str, list[tuple[int, dict[str, Any]]]] = {
        "taiwan": [], "international": []}
    seen_keys: set[str] = set()
    for spare_index, spare in enumerate(spares):
        if not isinstance(spare, dict):
            continue
        key = _story_key(spare)
        if not key or key in current_keys or key in seen_keys:
            continue
        seen_keys.add(key)
        full_spare_by_zone[zone_of_story(spare)].append(
            (spare_index, spare))
    spare_by_zone: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for zone in full_spare_by_zone:
        full_spare_by_zone[zone].sort(key=lambda entry: (
            -_constrained_story_stats(entry[1])[1],
            -_constrained_story_stats(entry[1])[0],
            -_constrained_story_stats(entry[1])[2],
            -int(entry[1].get("importance") or 3),
            entry[0]))
        if len(full_spare_by_zone[zone]) > 6:
            diag["truncated"]["spares"] = True
        spare_by_zone[zone] = full_spare_by_zone[zone][:6]

    # ---- 嫌疑稿與每區剔除下限 ----
    # 嫌疑 = 超限組（來源／類別）內全部稿；國際區未證明稿僅在未證明
    # 本身超額時列入（未超額的未證明稿與觸發原因無關，不動它）。
    # 未證明單稿判定走 redesign_rules.is_unproven_international
    # （S6 共用化，與計數函式同一把尺）。
    suspects_by_zone: dict[str, list[int]] = {"taiwan": [], "international": []}
    membership: dict[int, int] = {}
    lb_by_zone = {"taiwan": 0, "international": 0}
    unproven_indices = [
        index for index, story in enumerate(stories)
        if is_unproven_international(story)]
    unproven_excess = len(unproven_indices) - MAX_NO_TAIWAN_RELATION
    if unproven_excess > 0:
        lb_by_zone["international"] = unproven_excess
        for index in unproven_indices:
            suspects_by_zone["international"].append(index)
            membership[index] = membership.get(index, 0) + 1
    for zone in ("taiwan", "international"):
        source_groups: dict[str, list[int]] = {}
        category_groups: dict[str, list[int]] = {}
        for index, story in enumerate(stories):
            if zone_of_story(story) != zone:
                continue
            source_id = str(story.get("sourceId") or "").strip()
            if source_id:
                source_groups.setdefault(source_id, []).append(index)
            category = _category_zh(story)
            if category:
                category_groups.setdefault(category, []).append(index)
        for groups, cap in ((source_groups, MAX_PER_ZONE_SOURCE),
                            (category_groups, MAX_PER_ZONE_CATEGORY)):
            for members in groups.values():
                if len(members) > cap:
                    lb_by_zone[zone] = max(lb_by_zone[zone],
                                           len(members) - cap)
                    for index in members:
                        if index not in suspects_by_zone[zone]:
                            suspects_by_zone[zone].append(index)
                        membership[index] = membership.get(index, 0) + 1
    # NASA 每版上限是整版硬限制（與終驗同一套檢查的一部分），但
    # NASA 稿未必落在任何超限組內：2 則 NASA 若類別互異、來源計數
    # 又未破每區來源上限，就完全不在嫌疑內，搜尋永遠修不好
    # （S4 盲點）。超限時 NASA 稿列入嫌疑、lb 納入其超額數（與
    # 其他超限組取 max 的既有語意一致）。
    nasa_indices = [
        index for index, story in enumerate(stories)
        if str(story.get("sourceId") or "").strip() == "nasa"]
    nasa_excess = len(nasa_indices) - MAX_NASA_PER_EDITION
    if nasa_excess > 0:
        for index in nasa_indices:
            zone = zone_of_story(stories[index])
            lb_by_zone[zone] = max(lb_by_zone[zone], nasa_excess)
            if index not in suspects_by_zone[zone]:
                suspects_by_zone[zone].append(index)
            membership[index] = membership.get(index, 0) + 1
    for zone in suspects_by_zone:
        suspects_by_zone[zone].sort(key=lambda index: (
            -membership.get(index, 0),
            taiwan_relation_score(stories[index]) or 0,
            int(stories[index].get("importance") or 3),
            index))
        if len(suspects_by_zone[zone]) > 7:
            diag["truncated"]["suspects"] = True
        suspects_by_zone[zone] = suspects_by_zone[zone][:7]

    if not any(suspects_by_zone[zone] for zone in suspects_by_zone):
        diag["reasons"] = _reselect_conflict_reasons(
            stories, full_spare_by_zone, original_errors, diag)
        return None, diag

    # ---- 每區計劃選項：(偏好 delta, 剔除的稿件索引組,
    # 換入的備選池位置組)，全數生成不截斷（S1：舊版 ≤150 截斷會
    # 把可行解整批擠掉——未證明嫌疑 4／超額 2／備選 6 時，不減
    # 則數的替換計劃就有 185 組，150 截斷後連純剔除計劃都進不
    # 來，實測驗算見 WORKLOG）。每區選項依局部偏好鍵排序，供
    # 全域 heapq 惰性合併。----
    def _zone_options(zone: str) -> list[tuple[tuple[int, int, int, int],
                                               tuple[int, ...],
                                               tuple[int, ...]]]:
        suspects = suspects_by_zone[zone]
        pool = spare_by_zone[zone]
        if not suspects:
            return [((0, 0, 0, 0), (), ())]
        lb = lb_by_zone[zone]
        max_removals = min(len(suspects), 4)
        if lb > max_removals:
            diag["capped"] = True
            return []
        options: list[tuple[tuple[int, int, int, int],
                            tuple[int, ...], tuple[int, ...]]] = []
        for removals_n in range(lb, max_removals + 1):
            for removed in itertools.combinations(suspects, removals_n):
                removed_stats = [_constrained_story_stats(stories[i])
                                 for i in removed]
                for additions_n in range(0, removals_n + 1):
                    for added in itertools.combinations(
                            range(len(pool)), additions_n):
                        added_stats = [_constrained_story_stats(pool[p][1])
                                       for p in added]
                        delta = (
                            additions_n - removals_n,
                            sum(a[0] for a in added_stats)
                            - sum(r[0] for r in removed_stats),
                            sum(a[1] for a in added_stats)
                            - sum(r[1] for r in removed_stats),
                            sum(a[2] for a in added_stats)
                            - sum(r[2] for r in removed_stats))
                        options.append((delta, removed, added))
        options.sort(key=lambda item: (
            tuple(-value for value in item[0]),
            len(item[1]) + len(item[2]), item[1], item[2]))
        return options

    zone_options = {zone: _zone_options(zone)
                    for zone in ("taiwan", "international")}
    if not all(zone_options[zone] for zone in zone_options):
        diag["searchComplete"] = False
        diag["reasons"] = _reselect_conflict_reasons(
            stories, full_spare_by_zone, original_errors, diag)
        diag["reasons"].append(
            "搜尋未完成（達上限或截斷），不排除搜尋範圍外有可行組合")
        return None, diag

    # ---- 全域計劃：偏好鍵由描述直接算；兩區選項各自已排序，
    # 合併鍵（兩區 delta 分量和）對任一區索引單調，heapq 惰性
    # 合併逐組產出描述子（不物化笛卡兒積），第一組通過完整重驗
    # 者即搜尋空間內偏好最優。----
    base_total = len(stories)
    base_ai = sum(_constrained_story_stats(s)[0] for s in stories)
    base_proven = sum(_constrained_story_stats(s)[1] for s in stories)
    base_score = sum(_constrained_story_stats(s)[2] for s in stories)
    base_zone_counts = {
        zone: sum(1 for s in stories if zone_of_story(s) == zone)
        for zone in ("taiwan", "international")}
    opt_tw = zone_options["taiwan"]
    opt_intl = zone_options["international"]
    diag["plans"] = len(opt_tw) * len(opt_intl)

    def _combined_key(i: int, j: int) -> tuple:
        d_tw = opt_tw[i][0]
        d_in = opt_intl[j][0]
        pref = (base_total + d_tw[0] + d_in[0],
                base_ai + d_tw[1] + d_in[1],
                base_proven + d_tw[2] + d_in[2],
                base_score + d_tw[3] + d_in[3])
        net_removed = (len(opt_tw[i][1]) - len(opt_tw[i][2])
                       + len(opt_intl[j][1]) - len(opt_intl[j][2]))
        changed = (len(opt_tw[i][1]) + len(opt_tw[i][2])
                   + len(opt_intl[j][1]) + len(opt_intl[j][2]))
        return (tuple(-value for value in pref), net_removed, changed,
                i, j)

    fail_reasons: dict[str, int] = {}
    heap: list[tuple[tuple, int, int]] = [(_combined_key(0, 0), 0, 0)]
    seen_pairs: set[tuple[int, int]] = {(0, 0)}
    while heap:
        if diag["iterations"] >= max_iterations:
            diag["capped"] = True
            break
        _key, i, j = heapq.heappop(heap)
        diag["iterations"] += 1
        for ni, nj in ((i + 1, j), (i, j + 1)):
            if (ni < len(opt_tw) and nj < len(opt_intl)
                    and (ni, nj) not in seen_pairs):
                seen_pairs.add((ni, nj))
                heapq.heappush(heap, (_combined_key(ni, nj), ni, nj))
        _d_tw, removed_tw, added_tw = opt_tw[i]
        _d_in, removed_intl, added_intl = opt_intl[j]
        removed = removed_tw + removed_intl
        added_refs = (tuple(("taiwan", p) for p in added_tw)
                      + tuple(("international", p) for p in added_intl))
        # 快速預篩：分區則數由描述子直接算（不建候選、不計
        # precheck），明顯不在範圍內的計劃不浪費完整重驗。
        if not (ZONE_STORY_MIN
                <= base_zone_counts["taiwan"] - len(removed_tw)
                + len(added_tw) <= ZONE_STORY_TARGET
                and ZONE_STORY_MIN
                <= base_zone_counts["international"] - len(removed_intl)
                + len(added_intl) <= ZONE_STORY_TARGET):
            continue
        if diag["prechecks"] >= max_precheck:
            diag["capped"] = True
            break
        removed_set = set(removed)
        # 換入配對：同區內，被剔除位置依原索引序、換入稿依備選偏好
        # 序依序配對（|換入| ≤ |剔除|，換入必有位置）。
        replacements: dict[int, dict[str, Any]] = {}
        for zone in ("taiwan", "international"):
            zone_removed = sorted(
                i for i in removed if zone_of_story(stories[i]) == zone)
            zone_added = [spare_by_zone[zone][pos][1]
                          for ref_zone, pos in added_refs
                          if ref_zone == zone]
            for story_index, spare in zip(zone_removed, zone_added):
                replacements[story_index] = spare
        candidate: list[dict[str, Any]] = []
        for index, story in enumerate(stories):
            if index in removed_set:
                if index in replacements:
                    candidate.append(copy.deepcopy(replacements[index]))
                continue
            candidate.append(copy.deepcopy(story))
        for new_index, story in enumerate(candidate, 1):
            story["id"] = f"{today_str}-{new_index}"
        diag["prechecks"] += 1
        try:
            validate_editorial_set(candidate, allow_degraded=False)
        except RuntimeError as exc:
            reason = str(exc)
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        gate_errors = publish_gate(candidate)
        if gate_errors:
            reason = str(gate_errors[0])
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        if sum(1 for s in candidate
               if s.get("sourceId") == "nasa") > MAX_NASA_PER_EDITION:
            reason = "NASA 超過每版最多一則"
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
            continue
        removed_stories = [stories[i] for i in removed]
        added_stories = [spare_by_zone[zone][pos][1]
                         for zone, pos in added_refs]
        # 搜尋空間未被截斷（嫌疑／備選足額）且計劃依偏好序產出，
        # 第一組通過者即全空間最優 → optimalityProven；空間被截
        # 斷時只能宣稱「已試範圍內最優」，不得宣稱全空間最優。
        diag["optimalityProven"] = not (
            diag["truncated"]["suspects"] or diag["truncated"]["spares"])
        diag["searchComplete"] = diag["optimalityProven"]
        diag["failReasons"] = fail_reasons
        print(
            f"INFO: 受約束重新選稿搜尋：共試 {diag['prechecks']} 組"
            f"（計劃 {diag['plans']} 組），勝出組合移除 "
            f"{len(removed_stories)} 則、換入 {len(added_stories)} 則")
        return {"stories": candidate, "removed": removed_stories,
                "added": added_stories}, diag

    diag["failReasons"] = fail_reasons
    diag["searchComplete"] = not (
        diag["capped"] or diag["truncated"]["suspects"]
        or diag["truncated"]["spares"])
    reason_stats = "、".join(
        f"{reason}×{count}"
        for reason, count in sorted(
            fail_reasons.items(), key=lambda item: (-item[1], item[0])))
    if diag["capped"]:
        print(
            f"INFO: 受約束重新選稿搜尋：達搜尋上限（預檢 "
            f"{diag['prechecks']}/{max_precheck} 組、迭代 "
            f"{diag['iterations']}/{max_iterations} 組；計劃 "
            f"{diag['plans']} 組，未試完），無組合通過完整重驗"
            f"（{reason_stats}）")
    else:
        print(
            f"INFO: 受約束重新選稿搜尋：共試 {diag['prechecks']} 組，"
            f"無組合通過完整重驗（{reason_stats}）")
    diag["reasons"] = _reselect_conflict_reasons(
        stories, full_spare_by_zone, original_errors, diag)
    if not diag["searchComplete"]:
        # 誠實標記（S2）：搜尋未完整時，原因清單不得假裝已證明
        # 無解——明示不排除搜尋範圍外有可行組合。
        diag["reasons"].append(
            "搜尋未完成（達上限或截斷），不排除搜尋範圍外有可行組合")
    return None, diag


def _reselect_conflict_reasons(
    stories: list[dict[str, Any]],
    spare_by_zone: dict[str, list[tuple[int, dict[str, Any]]]],
    original_errors: list[str],
    diag: dict[str, Any],
) -> list[str]:
    """無解原因：逐項指出哪幾個硬限制互相打架（定案版設計二・二級）。

    結構化可行性分析：對每條超限，算「理論最大可減少量」＝同區有
    影響證據／不屬該組的合格備選數＋可淨移出而不破每區下限的空間；
    理論上限都不足 → 該限制與則數下限／備選供給直接衝突，寫明數字。
    未證明超額另做類別護欄分析：可安全移出的未證明稿（移出後類別
    數不跌破下限、或有備選能補回該類別）不足額時，寫明是類別下限
    擋住剔除。分析不出結構性衝突時給兜底原因（已試組數＋原始擋版
    原因＋是否達搜尋上限），不假裝知道不存在的衝突。

    輸入契約（S2）：spare_by_zone 必須是「未截斷的完整備選清單」
    ——容量數字（有影響證據備選數、可補回類別）若以截斷後的搜尋
    用池計算會系統性低估容量、高估差距。呼叫端另以 diag 的
    searchComplete／truncated 標記搜尋完整性；本函數只做結構
    分析，不宣稱搜尋層級的無解證明。

    safe_capacity 方向註記（R5 核實）：類別護欄分支的 safe_drops
    是「逐則獨立」檢查（移出該則一則時類別不破下限），多則同時
    移出可能互相踩到（例：兩則各為一類別的次要持有者，單獨移
    都安全、同時移出兩類一起跌破下限），故 safe_capacity 是真
    實容量的「上界估計」——該分支寫出的「仍差 N 則」是差距的
    下界（實際差距可能更大），且 safe_capacity 看似足額時可能
    不出此原因（改由兜底原因交代）。方向是保守的（不會把有解
    說成差很多），但數字不得讀成精確差距。
    """
    from redesign_rules import impact_state, is_unproven_international

    rules = PUBLICATION_RULES
    reasons: list[str] = []
    all_spares = [spare for zone in spare_by_zone
                  for _pos, spare in spare_by_zone[zone]]

    zero_n = count_unproven_international(stories)
    no_relation_cap = rules["max_no_relation"]
    if zero_n > no_relation_cap:
        excess = zero_n - no_relation_cap
        intl_stories = [s for s in stories
                        if zone_of_story(s) == "international"]
        room = len(intl_stories) - rules["zone_story_min"]
        proven_spares = sum(
            1 for _pos, spare in spare_by_zone["international"]
            if impact_state(spare) == "proven")
        capacity = proven_spares + max(room, 0)
        if capacity < excess:
            reasons.append(
                f"國際區未證明與台灣有關 {zero_n} 則超過上限 "
                f"{no_relation_cap} 則，需減少 {excess} 則；合格備選中"
                f"有影響證據的 {proven_spares} 則、國際區可淨移出而不破"
                f"每區下限 {rules['zone_story_min']} 則的空間 "
                f"{max(room, 0)} 則，合計最多減少 {capacity} 則，"
                f"仍差 {excess - capacity} 則")
        else:
            # 數量上夠，但剔除可能被類別下限擋住：逐則檢查可安全
            # 移出的未證明稿（移出後類別不破下限，或有備選補回）。
            spare_categories = {_category_zh(s) for s in all_spares}
            safe_drops = 0
            for story in intl_stories:
                if not is_unproven_international(story):
                    continue
                remaining = {_category_zh(s) for s in stories
                             if s is not story}
                remaining.discard("")
                if (len(remaining) >= rules["min_categories"]
                        or _category_zh(story) in spare_categories):
                    safe_drops += 1
            safe_capacity = proven_spares + min(safe_drops, max(room, 0))
            if safe_capacity < excess:
                reasons.append(
                    f"國際區未證明與台灣有關 {zero_n} 則超過上限 "
                    f"{no_relation_cap} 則，需減少 {excess} 則；有影響證據"
                    f"備選 {proven_spares} 則、可安全移出（移出後類別數"
                    f"不跌破下限 {rules['min_categories']} 類或有備選補回）"
                    f"的未證明稿 {safe_drops} 則，合計最多減少 "
                    f"{safe_capacity} 則，仍差 {excess - safe_capacity} 則"
                    "——剔除被類別下限擋住")

    for zone, label in (("taiwan", "台灣區"), ("international", "國際區")):
        zone_stories = [s for s in stories if zone_of_story(s) == zone]
        room = len(zone_stories) - rules["zone_story_min"]
        zone_spares = [spare for _pos, spare in spare_by_zone[zone]]
        for kind_label, cap, key_of in (
                ("來源", MAX_PER_ZONE_SOURCE,
                 lambda s: str(s.get("sourceId") or "").strip()),
                ("類別", MAX_PER_ZONE_CATEGORY, _category_zh)):
            counts: dict[str, int] = {}
            for story in zone_stories:
                key = key_of(story)
                if key:
                    counts[key] = counts.get(key, 0) + 1
            for name, count in sorted(counts.items()):
                if count <= cap:
                    continue
                excess = count - cap
                alternatives = sum(1 for spare in zone_spares
                                   if key_of(spare) != name)
                capacity = alternatives + max(room, 0)
                if capacity < excess:
                    reasons.append(
                        f"{label}{kind_label}「{name}」{count} 則超過每區"
                        f"上限 {cap} 則，需減少 {excess} 則；同區合格備選"
                        f"中不屬該{kind_label}的 {alternatives} 則、可淨"
                        f"移出空間 {max(room, 0)} 則，合計最多減少 "
                        f"{capacity} 則，仍差 {excess - capacity} 則")

    all_categories = {_category_zh(s) for s in stories + all_spares}
    all_categories.discard("")
    if len(all_categories) < rules["min_categories"]:
        reasons.append(
            f"全部候選（含備選）僅涵蓋 {len(all_categories)} 個類別，"
            f"低於類別下限 {rules['min_categories']} 類，無從組出合規組合")
    all_continents = {str(s.get("continent") or "").strip()
                      for s in stories + all_spares}
    all_continents.discard("")
    if len(all_continents) < rules["min_continents"]:
        reasons.append(
            f"全部候選（含備選）僅涵蓋 {len(all_continents)} 個洲，"
            f"低於洲數下限 {rules['min_continents']} 個，無從組出合規組合")

    if not reasons:
        cap_note = ("（搜尋已達設計上限，未試完所有組合）"
                    if diag.get("capped") else "")
        tail = (f"；原始擋版原因：{'；'.join(original_errors)}"
                if original_errors else "")
        reasons.append(
            f"組合搜尋共試 {diag.get('prechecks', 0)} 組，無一組同時"
            f"通過全部硬限制{cap_note}{tail}")
    return reasons


def supplement_international(
    articles_unused: list[dict[str, Any]],
    *,
    today_str: str,
    want: int,
    target_continents: list[str],
) -> list[dict[str, Any]]:
    """定點補稿（2026-12-29 站主核准修法 2(a)）：換選無解時，用「未用過的
    國際候選」向 Gemini 多打一輪，只要求與台灣有關聯的新稿，補進備選池
    重跑換選。這是從未用候選「選新稿」，不是叫 Gemini 補寫既有稿的欄位
    （站主明令禁止的是後者）。

    ``articles_unused`` 由呼叫端先篩好（未用過的國際候選，必要時已依缺
    洲別鎖定），本函式內不再篩洲別。回傳正規化稿 list（形狀與
    call_model 的 spares 相同），且只保留 taiwanScore ≥1 的稿；模型若
    回 0 分稿，丟棄並在日誌註明丟棄數。任何失敗（無 API key、模型全
    滅、逾時、JSON 壞）只印 WARN、回傳 []，絕不丟例外擋版。
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("WARN: 定點補稿略過：未設定 GEMINI_API_KEY", flush=True)
        return []
    if not articles_unused or want <= 0:
        return []
    try:
        first_model = discover_model_v1beta(api_key)
    except Exception as exc:
        print(f"WARN: 定點補稿略過：模型探索失敗：{exc}", flush=True)
        return []
    models = list(dict.fromkeys([first_model] + DISCOVERED_MODELS))
    source_map = {
        int(article["sourceIndex"]): article
        for article in articles_unused
        if isinstance(article.get("sourceIndex"), int)
    }
    if not source_map:
        return []

    # 回應 schema 只含 stories（欄位與 call_model 的 story schema 相同）；
    # 不設 minItems，空清單是合法回應（沒有符合的候選就回空）。
    impact_schema = {
        "type": "OBJECT",
        "properties": {
            "kind": {"type": "STRING"},
            "zh": {"type": "STRING"},
            "en": {"type": "STRING"},
            "relevant": {"type": "BOOLEAN"},
        },
        "required": ["kind", "zh", "en", "relevant"],
    }
    story_properties = {
        "sourceIndex": {"type": "INTEGER"},
        "sourceId": {"type": "STRING"},
        "zone": {"type": "STRING"},
        "importance": {"type": "INTEGER"},
        "taiwanScore": {"type": "INTEGER"},
        "impact": impact_schema,
        "continent": {"type": "STRING"},
        "country": {"type": "STRING"},
        "category": {"type": "STRING"},
        "title": {"type": "STRING"},
        "summary": {"type": "STRING"},
        "enTitle": {"type": "STRING"},
        "enSummary": {"type": "STRING"},
        "zhContent": {"type": "STRING"},
        "enContent": {"type": "STRING"},
    }
    response_schema = {
        "type": "OBJECT",
        "properties": {
            "stories": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": story_properties,
                    "required": list(story_properties),
                },
            },
        },
        "required": ["stories"],
    }
    continent_rule = (
        f"優先選洲別為 {'、'.join(target_continents)} 的候選。"
        if target_continents else ""
    )
    prompt = {
        "date": today_str,
        "zone": "international",
        "articles": [
            {**article, "derivedZone": "international"}
            for article in articles_unused
        ],
        "instructions": (
            "只可使用提供的 sourceIndex 與其事實，不得自行產生網址、時間、來源或數字。"
            f"本次是定點補稿：只處理國際區，從給定候選中選出最多 {want} 則「與台灣有具體關聯」的新聞。"
            "每則 taiwanScore 必須 ≥1，且 impact 必須寫出具體傳導路徑；符合條件的不足 "
            f"{want} 則就只回傳符合的，一則都不符合就回傳空的 stories 清單，"
            "不要為了湊數選入與台灣無關（0 分）的稿。"
            + continent_rule
            + "sourceId 與 zone 必須原樣複製候選資料的 sourceId 與 derivedZone，不可自行更改。"
            "分類只能七類，不硬湊每類一則，分類必須符合標題：security安全與外交、energy能源與物價、finance金融與貿易、tech科技與供應鏈、climate氣候與災害、health健康與社會、culture文化與生活。category必須填這七個主題代碼之一。同一來源最多2則，同一分類最多3則；NASA最多一則並歸入tech。"
            "continent依新聞實際發生地正確標示，優先遵循 continentHint；只能使用Asia、Europe、Africa、North America、South America、Oceania。"
            "年份、日期數字、版本號、金額、百分比一律用阿拉伯數字（如2027年、1.0版、47%），禁止寫成中文數字（二○二七年、一。零版、百分之四十七）。"
            "用自己的文字撰寫繁體中文與英文標題、摘要與內文，不要逐字複製或逐句翻譯title或description。中文標題盡量全中文，英文縮寫展開為中文名稱。摘要一句話不超過60字；zhContent寫兩段共180到300字；enContent寫90到140個英文單字。每則給importance重要度1到5。"
            "每則 impact 必須完整：kind=direct 或 indirect 時 relevant=true，zh/en 都要寫清對台灣的傳導路徑（影響台灣哪個產業/族群、透過什麼管道、盡量給數字），禁止「將影響全球…」「可作為台灣…參考」「台灣參與空間」等模板推論；寫不出具體路徑的候選不要選。不得省略 impact。zhContent/enContent 只寫新聞事實，不要寫「對於台灣而言」分析段，台灣影響只放在 impact。"
            "每則必須給 taiwanScore「與台灣關係分數」：0＝與台灣無關、1＝間接（同產業或同區域背景）、2＝明顯（影響台灣市場、政策或供應鏈）、3＝直接（直接點名台灣或直接衝擊台灣民生）。分數必須與 impact 一致：kind=none 只能給 0，kind=indirect 給 1 或 2，kind=direct 給 2 或 3；本補稿只收分數 ≥1 的稿，0 分稿會被系統丟棄。分數缺失、超出 0–3 或與 impact 矛盾，該則會被系統逐則退稿。"
            "回傳純JSON（不要加說明文字）：stories[{sourceIndex,sourceId,zone,importance,taiwanScore,impact{kind,zh,en,relevant},continent,country,category,title,summary,enTitle,enSummary,zhContent,enContent}]。不要回傳 hook 或 taiwanImpact 段。"
        ),
    }

    def build_body(schema_enabled: bool) -> bytes:
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
            "temperature": 0.2,
        }
        if schema_enabled:
            generation_config["responseSchema"] = response_schema
        return json.dumps(
            {
                "contents": [{"parts": [{"text": json.dumps(prompt, ensure_ascii=False)}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    api_version = "v1beta"
    schema_enabled = True
    pointer = 0
    attempts = 0
    parsed_stories: list[Any] | None = None
    last_detail = ""
    while attempts < 3 and pointer < len(models):
        current_model = models[pointer]
        endpoint = f"{GEMINI_BASE_URL}/{api_version}/models/{current_model}:generateContent"
        request = urllib.request.Request(
            endpoint,
            data=build_body(schema_enabled),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": api_key,
            },
        )
        attempts += 1
        try:
            GEMINI_STATS["calls"] += 1
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
            response_text = payload["candidates"][0]["content"]["parts"][0]["text"]
            parsed = extract_json_object(response_text)
            stories_value = parsed.get("stories")
            if not isinstance(stories_value, list):
                raise ValueError("stories 不是清單")
            parsed_stories = stories_value
            print(
                f"INFO: 定點補稿：模型 {current_model} 第 {attempts} 次嘗試"
                f"回傳 {len(stories_value)} 則",
                flush=True,
            )
            break
        except urllib.error.HTTPError as exc:
            try:
                last_detail = _read_http_error_detail(exc)
            except Exception:
                last_detail = repr(exc)
            if exc.code in (429, 503):
                GEMINI_STATS[str(exc.code)] += 1
            if exc.code == 400 and schema_enabled:
                # 比照 call_model：模型不支援結構化輸出時，關閉
                # responseSchema 重試同一個模型（計入嘗試次數）。
                schema_enabled = False
                print(
                    f"WARN: 定點補稿：模型 {current_model} 不支援結構化輸出"
                    "（HTTP 400），關閉 responseSchema 後重試同模型",
                    flush=True,
                )
                continue
            print(
                f"WARN: 定點補稿：模型 {current_model} 失敗"
                f"（HTTP {exc.code}/{classify_http_error(exc.code)}），換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
        except Exception as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            last_detail = repr(exc)
            print(
                f"WARN: 定點補稿：模型 {current_model} 回應無法使用"
                f"（第 {attempts} 次嘗試）：{exc}，換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
    if parsed_stories is None:
        print(
            f"WARN: 定點補稿失敗：{attempts} 次嘗試皆未取得可用回應"
            f"（最後狀態：{last_detail}），本版不補稿",
            flush=True,
        )
        return []

    normalized_stories: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    dropped_zero = 0
    for item in parsed_stories:
        if not isinstance(item, dict):
            continue
        source_index = item.get("sourceIndex")
        if isinstance(source_index, bool) or not isinstance(source_index, int):
            continue
        src = source_map.get(source_index)
        if not src or source_index in seen_indices:
            continue
        normalized = _normalized_model_story(item, src, "international")
        if normalized is None:
            continue
        seen_indices.add(source_index)
        if (taiwan_relation_score(normalized) or 0) < 1:
            dropped_zero += 1
            continue
        normalized_stories.append(normalized)
    print(
        f"INFO: 定點補稿明細：正規化後分數 ≥1 共 {len(normalized_stories)} 則、"
        f"丟棄 0 分稿 {dropped_zero} 則",
        flush=True,
    )
    return normalized_stories


EARLY_SKIPPED_CHECKS = (
    "歷史去重對帳（選稿／enrich 階段處理，早驗不重跑）",
    "enrich 後全量複核（終驗以同一套驗證全量重跑）",
    "發布前建置檢查（build_site／check_build）",
)


def early_composition_check(
    enriched_stories: list[dict[str, Any]],
    spare_enriched: list[dict[str, Any]],
    *,
    today_str: str,
) -> dict[str, Any]:
    """寫稿後早驗（2026-12-29 站主核准案 A＋v2 修訂；零新增 Gemini 呼叫）。

    在主稿 enrich 完成、終驗之前先跑兩種檢查，全部沿用終驗同一套
    邏輯與同一組門檻（早驗不得嚴於終驗，v2 約束）：

    1. 逐則證據檢查：國際主稿逐則跑 redesign_rules 的
       impact_has_concrete_path（與 publish_gate 共用同一份實作）；
       路徑空話者剔除（回傳 held，呼叫端存進暫存區：原因碼
       early_evidence_hollow、類別 evidence_hollow），不進版面。
    2. 整批配比檢查：對剔除後的稿組跑本尊驗證 trio——
       validate_editorial_set＋publish_gate＋NASA 每版最多一則。
       未證明則數上限兩道門檻共用 2（2027-01-01 地基步統一，
       舊制 validate 3／publish_gate 2 雙制已廢止）：3 則未證明
       會被兩道門檻擋下判定組不起來。組不起來回傳
       composition_errors，呼叫端在早驗點就啟動既有救援鏈。

    檢查分工（v2 分工表）：本階段只跑資料已齊的檢查——分數、路徑
    具體性、洲別、類別、來源計數；未跑的檢查列在 skipped_checks，
    由呼叫端寫進日誌，不默默略過；缺欄位不當不合格（本函式只讀
    enrich 後的發布格式欄位，缺 impact 的稿在 enrich 階段已被
    _impact_is_valid 擋下，不會進到這裡）。

    本函式不寫檔、不呼叫 Gemini、不修改輸入；處置（存暫存、啟動
    救援、採用稿組）由 main() 依回傳值執行。today_str 目前僅供
    簽名與呼叫端語意一致（檢查本身不依日期分支）。
    """
    from redesign_rules import publish_gate

    kept: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    checked = 0
    for story in enriched_stories:
        if (zone_of_story(story) == "international"
                and not story.get("degraded")):
            checked += 1
            if not shared_impact_has_concrete_path(story):
                held.append(story)
                continue
        kept.append(story)
    composition_errors: list[str] = []
    try:
        validate_editorial_set(kept, allow_degraded=False)
    except RuntimeError as exc:
        composition_errors.append(str(exc))
    try:
        composition_errors.extend(publish_gate(kept))
    except Exception as exc:  # pragma: no cover
        composition_errors.append(f"發布門檻檢查失敗：{exc}")
    if sum(1 for s in kept if s.get("sourceId") == "nasa") > MAX_NASA_PER_EDITION:
        composition_errors.append("NASA 超過每版最多一則")
    return {
        "kept": kept,
        "held": held,
        "checked": checked,
        "evidence_failed": len(held),
        "composition_errors": composition_errors,
        "spares_available": sum(
            1 for s in spare_enriched
            if zone_of_story(s) == "international"
            and (taiwan_relation_score(s) or 0) >= 1),
        "skipped_checks": list(EARLY_SKIPPED_CHECKS),
    }


# ------------------------------------------------------------------
# 英文欄位修補（2026-12-29 站主核准定版修法）
#
# 缺陷（2026-12-29 18:00 版 run #117 實證）：enrich 對英文標題的
# fallback 不對稱——enTitle 缺失時用來源標題補，但「有值卻是中文」
# 時原樣穿過（enSummary／enContent 都有中文偵測後備援，enTitle
# 沒有）；寫稿正規化只查非空、不查語言；publish_gate 只查
# content.en 混中文，不查 title.en／summary.en 的語言。一格壞
# 欄位沒有任何修補路徑，只能靠重寫整則碰運氣或整版陪葬。
#
# 修法（集思廣益：Claude＋Gemini 兩輪查證後定版，站主核准）：
# 放在救援鏈之後、終驗之前，對最終組版逐則跑與門檻同一套判準
# 的語言檢查；缺陷欄位用「每版最多一次」的批次呼叫定向修補
# （以已定稿中文欄位為錨，只回傳被點名的英文字段，不新增事實）；
# 修不好才走確定性備援（來源原文英文標題，僅限標題欄）；再不行
# 只捨棄該則，其餘照常組版終驗。門檻不放寬、寫稿重試不加次數。
# 組版已低於每區下限時整段短路（修補救不了則數，不白花呼叫）；
# 缺陷超過 3 則視為系統性異常，不呼叫、只走確定性路徑並在
# 日誌留警示。站主先前否決的是「叫 Gemini 重寫既有稿的 impact
# 欄位」；本修補只把已定稿的中文欄位譯寫成英文，性質不同，
# 經站主 2026-12-29 明確核准（含批次呼叫版）。
# ------------------------------------------------------------------

EN_REPAIR_SYSTEMIC_LIMIT = 3
_EN_REPAIR_FIELDS = (
    ("title", "enTitle"),
    ("summary", "enSummary"),
    ("content", "enContent"),
)


def _english_field_defect(value: object) -> str | None:
    """英文欄位缺陷判準（與 publish_gate／enrich 既有檢查同一套）。

    回傳原因碼：empty（空白）、chinese（整段中文，_is_zh_text）、
    mixed（含中文字元；publish_gate 對 content.en 的判準）、
    no_english（沒有 ≥2 字母的英文單字；publish_gate 對中文標題
    混英文用的同一詞彙門檻）；合格回傳 None。
    """
    text = str(value or "")
    if not text.strip():
        return "empty"
    if _is_zh_text(text):
        return "chinese"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "mixed"
    if not re.search(r"[A-Za-z]{2,}", text):
        return "no_english"
    return None


def _numeral_tokens(text: str) -> list[tuple[float, bool]]:
    """抽阿拉伯數字（附中文單位／英文量級詞的換算標記）。

    回傳 (數值, 是否經單位換算或百分比)。中文欄位依站規用阿拉伯
    數字；「45.8萬」這類寫法的數值是 45.8，英文譯寫必須寫成
    458,000 等值數字，故比對前先換算；英文的 thousand／million／
    billion／trillion 後綴同理。
    """
    text = str(text or "")
    tokens: list[tuple[float, bool]] = []
    for match in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        raw = match.group(0).replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        tail = text[match.end():match.end() + 10]
        scaled = False
        first = tail[:1]
        if first == "萬":
            value *= 10_000
            scaled = True
        elif first == "億":
            value *= 100_000_000
            scaled = True
        elif first == "兆":
            value *= 1_000_000_000_000
            scaled = True
        elif first in ("%", "％"):
            scaled = True
        else:
            word = re.match(r"\s*(thousand|million|billion|trillion)\b",
                            tail, re.I)
            if word:
                value *= {
                    "thousand": 1_000,
                    "million": 1_000_000,
                    "billion": 1_000_000_000,
                    "trillion": 1_000_000_000_000,
                }[word.group(1).lower()]
                scaled = True
        tokens.append((value, scaled))
    return tokens


def _numerals_match(zh_text: str, en_text: str) -> bool:
    """修補後英文字段的數字必須與中文原文對得上（防譯寫竄改數字）。

    只核對「夠大或帶單位」的數字（≥100、萬／億／兆換算、百分比）：
    小數字英文常拼字（three）或轉成序數／季度寫法，硬核對會誤殺；
    大數字與百分比在英文寫作幾乎必用阿拉伯數字，對不上就是譯寫
    出了問題。換算值容許 1% 誤差（約數寫法），原值須完全相等。
    """
    en_values = [v for v, _s in _numeral_tokens(en_text)]
    for value, scaled in _numeral_tokens(zh_text):
        if not scaled and value < 100:
            continue
        if scaled:
            if any(abs(ev - value) <= max(1.0, value * 0.01)
                   for ev in en_values):
                continue
            return False
        if not any(ev == value for ev in en_values):
            return False
    return True


def _source_title_fallback(
    raw_title: object, source_en_name: object,
) -> str | None:
    """來源原文英文標題備援（僅標題欄）：去掉結尾網站名後綴後，
    仍須通過同一套英文欄位判準才採用；不合格回傳 None。"""
    title = str(raw_title or "").strip()
    if not title:
        return None
    name = str(source_en_name or "").strip().lower()
    for sep in (" | ", " - ", " – ", " — "):
        if sep in title:
            head, _sep, tail = title.rpartition(sep)
            tail_clean = tail.strip().lower()
            if tail_clean and name and (tail_clean in name or name in tail_clean):
                title = head.strip()
            break
    if title and _english_field_defect(title) is None:
        return title
    return None


def _call_english_field_repair(
    defective: list[dict[str, Any]], today_str: str,
) -> tuple[dict[str, dict[str, str]], int]:
    """批次定向修補：一次呼叫修全部缺陷欄位（每版最多呼叫一次）。

    defective 每項：{id, fields:[模型欄位名], zhTitle, zhSummary,
    zhContent}。回傳 ({id: {欄位名: 修補值}}, 實際 HTTP 嘗試次數)。
    任何失敗（無金鑰、模型全滅、JSON 壞）只印 WARN、回傳空 dict，
    絕不丟例外擋版（呼叫端走確定性備援／捨棄）。呼叫計入
    GEMINI_STATS，與定點補稿同一套模型輪替與計數方式。
    """
    if not defective:
        return {}, 0
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("WARN: 英文欄位修補略過：未設定 GEMINI_API_KEY", flush=True)
        return {}, 0
    try:
        first_model = discover_model_v1beta(api_key)
    except Exception as exc:
        print(f"WARN: 英文欄位修補略過：模型探索失敗：{exc}", flush=True)
        return {}, 0
    models = list(dict.fromkeys([first_model] + DISCOVERED_MODELS))
    repair_properties = {
        "id": {"type": "STRING"},
        "enTitle": {"type": "STRING"},
        "enSummary": {"type": "STRING"},
        "enContent": {"type": "STRING"},
    }
    response_schema = {
        "type": "OBJECT",
        "properties": {
            "repairs": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": repair_properties,
                    "required": ["id"],
                },
            },
        },
        "required": ["repairs"],
    }
    prompt = {
        "date": today_str,
        "task": "english_field_repair",
        "items": defective,
        "instructions": (
            "這是英文字段定向修補：輸入每則新聞已定稿的中文標題（zhTitle）、"
            "中文摘要（zhSummary）、中文內文（zhContent）與需要修補的英文字段"
            "清單（fields）。只根據中文原文，把被點名的英文字段譯寫成正確英文"
            "（enTitle＝英文標題、enSummary＝英文摘要、enContent＝英文內文），"
            "事實與數字只能來自中文原文，不得新增中文原文沒有的事實、數字或"
            "說法；數字一律用阿拉伯數字，金額、百分比、年份與中文原文逐一對應"
            "（中文寫「45.8萬」時英文寫完整數字 458,000）。只回傳被點名的欄位，"
            "不要回傳未被點名的欄位，不要更動任何中文欄位。enContent 寫 90 到 "
            "140 個英文單字。回傳純 JSON（不要加說明文字）："
            "repairs[{id, enTitle?, enSummary?, enContent?}]，id 原樣複製輸入的 id。"
        ),
    }

    def build_body(schema_enabled: bool) -> bytes:
        generation_config: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
            "temperature": 0.2,
        }
        if schema_enabled:
            generation_config["responseSchema"] = response_schema
        return json.dumps(
            {
                "contents": [{"parts": [{"text": json.dumps(prompt, ensure_ascii=False)}]}],
                "generationConfig": generation_config,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    api_version = "v1beta"
    schema_enabled = True
    pointer = 0
    attempts = 0
    parsed_repairs: list[Any] | None = None
    last_detail = ""
    while attempts < 3 and pointer < len(models):
        current_model = models[pointer]
        endpoint = f"{GEMINI_BASE_URL}/{api_version}/models/{current_model}:generateContent"
        request = urllib.request.Request(
            endpoint,
            data=build_body(schema_enabled),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": api_key,
            },
        )
        attempts += 1
        try:
            GEMINI_STATS["calls"] += 1
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
            response_text = payload["candidates"][0]["content"]["parts"][0]["text"]
            parsed = extract_json_object(response_text)
            repairs_value = parsed.get("repairs")
            if not isinstance(repairs_value, list):
                raise ValueError("repairs 不是清單")
            parsed_repairs = repairs_value
            print(
                f"INFO: 英文欄位修補：模型 {current_model} 第 {attempts} 次嘗試"
                f"回傳 {len(repairs_value)} 則修補",
                flush=True,
            )
            break
        except urllib.error.HTTPError as exc:
            try:
                last_detail = _read_http_error_detail(exc)
            except Exception:
                last_detail = repr(exc)
            if exc.code in (429, 503):
                GEMINI_STATS[str(exc.code)] += 1
            if exc.code == 400 and schema_enabled:
                # 比照定點補稿：模型不支援結構化輸出時，關閉
                # responseSchema 重試同一個模型（計入嘗試次數）。
                schema_enabled = False
                print(
                    f"WARN: 英文欄位修補：模型 {current_model} 不支援結構化輸出"
                    "（HTTP 400），關閉 responseSchema 後重試同模型",
                    flush=True,
                )
                continue
            print(
                f"WARN: 英文欄位修補：模型 {current_model} 失敗"
                f"（HTTP {exc.code}/{classify_http_error(exc.code)}），換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
        except Exception as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            last_detail = repr(exc)
            print(
                f"WARN: 英文欄位修補：模型 {current_model} 回應無法使用"
                f"（第 {attempts} 次嘗試）：{exc}，換下一個模型",
                flush=True,
            )
            pointer += 1
            continue
    if parsed_repairs is None:
        print(
            f"WARN: 英文欄位修補失敗：{attempts} 次嘗試皆未取得可用回應"
            f"（最後狀態：{last_detail}），走確定性備援／捨棄",
            flush=True,
        )
        return {}, attempts
    repairs: dict[str, dict[str, str]] = {}
    for entry in parsed_repairs:
        if not isinstance(entry, dict):
            continue
        rid = str(entry.get("id") or "").strip()
        if not rid:
            continue
        fields = {
            key: str(entry[key])
            for key in ("enTitle", "enSummary", "enContent")
            if isinstance(entry.get(key), str) and entry[key].strip()
        }
        if fields:
            repairs[rid] = fields
    return repairs, attempts


def repair_english_fields(
    stories: list[dict[str, Any]],
    source_titles: dict[int, str],
    *,
    today_str: str,
    allow_model_call: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """英文欄位修補主函式（救援鏈之後、終驗之前；設計註解見上方）。

    source_titles：sourceIndex → 來源原文標題（標題備援用）。
    allow_model_call=False 時只走確定性路徑（終驗救援換入備選稿的
    二次修補用：同一版的批次呼叫額度已在第一次修補用掉，不再加
    呼叫）。回傳 (稿組, stats)；輸入不被修改（有變更時回傳深拷貝）。
    stats：checked/defective/repaired/fallback/dropped/model_calls/
    systemic/skipped。統計行格式與早驗統計同家族，但行首標記獨立
    （欄位修補統計）——「早驗統計每版恰一行」是既有日誌彙整不變量。
    """
    stats: dict[str, Any] = {
        "checked": len(stories), "defective": 0, "repaired": 0,
        "fallback": 0, "dropped": 0, "model_calls": 0,
        "systemic": False, "skipped": "",
    }
    # 組版可行性短路：任一區已低於下限，修補救不了則數（捨棄只會
    # 更少），整段跳過、不呼叫、不動稿，原樣交回既有路徑處理。
    tw_n = sum(1 for s in stories if zone_of_story(s) == "taiwan")
    intl_n = len(stories) - tw_n
    if tw_n < ZONE_STORY_MIN or intl_n < ZONE_STORY_MIN:
        stats["skipped"] = "below_floor"
        print(
            f"INFO: 欄位修補統計：組版已低於每區下限"
            f"（台灣 {tw_n}／國際 {intl_n}），修補短路跳過",
            flush=True)
        return stories, stats
    # 逐則逐欄掃描（只看發布清單；備選稿不在這裡處理——備選被換入
    # 後由呼叫端以 allow_model_call=False 再跑一次確定性修補）。
    defects: dict[str, dict[str, str]] = {}
    for story in stories:
        sid_key = str(story.get("id") or "")
        if not sid_key:
            continue
        found: dict[str, str] = {}
        for field_key, _model_key in _EN_REPAIR_FIELDS:
            section = story.get(field_key)
            value = section.get("en") if isinstance(section, dict) else ""
            reason = _english_field_defect(value)
            if reason is not None:
                found[field_key] = reason
        if found:
            defects[sid_key] = found
    stats["defective"] = len(defects)
    if not defects:
        print(
            f"INFO: 欄位修補統計：檢查 {len(stories)} 則、"
            "缺陷 0 則、未呼叫",
            flush=True)
        return stories, stats
    detail_bits: list[str] = []
    for story in stories:
        sid_key = str(story.get("id") or "")
        if sid_key not in defects:
            continue
        for field_key, reason in defects[sid_key].items():
            bit = f"{sid_key}/{field_key}:{reason}"
            if field_key == "title":
                bit += f"（{str((story.get('title') or {}).get('en') or '')[:40]}）"
            detail_bits.append(bit)
    systemic = len(defects) > EN_REPAIR_SYSTEMIC_LIMIT
    stats["systemic"] = systemic
    repairs: dict[str, dict[str, str]] = {}
    if systemic:
        print(
            f"WARN: 英文欄位缺陷 {len(defects)} 則超過系統性異常門檻 "
            f"{EN_REPAIR_SYSTEMIC_LIMIT} 則：不呼叫 Gemini，只走確定性"
            "備援／捨棄（缺陷明細：" + "、".join(detail_bits) + "）",
            flush=True)
    elif allow_model_call:
        by_id = {str(s.get("id") or ""): s for s in stories}
        call_items: list[dict[str, Any]] = []
        for sid_key, found in defects.items():
            story = by_id[sid_key]
            call_items.append({
                "id": sid_key,
                "fields": [
                    model_key for field_key, model_key in _EN_REPAIR_FIELDS
                    if field_key in found
                ],
                "zhTitle": str((story.get("title") or {}).get("zh") or ""),
                "zhSummary": str((story.get("summary") or {}).get("zh") or ""),
                "zhContent": str((story.get("content") or {}).get("zh") or ""),
            })
        repairs, stats["model_calls"] = _call_english_field_repair(
            call_items, today_str)
    work = copy.deepcopy(stories)
    kept: list[dict[str, Any]] = []
    for story in work:
        sid_key = str(story.get("id") or "")
        found = defects.get(sid_key)
        if not found:
            kept.append(story)
            continue
        changed = False
        used_fallback = False
        for field_key, model_key in _EN_REPAIR_FIELDS:
            if field_key not in found:
                continue
            section = story.get(field_key)
            if not isinstance(section, dict):
                continue
            candidate = repairs.get(sid_key, {}).get(model_key)
            zh_anchor = str(section.get("zh") or "")
            if (candidate
                    and _english_field_defect(candidate) is None
                    and _numerals_match(zh_anchor, candidate)):
                section["en"] = candidate.strip()
                changed = True
                continue
            if field_key == "title":
                source = story.get("source")
                en_name = source.get("en") if isinstance(source, dict) else ""
                fb = _source_title_fallback(
                    source_titles.get(story.get("sourceIndex")), en_name)
                if fb is not None:
                    section["en"] = fb
                    changed = True
                    used_fallback = True
        still_bad = any(
            _english_field_defect(
                (story.get(fk) or {}).get("en")
                if isinstance(story.get(fk), dict) else "")
            is not None
            for fk in found
        )
        if still_bad:
            stats["dropped"] += 1
            print(
                f"WARN: 英文欄位修補：{sid_key} 修補後仍不合格，捨棄該則"
                f"（缺陷：{found}）",
                flush=True)
            continue
        if used_fallback:
            stats["fallback"] += 1
        elif changed:
            stats["repaired"] += 1
        kept.append(story)
    print(
        f"INFO: 欄位修補統計：檢查 {stats['checked']} 則、"
        f"缺陷 {stats['defective']} 則（{'、'.join(detail_bits)}）、"
        f"批次修補 {stats['repaired']} 則、來源備援 {stats['fallback']} 則、"
        f"捨棄 {stats['dropped']} 則、呼叫 {stats['model_calls']} 次",
        flush=True)
    return kept, stats


def _attempt_rescue(
    current_stories: list[dict[str, Any]],
    spare_enriched: list[dict[str, Any]],
    holding_pool: list[dict[str, Any]],
    *,
    articles: list[dict[str, Any]],
    enrich_articles: list[dict[str, Any]],
    used_indices: set[int],
    spare_used_indices: set[int],
    today_str: str,
    now: dt.datetime,
    validation_error: str,
    supplement_attempted: bool,
    path_label: str,
    elimination_stage: str = "validation",
) -> tuple[dict[str, Any] | None, bool, list[dict[str, Any]]]:
    """既有救援鏈（換選 → 定點補稿 → 再換選），早驗與終驗共用。

    2026-12-29 早驗案 A 起自 main() 終驗擋下分支抽出，邏輯與印字
    逐字不變（僅 path_label 依觸發點不同）。supplement_attempted
    由呼叫端持有、經回傳值更新：早驗與終驗共用同一旗標，保證
    整版定點補稿最多一次。回傳 (outcome, supplement_attempted,
    spare_pool)：outcome 成功時為 {stories, stock_used_ids,
    reselect_record}、失敗為 None；spare_pool 為（含補稿新增稿的）
    完整備選池，供呼叫端算備稿餘裕。
    """
    spare_pool = spare_enriched + holding_pool
    result = reselect_for_impact(
        current_stories, spare_pool, today_str=today_str)
    if result is None and not supplement_attempted:
        # 定點補稿（2026-12-29 站主核准修法 2(a)）：換選無解
        # （備選池＋暫存撈回都湊不出有台灣關聯的稿）時，用未用
        # 過的國際候選向 Gemini 定點補一輪新稿，補進備選池重
        # 跑一次換選。每版最多補一次；補的是「從未用候選選新
        # 稿」，不是叫 Gemini 補寫既有稿的欄位。
        supplement_attempted = True
        zero_now = sum(
            1 for s in current_stories
            if zone_of_story(s) == "international"
            and taiwan_relation_score(s) == 0)
        want = min(zero_now - PUBLISH_GATE_MAX_NO_RELATION + 1, 3)
        used_idx = set(used_indices) | set(spare_used_indices) | {
            s["sourceIndex"] for s in holding_pool
            if isinstance(s.get("sourceIndex"), int)}
        unused_intl = [
            a for a in articles
            if _derived_zone(a) == "international"
            and isinstance(a.get("sourceIndex"), int)
            and a["sourceIndex"] not in used_idx
        ]
        covered_continents: set[str] = set()
        for s in current_stories + spare_enriched + holding_pool:
            if (zone_of_story(s) == "taiwan"
                    or (taiwan_relation_score(s) or 0) >= 1):
                _continent = str(s.get("continent") or "").strip()
                if _continent:
                    covered_continents.add(_continent)
        target_continents: list[str] = []
        supplement_candidates = unused_intl
        skip_reason = ""
        if want < 1:
            skip_reason = "0 分未超標，不需補稿"
        elif not unused_intl:
            skip_reason = "未用過的國際候選為空"
        elif len(covered_continents) < 3:
            unused_continents = {
                str(a.get("continentHint") or "").strip()
                for a in unused_intl}
            target_continents = [
                c for c in ("Asia", "Europe", "Africa",
                            "North America", "South America",
                            "Oceania")
                if c not in covered_continents
                and c in unused_continents]
            if not target_continents:
                skip_reason = "缺洲別在未用候選中一則都沒有"
            else:
                supplement_candidates = [
                    a for a in unused_intl
                    if str(a.get("continentHint") or "").strip()
                    in target_continents]
        if skip_reason:
            print(f"INFO: 定點補稿略過：{skip_reason}", flush=True)
        else:
            new_items = supplement_international(
                supplement_candidates, today_str=today_str,
                want=want, target_continents=target_continents)
            kept_ge1 = sum(
                1 for s in new_items
                if (taiwan_relation_score(s) or 0) >= 1)
            if new_items:
                extra_enriched, _extra_used_indices = enrich_stories(
                    new_items, enrich_articles, today_str, now)
                if extra_enriched:
                    spare_enriched = spare_enriched + extra_enriched
                    spare_pool = spare_enriched + holding_pool
                    result = reselect_for_impact(
                        current_stories, spare_pool, today_str=today_str)
            print(
                f"INFO: 定點補稿：未用候選 {len(unused_intl)} 則、"
                f"鎖定洲別 {'、'.join(target_continents) if target_continents else '不限洲別'}、"
                f"送補 {len(supplement_candidates)} 則、"
                f"補稿回傳 {len(new_items)} 則（分數 ≥1 共 {kept_ge1} 則）、"
                f"重跑換選{'救回' if result is not None else '仍擋下'}",
                flush=True)
    if result is not None:
        candidate_set, swapped_out, swapped_in = result
        candidate_set, candidate_stock_ids = stockpile.trim_stock_stories(
            candidate_set, zone_of_story, ZONE_STORY_MIN,
            MAX_PER_ZONE_SOURCE, MAX_PER_ZONE_CATEGORY)
        try:
            validate_editorial_set(candidate_set, allow_degraded=False)
            from redesign_rules import publish_gate as _rescue_gate
            _rescue_errors = _rescue_gate(candidate_set)
            if _rescue_errors:
                raise RuntimeError("；".join(_rescue_errors))
            if sum(1 for s in candidate_set
                   if s.get("sourceId") == "nasa") > MAX_NASA_PER_EDITION:
                raise RuntimeError("NASA 超過每版最多一則")
        except RuntimeError as exc:
            print(f"INFO: 換選後仍未通過完整驗證：{exc}")
        else:
            # 配比代碼決策點直給（Phase B 接線）：換出稿是因國際區
            # 0 分（無台灣影響）超額被換選淘汰，決策當下即定碼
            # ZERO_OVER，不再靠事後重判。淘汰條目隨 outcome 回傳，
            # 由呼叫端收進出刊紀錄（本函式無 ctx）。
            save_to_holding(
                swapped_out,
                reason=f"換選落選：國際區 0 分過多（原擋版原因：{validation_error}）",
                reason_code="ZERO_OVER",
                today_str=today_str,
                slot=edition_ops.slot_for_hour(now.hour), now=now)
            try:
                swapped_out_entries = [
                    _elimination_entry(s, elimination_stage, "ZERO_OVER")
                    for s in swapped_out]
            except Exception as exc:  # 紀錄接線不擋救援主路徑
                print(
                    f"WARN: 換選淘汰紀錄接線失敗"
                    f"（不影響出刊流程）：{exc}", flush=True)
                swapped_out_entries = []
            print(
                f"INFO: 換選成功：換出 {len(swapped_out)} 則 0 分國際稿"
                f"（換入 {len(swapped_in)} 則有台灣關係稿、"
                f"純移出 {len(swapped_out) - len(swapped_in)} 則）"
                "（未新增 Gemini 呼叫），本版照常出刊")
            print(f"INFO: 本版路徑：{path_label} → 換選 → 完整驗證通過 → 出刊")
            return ({
                "stories": candidate_set,
                "stock_used_ids": candidate_stock_ids,
                "swapped_out_entries": swapped_out_entries,
                "reselect_record": {
                    "swappedOut": [str(s.get("sourceId") or "") for s in swapped_out],
                    "swappedIn": [str(s.get("sourceId") or "") for s in swapped_in],
                },
            }, supplement_attempted, spare_pool)
    return None, supplement_attempted, spare_pool


def _gate_story_indices(errors: list[str]) -> list[int]:
    """從 publish_gate 錯誤清單抽出「第N則」逐則錯誤點名的索引（0 起）。

    全版性錯誤（則數、0 分超額、來源／類別集中度）不點名單一稿件，
    不在此列：那種錯誤剔除單則未必能解，照原路徑處理。
    """
    indices: list[int] = []
    for error in errors:
        match = re.match(r"第(\d+)則", str(error))
        if match:
            idx = int(match.group(1)) - 1
            if idx not in indices:
                indices.append(idx)
    return indices


def _try_drop_defective(
    stories: list[dict[str, Any]], gate_errors: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]] | None:
    """剔除降量（2026-12-30 站主核准 E 案）：救援鏈全失敗後的最後
    安全網。把 publish_gate 逐則點名的缺陷稿剔除，重跑完整終驗
    （validate_editorial_set＋publish_gate，門檻一條不放寬），全過
    才回傳 (保留稿, 剔除稿, 剔除原因清單)；仍有任何錯誤回傳 None，
    呼叫端照原路徑存暫存、保留上一版。

    最多 3 輪：每輪至少剔一則、稿數嚴格遞減，不會無限迴圈（剔除
    後錯誤編號位移，新一輪以新錯誤清單重新點名）。零 Gemini 呼叫、
    不改入選稿內容。2026-12-30 run #9 事故定版修法：單則中文標題
    缺陷沒有任何修補／換選出口、拖垮整版——本函式就是那個出口，
    但只負責「拿掉」，不負責「修好」。
    """
    current = list(stories)
    dropped: list[dict[str, Any]] = []
    reasons: list[str] = []
    errors = list(gate_errors)
    for _round in range(3):
        indices = [i for i in _gate_story_indices(errors)
                   if 0 <= i < len(current)]
        if not indices:
            return None
        reasons.extend(
            error for error in errors
            if any(str(error).startswith(f"第{i + 1}則") for i in indices))
        dropped.extend(current[i] for i in indices)
        drop_set = set(indices)
        current = [s for j, s in enumerate(current) if j not in drop_set]
        if not current:
            return None
        try:
            validate_editorial_set(current, allow_degraded=False)
        except RuntimeError:
            return None
        from redesign_rules import publish_gate as _gate_check

        errors = _gate_check(current)
        if not errors:
            return current, dropped, reasons
    return None


def _elimination_entry(story: dict[str, Any], stage: str,
                       reason_code: str) -> dict[str, Any]:
    """出刊紀錄的單則淘汰條目：哪一則、哪一關、什麼原因碼。"""
    title = story.get("title") if isinstance(story.get("title"), dict) else {}
    return {
        "storyId": str(story.get("id") or ""),
        "sourceId": str(story.get("sourceId") or ""),
        "titleZh": str(title.get("zh") or ""),
        "stage": stage,
        "reasonCode": reason_code,
    }


def _extend_eliminations(ctx: dict[str, Any], entries: Any) -> None:
    """把淘汰條目收進本版紀錄的例外隔離（外評 Claude P1）：紀錄
    接線是旁路，_elimination_entry／_gate_defect_code 等紀錄相關
    呼叫出任何例外都只印 WARN、不得穿透主流程（比照
    save_to_holding 的隔離模式）——紀錄壞掉不能倒出刊。"""
    try:
        ctx["eliminations"].extend(entries)
    except Exception as exc:
        print(f"WARN: 淘汰紀錄接線失敗（不影響出刊流程）：{exc}",
              flush=True)


def _gate_defect_code(story: dict[str, Any]) -> str:
    """以 publish_gate 同一套確定性判準判定單則缺陷碼（剔除降量用）。

    定位（Phase B 核對結論）：本函式是 fallback——配比類決策點
    已改為在原決策處直接帶碼（CAT_OVER／SRC_OVER／ZERO_OVER，
    見 _composition_block_code 與換選存入點）；只有剔除降量這種
    「gate 只給全版錯誤、沒有逐則結構化原因」的出口，才用本
    函式事後重判單則缺陷碼。重判與真實原因可能有落差，統計解讀
    時須把本路徑產生的碼與決策點直給的碼分開看。

    不讀自由文字：逐項重跑 gate 對單則的檢查（網址、中文標題
    拉丁字串、英文欄位混中文、類別、impact 有效性），依
    REASON_CODE_PRIORITY 取最高者；都查不出回 OTHER。
    """
    codes: list[str] = []
    url = str(story.get("url")
              or (story.get("source") or {}).get("url") or "")
    if not url.startswith("https://"):
        codes.append("LINK_DEAD")
    from redesign_rules import CATEGORIES, zh_title_latin_run

    title = story.get("title") if isinstance(story.get("title"), dict) else {}
    if zh_title_latin_run(title.get("zh")):
        codes.append("ZH_FIELD")
    content = story.get("content") if isinstance(
        story.get("content"), dict) else {}
    if re.search(r"[\u4e00-\u9fff]", str(content.get("en") or "")):
        codes.append("EN_FIELD")  # 英文欄位混中文字元
    category = story.get("category") if isinstance(
        story.get("category"), dict) else {}
    if str(category.get("zh") or "") not in CATEGORIES:
        codes.append("CAT_MISMATCH")
    if not _impact_is_valid(story.get("impact"), zone_of_story(story)):
        codes.append("EVIDENCE")
    return pick_reason_code(codes) or "OTHER"


# 配比擋版的錯誤原文標記 → 單則淘汰代碼（與 redesign_rules 的
# publish_gate／zone_concentration_errors 原文對齊；原文若改版，
# 這裡要跟著改，tests/test_edition_records 有對照測試）。
_COMPOSITION_CODE_MARKERS = (
    ("分類集中度過高", "CAT_OVER"),
    ("來源集中度過高", "SRC_OVER"),
    ("未證明與台灣有關", "ZERO_OVER"),
)


def _composition_block_code(validation_error: Any,
                            gate_errors: Any = ()) -> str | None:
    """整版被配比擋下時，依擋版錯誤原文判定配比代碼（決策點直給）。

    用在「編輯驗證擋下」整批存入點：validation_error／gate_errors
    裡實際出現哪種配比錯誤就帶哪個碼（多種並存依
    REASON_CODE_PRIORITY 裁決）；沒有任何配比訊號回 None（該批
    不硬附碼，維持無碼存入）。這不是事後猜測：原文就是
    publish_gate 在決策當下產生的擋版理由。
    """
    texts = [str(validation_error or "")]
    texts.extend(str(e) for e in (gate_errors or ()))
    codes = [code for marker, code in _COMPOSITION_CODE_MARKERS
             if any(marker in text for text in texts)]
    return pick_reason_code(codes)


def _sanitize_run_part(value: str, fallback: str) -> str:
    """run_id／attempt 淨化（外評 ChatGPT P2-6）：只准
    [A-Za-z0-9-]，含路徑分隔符等其他字元一律視為無效、回退
    fallback，避免環境變數被汙染時把紀錄寫到目錄外。"""
    text = str(value or "").strip()
    return text if re.fullmatch(r"[A-Za-z0-9-]+", text) else fallback


def _run_id_attempt() -> tuple[str, str]:
    """本 run 的 (run_id, attempt)，已淨化；本機缺 CI 環境變數
    時為 (local, 1)。"""
    return (
        _sanitize_run_part(os.environ.get("GITHUB_RUN_ID", ""), "local"),
        _sanitize_run_part(os.environ.get("GITHUB_RUN_ATTEMPT", ""), "1"),
    )


def _edition_record_filename(ctx: dict[str, Any]) -> str:
    """紀錄檔名（設計書 v2）：<日期>-<時段HHMM>-r<run_id>-a<attempt>.json；
    本機缺 CI 環境變數時 run_id 記 local、attempt 記 1。"""
    run_id, attempt = _run_id_attempt()
    slot_hhmm = str(ctx["slot"]).replace(":", "")
    return f"{ctx['todayStr']}-{slot_hhmm}-r{run_id}-a{attempt}.json"


def _stage_timings_snapshot(
        ctx: dict[str, Any]) -> dict[str, float | None]:
    """stageTimings 快照（schema 固定六鍵，外評合成結論）：跑完
    的階段記實際秒數（一位小數，可為 0.0＝已執行但取整為 0），
    未執行到的階段一律記 None——六鍵永遠齊全，讀者不需猜缺鍵
    是「沒跑」還是「漏記」。"""
    marks: dict[str, float] = ctx["stageMarks"]
    timings: dict[str, float | None] = {}
    prev = float(ctx["startedMonotonic"])
    for key in STAGE_TIMING_KEYS:
        if key in marks:
            timings[key] = round(marks[key] - prev, 1)
            prev = marks[key]
        else:
            timings[key] = None
    return timings


def _finalize_edition_record(ctx: dict[str, Any]) -> None:
    """main() 的 finally：把本版紀錄寫成獨立檔（設計書 v2 設計四）。

    保證範圍：一般出口（正常／降級／驗證擋下／程式例外）都寫；
    runner 被強殺等基礎設施中斷不在此保證內（由 workflow 層
    最小紀錄盡力補）。寫入採原子寫入，且整段再包一層例外隔離：
    寫紀錄失敗只印警告，絕不讓主流程跟著倒（脫鉤條款）。
    """
    try:
        base = ctx.get("editionRecord")
        if isinstance(base, dict):
            record: dict[str, Any] = dict(base)
        else:
            # 版在組版完成前就結束（保留上一版／停發／例外）：完整
            # editionRecord 從未產生，寫最小但誠實的紀錄——事後要
            # 查得到「哪一版、倒在哪一關、什麼整版碼」。
            record = {
                "date": ctx["todayStr"], "slot": ctx["slot"],
                "updatedAt": ctx["now"].isoformat(timespec="seconds"),
                "published": False, "keptPrevious": True,
            }
        record["stageTimings"] = _stage_timings_snapshot(ctx)
        record["eliminations"] = (
            list(ctx["eliminations"])
            + WRITING_REJECTIONS[ctx["writingRejectionsStart"]:])
        _fact_slice = FACT_GATE_FINDINGS[ctx["factGateStart"]:]
        record["factGateFindings"] = list(_fact_slice)
        record["factGateSummary"] = {
            # B8：錨點範圍明示——比對的是來源標題＋摘要，不是全文
            # 查核，避免紀錄被誤讀為全文事實查核。
            "factGateScope": "title_summary",
            "findings": len(_fact_slice),
            "blocked": sum(1 for f in _fact_slice
                           if f.get("blocking") and f.get("mode") == "gate"),
            "recorded": sum(1 for f in _fact_slice
                            if not (f.get("blocking")
                                    and f.get("mode") == "gate")),
            "byType": {
                t: sum(1 for f in _fact_slice if f.get("type") == t)
                for t in ("FACT_TERM", "FACT_NUMBER", "FACT_STATE")
            },
        }
        # 第 5 步・帶錯重寫錯誤樣態彙總：分類規則見
        # draft_repair.summarize（代碼對照表、不靠模型判斷）。
        # 只放統計與識別資訊，不放草稿全文（稽核區隱私未決項）。
        record["draftRepairSummary"] = draft_repair.summarize(
            DRAFT_REPAIR_EVENTS[ctx.get("draftRepairStart", 0):],
            WRITING_REJECTIONS[ctx["writingRejectionsStart"]:],
            _fact_slice,
            record["eliminations"])
        record["lifecycleEvents"] = list(
            HOLDING_LIFECYCLE_EVENTS[ctx["lifecycleEventsStart"]:])
        # 精簡模式觀測（規格 5.G・步驟 4）：slimMode（5.D 為真
        # 條件）＋ slimConvergence 完整彙總（原因碼 write_deadline
        # ／repair_deadline／deadline_fallback、觸發 elapsed／階
        # 段／區、觸發時與最終兩區則數、超支秒數、被壓掉的呼叫
        # 與重寫數、四態記帳 rewriteOutcomeStates、無進展停止
        # noProgress）。call_model 未跑（來源不足直接組版等）時
        # slim 為 None：slimMode=False、彙總 None（誠實缺席）。
        _slim_rec = ctx.get("slim")
        record["slimMode"] = bool(
            isinstance(_slim_rec, dict) and _slim_rec.get("slimMode"))
        record["slimConvergence"] = (
            _slim_rec if isinstance(_slim_rec, dict) else None)
        record["editionFailureCode"] = ctx.get("editionFailureCode")
        record["outcome"] = ctx.get("outcome")
        # 第 3 步・受約束重新選稿紀錄：「本版經降量修復」是發布狀態
        # 標記（degradedRepair），不是免責——門檻未因標記放寬；
        # 無解時 unsolvableReasons 寫明哪幾個限制互相打架。
        # 系統性事實失敗（第 7 步；W4／W6）：三態可分——未評估
        # （沒走到任何評估點）為 None；已評估為 {evaluated,
        # threshold, counting, typeCounts, triggers}，triggers
        # 空清單＝評估未觸發、非空＝已觸發停發（附類型／簽名／
        # 故事數／故事識別清單）。
        record["systemicFactFail"] = ctx.get("systemicFactFail")
        record["degradedRepair"] = bool(ctx.get("constrainedReselect"))
        record["constrainedReselection"] = ctx.get("constrainedReselect")
        record["unsolvableReasons"] = list(
            ctx.get("unsolvableReasons") or [])
        # 搜尋完整性（S2）：成功／失敗兩側都留——有沒有達上限或
        # 被截斷、能不能宣稱最優，查紀錄就知道，不靠原因文字猜。
        record["reselectionSearch"] = ctx.get("reselectionSearch")
        record["holdingRetrieveEnabled"] = bool(
            ctx["holdingRetrieveEnabled"])
        record["mode"] = "prepare" if _DATA_DIR_OVERRIDE else "direct"
        record["runId"], record["runAttempt"] = _run_id_attempt()
        # 發布（push／部署）發生在 Python 結束之後，finally 量不到：
        # 先記 pending，由 workflow 保存步驟事後回填實際結果。
        record["publishResult"] = "pending"
        record["recordedAt"] = dt.datetime.now(TZ_TPE).isoformat(
            timespec="seconds")
        path = EDITION_RECORDS_DIR / _edition_record_filename(ctx)
        atomic_write_json(path, record)
        print(f"INFO: 出刊紀錄已寫入 {path}", flush=True)
    except Exception as exc:  # 紀錄寫入失敗不擋出刊流程（脫鉤條款）
        print(f"WARN: 出刊紀錄寫入失敗（不影響出刊流程）：{exc}",
              flush=True)


def _main_impl(ctx: dict[str, Any]) -> int:
    import safeguards
    if safeguards.kill_switch_on(ROOT_DIR):
        print("STOP: 一鍵停發啟動，保留上一版，不出刊。")
        ctx["outcome"] = "kill_switch"
        return 0
    _started = ctx["startedMonotonic"]
    GEMINI_STATS.update({"calls": 0, "429": 0, "503": 0})
    DEDUP_STATS.update({"blocked": 0, "event_updates": 0})
    now = ctx["now"]
    today_str = ctx["todayStr"]
    # 池子寫稿層（第 2 層第一步）：僅 12:00 版先試快照供稿，
    # 其餘版次與失敗時 _pool_noon_supply 回 None，走現行抓料。
    _pool_articles = _pool_noon_supply(now, today_str)
    if _pool_articles is not None:
        articles = _pool_articles
    else:
        articles = collect_diverse_articles()
    _pool_fp_map = _pool_fingerprint_map(articles)
    ctx["stageMarks"]["fetch"] = time.monotonic()
    if len(articles) < ZONE_STORY_MIN * 2:
        print(
            f"INFO: 可用白名單來源只有 {len(articles)} 則，"
            f"低於每區最低 {ZONE_STORY_MIN} 則的總量門檻；"
            "僅以現有候選走降級模板，仍須通過每區最低則數門檻才出刊。"
        )
        generated = {}
        stories = []
    else:
        try:
            generated = call_model(articles, today_str)
        except fact_gate.FactGateError:
            # 事實關機制失效（W9）：不得比照 Gemini 失敗走降級
            # 補位照常出刊——往上拋給 main() 標 EXCEPTION_ABORT。
            raise
        except Exception as exc:
            print(f"WARN: Gemini 本時段未能完成 14 則新聞：{exc}")
            generated = {}
            stories = []
        else:
            stories = generated.get("stories", [])
            if not isinstance(stories, list):
                print("WARN: AI 回傳 stories 格式錯誤，改用歷史新聞補位")
                stories = []
    # 精簡收斂彙總（規格 5.G・步驟 4）：供 news.json 頂層旗標與
    # 出刊紀錄使用；generated 非 dict（例外路徑）時為 None。
    ctx["slim"] = (
        generated.get("slim") if isinstance(generated, dict) else None)
    # 已寫好但未選入的備選稿（換選修法用）：與選入稿同批產生，
    # 不新增 Gemini 呼叫。Gemini 全滅時 generated 為 {} → 備選為空。
    spare_items: list[dict[str, Any]] = []
    if isinstance(generated, dict) and isinstance(generated.get("spares"), list):
        spare_items = [s for s in generated["spares"] if isinstance(s, dict)]
    degraded_items: list[dict[str, Any]] = []
    if len(stories) < 14 and articles:
        # 降級模板：Gemini 當機/限流/不足時不等他，用來源資料照
        # 標準格式填滿 14 則準時出刊，標示降級版。
        degraded_items = template_fill_items(articles, stories)
        stories = list(stories) + degraded_items
        print(
            f"WARN: Gemini 不足 14 則，降級模板以來源資料補 {len(degraded_items)} 則候選，"
            "照標準格式出刊並標示降級版。"
        )

    # 常備庫存（連假/缺稿模式）：新稿不足時自動觸發，不靠人事先設定。
    # 先把合格庫存稿注入候選尾端（新稿優先），出刊前再修剪到
    # 「只補到每區最低則數」；本版沒用到的庫存稿不標記用過。
    stock_entries = _load_stockpile()
    # 取用端去重窗口擴大為近 30 版（約 10 天），並排除目前 news.json
    # 的故事（人工版次不寫 archive 的盲點）——2026-12-31 定案第 4 點。
    _history = _load_history_stories(editions=30) + _load_current_news_stories()
    _next_index = max((int(a.get("sourceIndex") or 0) for a in articles),
                      default=-1) + 1
    _stock_candidates, _stock_items = _stockpile_injection(
        stock_entries, _history, today_str, _next_index)
    enrich_articles = list(articles) + _stock_candidates
    if _stock_items:
        stories = list(stories) + _stock_items

    enriched_stories, used_indices = enrich_stories(
        stories, enrich_articles, today_str, now)

    # 池子供稿：選定稿件時向帳本領稿（租約）；現行抓料時 fp_map
    # 為空表，不執行。帳本失敗不擋版（helper 內部處理）。
    if _pool_fp_map:
        _pool_claim_selected(articles, used_indices, _pool_fp_map,
                             today_str, now)

    # 常備庫存修剪：庫存稿只補到每區最低則數。新稿已達最低則數的
    # 區，庫存稿全數退回（不出刊、不標記用過）；不足的區依序保留
    # 庫存稿補到最低則數，且不得因此超過每區來源/分類上限。
    enriched_stories, _stock_used_ids = stockpile.trim_stock_stories(
        enriched_stories, zone_of_story, ZONE_STORY_MIN,
        MAX_PER_ZONE_SOURCE, MAX_PER_ZONE_CATEGORY)
    stock_used_stories = [s for s in enriched_stories if s.get("fromStockpile")]
    if stock_used_stories:
        print(
            f"INFO: 連假/缺稿模式：本版使用常備庫存 {len(stock_used_stories)} 則"
            f"（{', '.join(str(s.get('stockId') or '') for s in stock_used_stories)}）"
            "補到每區最低則數，庫存稿已照常通過全部出刊把關。"
        )
    ctx["stageMarks"]["writing"] = time.monotonic()
    # 故意失敗測試（設計書 v2）：寫稿完成後、驗證前強制中止，模擬
    # 「版在中途倒掉」；開關雙重條件（見 records_fail_test_active），
    # 正式排程永遠不會同時滿足，main 上誤設也拒絕啟用。
    if records_fail_test_active():
        raise RuntimeError(
            "故意失敗測試（TRANSBRIEF_RECORDS_FAIL_TEST）："
            "寫稿完成後、驗證前強制中止")

    # 系統性事實失敗評估（2027-01-01 定案版第 7 步；三方審查修正
    # W4）：findings 在寫稿階段收齊後，每個整版出口前都要先評估
    # 一次——則數不足、組版擋下等較早的出口若不先看，系統性觸發
    # 會被它們遮蔽（原判定點只在終驗之後，排在前面的出口永遠輪
    # 不到）。評估結果存 ctx["systemicFactFail"]，三態可分：未
    # 評估＝None（kill switch／寫稿前例外等根本沒走到評估）、已
    # 評估未觸發＝evaluated=True 且 triggers 為空、已觸發＝
    # triggers 非空。每次呼叫都以當下完整的 findings 切片重算
    # （救援補稿在驗證階段仍可能新增發現）。
    def _evaluate_systemic() -> list[dict[str, Any]]:
        evaluation = draft_repair.systemic_fact_evaluation(
            FACT_GATE_FINDINGS[ctx["factGateStart"]:])
        ctx["systemicFactFail"] = {"evaluated": True, **evaluation}
        if not draft_repair.systemic_stop_enforced():
            # G2 影子期（2027-01-02 修法包）：評估照常計算與
            # 紀錄，但 record_only 模式不得據此停發——回傳空清單，
            # 三個呼叫點的停發分支自然不進入，其餘出口（則數、
            # 組版）照常判定。恢復條件見 draft_repair 的
            # SYSTEMIC_STOP_MODE 註解（PR-2 重放通過後改回）。
            if evaluation["triggers"]:
                print(
                    "INFO: 系統性事實失敗評估有觸發"
                    f"（{[t['type'] for t in evaluation['triggers']]}），"
                    "但目前為 record_only 影子模式：只記錄、未停發，"
                    "本版照常判定", flush=True)
            return []
        return evaluation["triggers"]

    def _stop_systemic() -> int:
        for _trigger in ctx["systemicFactFail"]["triggers"]:
            print(
                f"INFO: 系統性事實失敗：{_trigger['type']} 簽名 "
                f"{_trigger['signature']} 命中 "
                f"{_trigger['storyCount']} 個不同故事（門檻 "
                f"{draft_repair.SYSTEMIC_SIGNATURE_MIN_STORIES}），"
                "整版停發、保留上一版", flush=True)
        save_to_holding(
            enriched_stories,
            reason="系統性事實失敗（同類事實錯誤多篇同版出現），"
                   "整版停發、保留上一版",
            reason_code=None,
            today_str=today_str,
            slot=edition_ops.slot_for_hour(now.hour), now=now)
        print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
        ctx["outcome"] = "kept_previous"
        ctx["editionFailureCode"] = "SYSTEMIC_FACT_FAIL"
        return 1

    # 彈性門檻（2026-12-26 站主批准）：每區以本時段新稿判定，目標 7 則、
    # 最低 4 則（重點版）；任一區低於 4 則才保留上一版。不再以歷史舊稿
    # 補位湊數——有幾則合格新稿就出幾則，內容比數量重要。庫存補稿是
    # 唯一例外：只存選稿後沒用上的不易過期新稿，且只補到最低則數。
    fallback_stories: list[dict[str, Any]] = []
    _tw_fresh = sum(1 for s in enriched_stories
                    if zone_of_story(s) == "taiwan" and not s.get("fromStockpile"))
    _intl_fresh = sum(1 for s in enriched_stories
                      if zone_of_story(s) != "taiwan" and not s.get("fromStockpile"))
    _tw_total = sum(1 for s in enriched_stories if zone_of_story(s) == "taiwan")
    _intl_total = len(enriched_stories) - _tw_total
    if _tw_total < ZONE_STORY_MIN or _intl_total < ZONE_STORY_MIN:
        # 系統性觸發優先於則數不足（W4）：同版並存時以
        # SYSTEMIC_FACT_FAIL 返回，原因才不會被誤讀成單純缺稿。
        if _evaluate_systemic():
            return _stop_systemic()
        print(
            f"WARN: 本時段新稿台灣 {_tw_fresh} 則、國際 {_intl_fresh} 則"
            f"（含庫存補稿後 {_tw_total}/{_intl_total} 則），"
            f"未達每區最低 {ZONE_STORY_MIN} 則；本時段保留上一版，"
            "不拿舊稿補位灌水，等待下個時段重新嘗試。"
        )
        save_to_holding(
            enriched_stories,
            reason=(f"分區則數不足（台灣 {_tw_total}／國際 {_intl_total}，"
                    f"每區最低 {ZONE_STORY_MIN}），保留上一版"),
            today_str=today_str,
            slot=edition_ops.slot_for_hour(now.hour), now=now)
        print("INFO: 本版路徑：分區則數不足 → 被擋稿件已存內部暫存區 → 保留上一版（沒料階梯：下一時段重新嘗試）")
        ctx["outcome"] = "kept_previous"
        ctx["editionFailureCode"] = "COUNT_BELOW_FLOOR"
        return 1
    if len(enriched_stories) < 14:
        print(
            f"INFO: 本版為重點版：台灣 {_tw_total} 則、國際 {_intl_total} 則"
            "（完整版目標 7+7），以實際新稿出刊，不補位湊數。"
        )

    allow_degraded = any(s.get('degraded') for s in enriched_stories)
    reselect_record: dict[str, Any] | None = None
    # 備選稿與暫存撈回池提前備好，早驗與終驗救援共用同一份（原本只
    # 在終驗救援分支裡現算；enrich_stories 為純函式、撈回為唯讀，
    # 提前計算結果相同，且保證兩處看到同一組備選、同一旗標）。
    spare_enriched, _spare_used_indices = (
        enrich_stories(spare_items, enrich_articles, today_str, now)
        if spare_items else ([], set()))
    _main_keys = {_story_key(s) for s in enriched_stories}
    # 暫存撈回開關（設計書 v2，站主 B 拍板：先只存不撈）：預設
    # 關閉——關閉時不讀撈回候選、不併入備選池，選稿行為與 holding
    # 恆為空的現行完全一致；啟用須另案核准。
    if holding_retrieve_enabled():
        holding_pool = [
            story for story in load_holding_candidates(today_str, now=now)
            if _story_key(story) not in _main_keys
        ]
        print(
            f"INFO: 暫存撈回開關開啟（TRANSBRIEF_HOLDING_RETRIEVE）："
            f"撈回候選 {len(holding_pool)} 則併入備選池",
            flush=True)
    else:
        holding_pool = []
        print(
            "INFO: 暫存撈回開關關閉（TRANSBRIEF_HOLDING_RETRIEVE 未啟用）："
            f"暫存區現有 {len(load_holding())} 則，本版不撈回",
            flush=True)
    spare_pool = spare_enriched + holding_pool
    supplement_attempted = False
    early_rescue_attempted = False
    if allow_degraded:
        # 降級版沿用既有降級路徑，早驗不介入（一樣印統計行，
        # 讓日誌三版格式一致、查得到有沒有跑）。
        print(
            "INFO: 早驗統計：降級版略過早驗（沿用既有降級路徑）；"
            "檢查 0 則、證據不合格 0 則（原因碼：無）、配比未驗、"
            "救援未啟動；未跑檢查：逐則證據檢查、整批配比檢查"
            "（降級版不適用）",
            flush=True)
    else:
        _early_started = time.monotonic()
        early = early_composition_check(
            enriched_stories, spare_enriched, today_str=today_str)
        if early["held"]:
            save_to_holding(
                early["held"], reason=EARLY_EVIDENCE_REASON,
                reason_class=HOLDING_CLASS_EVIDENCE,
                reason_code="EVIDENCE",
                today_str=today_str,
                slot=edition_ops.slot_for_hour(now.hour), now=now)
            _extend_eliminations(ctx, (
                _elimination_entry(s, "earlyCheckRescue", "EVIDENCE")
                for s in early["held"]))
        _early_rescue_note = "未啟動"
        _composition_label = (
            "組得起來" if not early["composition_errors"] else "組不起來")
        if early["composition_errors"]:
            # 配比組不起來：在早驗點就啟動既有救援鏈（與終驗共用
            # supplement_attempted 旗標，整版補稿仍最多一次）。
            early_rescue_attempted = True
            _outcome, supplement_attempted, spare_pool = _attempt_rescue(
                early["kept"], spare_enriched, holding_pool,
                articles=articles, enrich_articles=enrich_articles,
                used_indices=used_indices,
                spare_used_indices=_spare_used_indices,
                today_str=today_str, now=now,
                validation_error="；".join(early["composition_errors"]),
                supplement_attempted=supplement_attempted,
                path_label="早驗配比未過",
                elimination_stage="earlyCheckRescue")
            if _outcome is not None:
                _extend_eliminations(
                    ctx, _outcome.get("swapped_out_entries") or [])
                enriched_stories = _outcome["stories"]
                _stock_used_ids = _outcome["stock_used_ids"]
                stock_used_stories = [
                    s for s in enriched_stories if s.get("fromStockpile")]
                _tw_total = sum(1 for s in enriched_stories
                                if zone_of_story(s) == "taiwan")
                _intl_total = len(enriched_stories) - _tw_total
                reselect_record = _outcome["reselect_record"]
                _composition_label = "組不起來（救援後組得起來）"
                _early_rescue_note = "提早啟動、救回"
            else:
                # 早驗救援已試過且未救回：稿組原樣進終驗（終驗若再
                # 擋下，不重跑救援——同一組稿、同備選池、同旗標，
                # 重跑結果必然相同），照既有路徑進暫存、保留上一版。
                _early_rescue_note = "提早啟動、未救回（終驗不重跑救援）"
        elif early["held"]:
            # 只剔除證據空話稿、配比仍組得起來：直接採用剔除後
            # 的稿組（空話稿已進暫存區，類別 evidence_hollow）。
            enriched_stories = early["kept"]
            stock_used_stories = [
                s for s in enriched_stories if s.get("fromStockpile")]
            _stock_used_ids = [
                str(s.get("stockId") or "") for s in stock_used_stories]
            _tw_total = sum(1 for s in enriched_stories
                            if zone_of_story(s) == "taiwan")
            _intl_total = len(enriched_stories) - _tw_total
        print(
            f"INFO: 早驗統計：檢查 {early['checked']} 則、"
            f"證據不合格 {early['evidence_failed']} 則"
            f"（原因碼：{EARLY_EVIDENCE_REASON}）、"
            f"配比{_composition_label}、"
            f"救援{_early_rescue_note}、"
            f"備選可用 {early['spares_available']} 則、"
            f"耗時 {time.monotonic() - _early_started:.1f} 秒；"
            f"未跑檢查：{'、'.join(early['skipped_checks'])}",
            flush=True)
    # 英文欄位修補（2026-12-29 站主核准定版修法）：早驗救援鏈之後、
    # 終驗之前，對最終組版做欄位級修補，終驗只對修補後的稿組斷言。
    # 降級版不走這裡：模板稿在 enrich 已做語言分離，且降級代表
    # Gemini 不可用，不該再呼叫。來源原文標題表先建好，終驗救援
    # 換入備選稿的確定性修補共用同一份。
    _source_titles = {
        int(a["sourceIndex"]): str(a.get("title") or "")
        for a in enrich_articles
        if isinstance(a.get("sourceIndex"), int)
    }
    if not allow_degraded:
        _pre_repair_stories = list(enriched_stories)
        enriched_stories, _en_repair_stats = repair_english_fields(
            enriched_stories, _source_titles, today_str=today_str)
        if _en_repair_stats["dropped"]:
            _kept_ids = {str(s.get("id") or "") for s in enriched_stories}
            _extend_eliminations(ctx, (
                _elimination_entry(s, "earlyCheckRescue", "EN_FIELD")
                for s in _pre_repair_stories
                if str(s.get("id") or "") not in _kept_ids))
            _tw_total = sum(1 for s in enriched_stories
                            if zone_of_story(s) == "taiwan")
            _intl_total = len(enriched_stories) - _tw_total
    ctx["stageMarks"]["earlyCheckRescue"] = time.monotonic()
    validation_error: str | None = None
    impact_blocked = False
    try:
        validate_editorial_set(enriched_stories, allow_degraded=allow_degraded)
    except RuntimeError as exc:
        validation_error = str(exc)
        impact_blocked = isinstance(exc, ImpactCountError) and not allow_degraded
        print(f"WARN: 新抓取新聞未通過完整編輯驗證：{exc}")
    gate_errors: list[str] = []
    if validation_error is None:
        try:
            from redesign_rules import publish_gate
            gate_errors = publish_gate(enriched_stories)
        except Exception as exc:  # pragma: no cover
            gate_errors = [f"發布門檻檢查失敗：{exc}"]
        if gate_errors:
            validation_error = "；".join(gate_errors)
            impact_blocked = (not allow_degraded) and any(
                "未證明與台灣有關" in error for error in gate_errors)
            print(f"WARN: 未通過發布門檻：{gate_errors}")
    if validation_error is not None:
        # 換選修法（2026-12-28 站主定案）：擋版原因是國際區 0 分過多
        # 時，先從本輪已寫好的備選稿與暫存區撈回稿裡，換選有台灣
        # 關係的稿子重驗——絕不為此多呼叫 Gemini（站主明令否決補問
        # Gemini）。換選後仍過不了 → 被擋稿件進內部暫存區，照沒料
        # 階梯保留上一版，並留下明確路徑紀錄，不再默默消失。
        rescued = False
        if impact_blocked and not early_rescue_attempted:
            # 早驗已在同一組稿、同備選池上跑過救援且未救回時，這裡
            # 不重跑（結果必然相同，且定點補稿旗標已用掉）；早驗
            # 未跑（降級版）或未觸發救援時，照舊在此啟動救援鏈。
            _outcome, supplement_attempted, spare_pool = _attempt_rescue(
                enriched_stories, spare_enriched, holding_pool,
                articles=articles, enrich_articles=enrich_articles,
                used_indices=used_indices,
                spare_used_indices=_spare_used_indices,
                today_str=today_str, now=now,
                validation_error=validation_error,
                supplement_attempted=supplement_attempted,
                path_label="驗證擋下（0 分過多）",
                elimination_stage="validation")
            if _outcome is not None:
                _extend_eliminations(
                    ctx, _outcome.get("swapped_out_entries") or [])
                enriched_stories = _outcome["stories"]
                _stock_used_ids = _outcome["stock_used_ids"]
                stock_used_stories = [
                    s for s in enriched_stories if s.get("fromStockpile")]
                _tw_total = sum(1 for s in enriched_stories
                                if zone_of_story(s) == "taiwan")
                _intl_total = len(enriched_stories) - _tw_total
                reselect_record = _outcome["reselect_record"]
                # 換入的備選稿可能帶英文欄位缺陷：本版批次修補額度
                # 已用完，只走確定性修補（來源標題備援／捨棄）；捨棄
                # 後組不起來就視同救援未成立，照原路徑進暫存保留上一版。
                _pre_rescue_stories = list(enriched_stories)
                enriched_stories, _rescue_repair = repair_english_fields(
                    enriched_stories, _source_titles, today_str=today_str,
                    allow_model_call=False)
                if _rescue_repair["dropped"]:
                    _kept_ids = {str(s.get("id") or "")
                                 for s in enriched_stories}
                    _extend_eliminations(ctx, (
                        _elimination_entry(s, "validation", "EN_FIELD")
                        for s in _pre_rescue_stories
                        if str(s.get("id") or "") not in _kept_ids))
                    _repair_ok = True
                    try:
                        validate_editorial_set(
                            enriched_stories, allow_degraded=False)
                        from redesign_rules import publish_gate as _repair_gate
                        _repair_errors = _repair_gate(enriched_stories)
                        if _repair_errors:
                            raise RuntimeError("；".join(_repair_errors))
                    except RuntimeError as exc:
                        _repair_ok = False
                        print(
                            f"INFO: 救援稿修補捨棄後未通過重驗：{exc}",
                            flush=True)
                    if _repair_ok:
                        _tw_total = sum(1 for s in enriched_stories
                                        if zone_of_story(s) == "taiwan")
                        _intl_total = len(enriched_stories) - _tw_total
                        rescued = True
                else:
                    rescued = True
        if not rescued and not allow_degraded and gate_errors:
            # 剔除降量（2026-12-30 站主核准 E 案）：救援未成立時的
            # 最後安全網——publish_gate 逐則點名的缺陷稿剔除後重跑
            # 完整終驗，全過才出刊；門檻一條不放寬、零 Gemini 呼叫。
            # 降級版不走（模板稿已做語言分離，路徑維持原樣）。
            _drop_result = _try_drop_defective(enriched_stories, gate_errors)
            if _drop_result is not None:
                enriched_stories, _dropped_stories, _drop_reasons = (
                    _drop_result)
                # 紀錄接線例外隔離（C1）：_gate_defect_code 重判
                # 與條目產生整段包 try，紀錄故障只印 WARN、不穿透
                # 剔除降量主路徑（碼算不出時存入不帶碼）。
                try:
                    _drop_codes = [_gate_defect_code(s)
                                   for s in _dropped_stories]
                    _extend_eliminations(ctx, (
                        _elimination_entry(s, "validation", code)
                        for s, code in zip(_dropped_stories,
                                           _drop_codes)))
                except Exception as exc:
                    print(
                        f"WARN: 剔除降量淘汰紀錄接線失敗"
                        f"（不影響出刊流程）：{exc}", flush=True)
                    _drop_codes = []
                save_to_holding(
                    _dropped_stories,
                    reason="剔除降量：" + "；".join(_drop_reasons),
                    reason_code=(_drop_codes[0]
                                 if len(set(_drop_codes)) == 1 else None),
                    today_str=today_str,
                    slot=edition_ops.slot_for_hour(now.hour), now=now)
                stock_used_stories = [
                    s for s in enriched_stories if s.get("fromStockpile")]
                _stock_used_ids = [
                    str(s.get("stockId") or "") for s in stock_used_stories]
                _tw_total = sum(1 for s in enriched_stories
                                if zone_of_story(s) == "taiwan")
                _intl_total = len(enriched_stories) - _tw_total
                print(
                    f"INFO: 剔除降量統計：剔除 {len(_dropped_stories)} 則"
                    f"（{'；'.join(_drop_reasons)}）、降量後 "
                    f"{len(enriched_stories)} 則（台灣 {_tw_total}／"
                    f"國際 {_intl_total}）重驗全過，照常出刊",
                    flush=True)
                rescued = True
            else:
                print(
                    "INFO: 剔除降量統計：剔除後重驗仍未通過，"
                    "照原路徑保留上一版", flush=True)
        if not rescued and not allow_degraded:
            # 受約束重新選稿（定案版設計二・二級組版罰，2027-01-01
            # 第 3 步）：配比類擋版（未證明超額／來源／類別集中）在
            # 換選救援與剔除降量都無解時，對「已寫好的合格稿＋合格
            # 備選」做組合枚舉＋完整重驗，替換優先、剔除為最後手
            # 段；無可行組合 → 無解原因寫入出刊紀錄，照原路徑保留
            # 上一版。零新增 Gemini 呼叫、不改任何稿件文字；成功
            # 出刊記「本版經降量修復」狀態標記（門檻不因標記放寬）。
            _comp_code = _composition_block_code(
                validation_error, gate_errors)
            if _comp_code is not None:
                _c_result, _c_diag = reselect_constrained(
                    enriched_stories, spare_pool, today_str=today_str)
                _reselection_search = {
                    "prechecks": _c_diag["prechecks"],
                    "plans": _c_diag["plans"],
                    "iterations": _c_diag["iterations"],
                    "capped": _c_diag["capped"],
                    "searchComplete": _c_diag["searchComplete"],
                    "optimalityProven": _c_diag["optimalityProven"],
                }
                if _c_result is None:
                    ctx["reselectionSearch"] = _reselection_search
                    if _c_diag.get("reasons"):
                        ctx["unsolvableReasons"] = _c_diag["reasons"]
                        for _reason in _c_diag["reasons"]:
                            print(
                                f"INFO: 受約束重新選稿無解：{_reason}",
                                flush=True)
                else:
                    # 換入的備選稿可能帶英文欄位缺陷：比照換選救援，
                    # 只走確定性修補；捨棄後組不起來就視同未救回，
                    # 原稿組不動、照原路徑保留上一版。
                    _cand = _c_result["stories"]
                    _pre_c = list(_cand)
                    _cand, _c_repair = repair_english_fields(
                        _cand, _source_titles, today_str=today_str,
                        allow_model_call=False)
                    _c_ok = True
                    _c_fail_reason = ""
                    if _c_repair["dropped"]:
                        _kept_ids = {str(s.get("id") or "") for s in _cand}
                        _extend_eliminations(ctx, (
                            _elimination_entry(s, "validation", "EN_FIELD")
                            for s in _pre_c
                            if str(s.get("id") or "") not in _kept_ids))
                        try:
                            validate_editorial_set(
                                _cand, allow_degraded=False)
                            from redesign_rules import (
                                publish_gate as _c_gate)
                            _c_errors = _c_gate(_cand)
                            if _c_errors:
                                raise RuntimeError("；".join(_c_errors))
                        except RuntimeError as exc:
                            _c_ok = False
                            _c_fail_reason = str(exc)
                            print(
                                f"INFO: 受約束重新選稿修補捨棄後未通過"
                                f"重驗：{exc}", flush=True)
                    if _c_ok:
                        _removed = _c_result["removed"]
                        save_to_holding(
                            _removed,
                            reason=(f"受約束重新選稿移除（原擋版原因："
                                    f"{validation_error}）"),
                            reason_code=_comp_code,
                            today_str=today_str,
                            slot=edition_ops.slot_for_hour(now.hour),
                            now=now)
                        _extend_eliminations(ctx, (
                            _elimination_entry(s, "validation", _comp_code)
                            for s in _removed))
                        enriched_stories = _cand
                        # 修補可能丟掉換入稿：added 以修補後最終稿
                        # 組為準（S3 帳實一致）——被丟的換入稿已在
                        # 上方以 EN_FIELD 記淘汰，不得再列 added，
                        # 否則紀錄會宣稱換入了版面上不存在的稿。
                        _final_keys = {_story_key(s) for s in _cand}
                        _added_final = [
                            s for s in _c_result["added"]
                            if _story_key(s) in _final_keys]
                        ctx["reselectionSearch"] = _reselection_search
                        ctx["constrainedReselect"] = {
                            "removed": [str(s.get("sourceId") or "")
                                        for s in _removed],
                            "added": [str(s.get("sourceId") or "")
                                      for s in _added_final],
                            "prechecks": _c_diag["prechecks"],
                            "searchComplete":
                                _c_diag["searchComplete"],
                            "capped": _c_diag["capped"],
                            "optimalityProven":
                                _c_diag["optimalityProven"],
                        }
                        if reselect_record is None:
                            reselect_record = {
                                "swappedOut":
                                    ctx["constrainedReselect"]["removed"],
                                "swappedIn":
                                    ctx["constrainedReselect"]["added"],
                                "method": "constrained",
                            }
                        stock_used_stories = [
                            s for s in enriched_stories
                            if s.get("fromStockpile")]
                        _stock_used_ids = [
                            str(s.get("stockId") or "")
                            for s in stock_used_stories]
                        _tw_total = sum(
                            1 for s in enriched_stories
                            if zone_of_story(s) == "taiwan")
                        _intl_total = len(enriched_stories) - _tw_total
                        print(
                            f"INFO: 受約束重新選稿成功：移除 "
                            f"{len(_removed)} 則、換入 "
                            f"{len(_added_final)} 則（搜尋 "
                            f"{_c_diag['prechecks']} 組），"
                            "本版經降量修復出刊", flush=True)
                        rescued = True
                    else:
                        # 搜尋有解、但修補丟稿後重驗未過（S3）：
                        # 原因必須留進出刊紀錄，不要靜默落回保留
                        # 上一版（否則紀錄上看不出曾經差一步救回）。
                        ctx["reselectionSearch"] = _reselection_search
                        ctx["unsolvableReasons"] = [
                            "受約束重新選稿找到組合，但換入稿英文"
                            f"修補後重驗未通過：{_c_fail_reason}"]
        if not rescued:
            # 系統性觸發優先於組版擋下（W4）：同版並存時以
            # SYSTEMIC_FACT_FAIL 返回並完整記錄觸發資訊。
            if _evaluate_systemic():
                return _stop_systemic()
            save_to_holding(
                enriched_stories,
                reason=f"編輯驗證擋下：{validation_error}",
                # 配比代碼決策點直給：擋版原文含配比訊號才帶碼
                # （分類／來源集中度、0 分超額），無訊號不硬附。
                reason_code=_composition_block_code(
                    validation_error, gate_errors),
                today_str=today_str,
                slot=edition_ops.slot_for_hour(now.hour), now=now)
            print("INFO: 本版路徑：驗證擋下 → 換選不可行或仍未過 → 被擋稿件已存內部暫存區 → 保留上一版（沒料階梯：下一時段重新嘗試／人工頂上）")
            print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
            ctx["outcome"] = "kept_previous"
            ctx["editionFailureCode"] = (
                "CONTINENT_FAIL"
                if "至少要來自 3 個洲" in str(validation_error)
                else "VALIDATION_FAIL")
            return 1
    ctx["stageMarks"]["validation"] = time.monotonic()

    # 系統性事實失敗整版停發（2027-01-01 定案版第 7 步・補修驗收
    # 落差 #1；定案設計二・三級罰）：本版寫稿／修復過程中，同一
    # blocking 事實類型命中 ≥3 個不同故事（逐型計數 per-type-v1，
    # 見 draft_repair），屬系統性事實失敗（多篇同類捏造／來源整
    # 體錯位／事實關失效），不是逐則淘汰能了事的單篇錯誤——整版
    # 停發、保留上一版。計數來源是事實關自己的 blocking 發現紀
    # 錄，不讀模型自報；逐則淘汰與隔離分流已在寫稿／修復階段照
    # 常發生，本閘是發布前的額外總閘（與下方 NASA 上限同層），
    # 降級版不豁免（事實關紀錄對兩路徑同源）。則數不足與組版擋
    # 下兩個較早的出口已先行評估（W4），此處以最新切片再評估
    # 一次（含救援補稿階段新增的發現）。
    if _evaluate_systemic():
        return _stop_systemic()

    # 備稿餘裕警示（2026-12-29 早驗 v2 量測，只記錄、不擋版）：
    # 最終組版完成時備選池已無可用備稿——剛好湊滿，任一則出事
    # 就沒稿可換，留一行紀錄供日後評估是否要提前備稿。
    _final_keys = {_story_key(s) for s in enriched_stories}
    if not any(_story_key(s) not in _final_keys for s in spare_pool):
        print(
            "INFO: 備稿餘裕警示：本版備選餘裕 0 則（剛好湊滿，"
            "任一則出事即無稿可換；僅記錄，不擋版）",
            flush=True)

    nasa_count = sum(
        1 for item in enriched_stories
        if item.get("sourceId") == "nasa"
    )
    if nasa_count > MAX_NASA_PER_EDITION:
        print("WARN: 本次新聞超過 NASA 每版最多一則的限制")
        save_to_holding(
            enriched_stories,
            reason="NASA 超過每版最多一則上限，保留上一版",
            # 單一來源超過每版上限＝來源配比決策，決策點直給
            # SRC_OVER（整版碼仍為 VALIDATION_FAIL，見偏離 1）。
            reason_code="SRC_OVER",
            today_str=today_str,
            slot=edition_ops.slot_for_hour(now.hour), now=now)
        print("INFO: 本時段保留上一版，等待下個時段重新嘗試。")
        ctx["outcome"] = "kept_previous"
        ctx["editionFailureCode"] = "VALIDATION_FAIL"
        return 1

    # Hook and Taiwan-impact must describe THIS edition. The model
    # sometimes writes them from unselected candidates, and the old code
    # reused the previous edition's analysis; both produced analysis
    # about stories that are not on the page. Rebuild any section that
    # does not reference its topic story.
    def _references(section: str, story: dict[str, Any] | None) -> bool:
        if not section or not story:
            return False
        title = str(story.get("title", {}).get("zh", ""))
        grams = {title[i:i + 3] for i in range(max(0, len(title) - 2))}
        return any(g in section for g in grams if len(g) == 3)

    by_topic = {}
    for story in enriched_stories:
        by_topic.setdefault(str(story.get("category", {}).get("zh", "")), story)
    topic_for = {"security": "安全與外交", "energy": "能源與物價",
                 "finance": "金融與貿易", "tech": "科技與供應鏈"}
    impact = generated.get("taiwanImpact") if isinstance(generated.get("taiwanImpact"), dict) else {}
    for key, label in topic_for.items():
        story = by_topic.get(label)
        section = str(impact.get(key) or "")
        causal = any(w in section for w in ("因為", "透過", "導致", "影響", "傳導", "無直接"))
        if not (_references(section, story) and causal and len(section) >= 30 and _is_zh_text(section)):
            if story:
                summary = str(story.get("summary", {}).get("zh", "")).strip()
                if not _is_zh_text(summary):
                    summary = ""
                openings = {
                    "security": "【間接影響】「{title}」影響區域安全與供應鏈風險，",
                    "energy": "【間接影響】「{title}」與能源供應和物價有關，",
                    "finance": "【間接影響】「{title}」涉及貿易與市場動向，",
                    "tech": "【間接影響】「{title}」關係到科技與供應鏈布局，",
                }
                impact[key] = (
                    openings.get(key, "【間接影響】「{title}」，").format(title=story['title']['zh'])
                    + (f"（{summary}）" if summary else "")
                    + "後續可能透過國際市場與供應鏈傳導到台灣，"
                    "實際影響程度請以原始來源的最新說明為準。"
                )
            else:
                impact[key] = f"【無直接關聯】本版沒有{label}主題新聞，因此沒有傳導路徑，對台灣無直接影響。"
    if not str(impact.get("conclusion") or "").strip():
        impact["conclusion"] = "以上為本版新聞的台灣視角整理，實際影響請以原始來源與後續發展為準。"
    for key in list(impact):
        impact[key] = clean_zh_text(impact.get(key) or "")
    # Enforce a strength label on every section so readers can tell a
    # real transmission path from a forced connection.
    for key, label in topic_for.items():
        section = str(impact.get(key) or "")
        if section.startswith(("【直接影響】", "【間接影響】", "【無直接關聯】")):
            continue
        story = by_topic.get(label)
        if "無直接" in section or not story:
            impact[key] = "【無直接關聯】" + section
        elif story.get("continent") == "Asia" and "台灣" in str(story.get("title", {}).get("zh", "")):
            impact[key] = "【直接影響】" + section
        else:
            impact[key] = "【間接影響】" + section
    generated["taiwanImpact"] = impact
    # Same check for the English analysis: each section must reference
    # its topic story's English title, otherwise rebuild it from that
    # story instead of publishing analysis about another topic.
    def _references_en(section: str, story: dict[str, Any] | None) -> bool:
        if not section or not story:
            return False
        title = str(story.get("title", {}).get("en", "")).lower()
        words = [w for w in re.findall(r"[a-z]{4,}", title)]
        lowered = section.lower()
        return sum(1 for w in words if w in lowered) >= 2

    impact_en = generated.get("taiwanImpactEn") if isinstance(generated.get("taiwanImpactEn"), dict) else {}
    for key, label in topic_for.items():
        story = by_topic.get(label)
        if not _references_en(str(impact_en.get(key) or ""), story):
            if story:
                impact_en[key] = (
                    f"This edition's story \"{story['title']['en']}\" is the "
                    "one to watch for Taiwan; follow the original source "
                    "for the latest developments."
                )
            else:
                impact_en[key] = (
                    "This edition has no story on this topic, so there is "
                    "no direct impact on Taiwan."
                )
    if not str(impact_en.get("conclusion") or "").strip():
        impact_en["conclusion"] = (
            "This is this edition's Taiwan-focused summary; see the "
            "original sources for the authoritative details."
        )
    label_en = {"【直接影響】": "[Direct impact] ", "【間接影響】": "[Indirect impact] ",
                "【無直接關聯】": "[No direct link] "}
    for key in topic_for:
        zh_section = str(impact.get(key) or "")
        for zh_label, en_label in label_en.items():
            if zh_section.startswith(zh_label):
                section_en = str(impact_en.get(key) or "")
                for other in label_en.values():
                    section_en = section_en.replace(other.strip(), "").strip()
                impact_en[key] = en_label + section_en
                break
    generated["taiwanImpactEn"] = impact_en
    # Hook is built only from the selected 14 stories (highest
    # importance first, Taiwan zone first on ties).  The model's hook
    # is discarded: it repeatedly described unselected candidates.
    hook_stories = sorted(
        enriched_stories,
        key=lambda s: (-int(s.get("importance") or 3),
                       0 if zone_of_story(s) == "taiwan" else 1),
    )[:3]
    generated["hook"] = "本版重點：" + "；".join(
        s["title"]["zh"].rstrip("。") for s in hook_stories) + "。"

    # 常備庫存結算（出刊確定後才做）：用掉的庫存稿標記用過永不再出，
    # 並清掉已過期條目。入庫已改由池子層（pool_fetch）統一執行
    # （2026-12-31 定案：入庫單一寫入者收斂到池子層；本端只保留
    # mark_used 與 purge_expired 兩個出刊端必要寫入）。結算收進
    # _settle_stockpile：本輪讀取失敗（壞檔/IO）時跳過寫回（F4）。
    _settle_stockpile(
        stock_entries, _stock_used_ids,
        f"{today_str}-{edition_ops.slot_for_hour(now.hour)}",
        now.isoformat(timespec="seconds"), today_str)

    news_payload = {
        "editionDate": today_str,
        "timezone": "Asia/Taipei",
        "updateSchedule": ["07:00", "12:00", "18:00"],
        "updatedAt": now.isoformat(timespec="seconds"),
        "date": today_str,
        "hook": str(generated.get("hook") or "").strip() or f"{today_str} 全球七則新聞與台灣影響速覽",
        "newsList": enriched_stories,
        "stories": enriched_stories,
        "taiwanImpact": _fill_impact(generated.get("taiwanImpact"), "本時段分析資料不足，請以原始來源為準。"),
        "taiwanImpactEn": _fill_impact(generated.get("taiwanImpactEn"), "Analysis is limited this edition; please consult the original sources."),
        "degradedUsed": any(s.get("degraded") for s in enriched_stories),
        "degradedCount": sum(1 for s in enriched_stories if s.get("degraded")),
        "degradedNote": ("本版含降級版新聞：人工智慧服務未回應時，依來源資料照標準格式整理，詳情請看原文。"
                         if any(s.get("degraded") for s in enriched_stories) else ""),
        # 精簡收斂旗標（規格 5.D／5.F・步驟 4）：與 degradedUsed
        # 同一層；slimMode 只表示「本版寫稿有被收斂壓掉呼叫」，
        # 不是發布判斷依據——社群／短片資格照逐則 degraded 旗
        # 標判，絕不看這個旗標。
        "slimMode": bool(
            isinstance(ctx.get("slim"), dict)
            and ctx["slim"].get("slimMode")),
        "editionRecord": edition_ops.edition_record(
            date=today_str, slot=edition_ops.slot_for_hour(now.hour),
            updated_at=now.isoformat(timespec="seconds"),
            source_ok=sum(1 for v in SOURCE_HEALTH.values() if v.get("ok")),
            source_total=len(SOURCE_HEALTH),
            pool_taiwan=sum(1 for a in articles if zone_of_story(a) == "taiwan"),
            pool_international=sum(1 for a in articles if zone_of_story(a) != "taiwan"),
            selected_taiwan=sum(1 for s in enriched_stories if zone_of_story(s) == "taiwan"),
            selected_international=sum(1 for s in enriched_stories if zone_of_story(s) != "taiwan"),
            degraded_count=sum(1 for s in enriched_stories if s.get("degraded")),
            fallback_count=len(fallback_stories),
            gemini_calls=GEMINI_STATS["calls"], gemini_429=GEMINI_STATS["429"],
            gemini_503=GEMINI_STATS["503"],
            duration_seconds=time.monotonic() - _started,
            duplicates_blocked=DEDUP_STATS["blocked"],
            event_updates=DEDUP_STATS["event_updates"],
            links_ok=len(enriched_stories), links_total=len(enriched_stories),
            published=True, kept_previous=False,
            stockpile_used=len(stock_used_stories),
            stockpile_ids=[str(s.get("id") or "") for s in stock_used_stories],
        ),
        "distribution": __import__("safeguards").distribution_flags(enriched_stories),
        "quota": __import__("safeguards").quota_record(GEMINI_STATS["calls"], GEMINI_STATS["429"], GEMINI_STATS["503"]),
        "scheduleSlots": __import__("safeguards").SCHEDULE_SLOTS,
        "fallbackUsed": bool(fallback_stories),
        "fallbackCount": len(fallback_stories),
        "editionPath": "reselected" if reselect_record else "normal",
        "reselectionUsed": bool(reselect_record),
        "reselectionSwappedOut": (reselect_record or {}).get("swappedOut", []),
        "reselectionSwappedIn": (reselect_record or {}).get("swappedIn", []),
        "degradedRepair": bool(ctx.get("constrainedReselect")),
        "editionSize": (
            "full" if _tw_total == ZONE_STORY_TARGET and _intl_total == ZONE_STORY_TARGET
            else "focused"
        ),
        "stockpileUsed": len(stock_used_stories),
        "stockpileStoryIds": [str(s.get("id") or "") for s in stock_used_stories],
        "fallbackNote": (
            "本版部分新聞因新來源不足或 Gemini 每日額度耗盡，已由昨天開始往更早日期，使用尚未補位過的歷史新聞透明補位。"
            if fallback_stories else
            f"本版 {len(enriched_stories)} 則新聞均為本次時段新抓取並通過完整驗證，未以歷史舊稿補位。"
        ),
    }
    ctx["stageMarks"]["build"] = time.monotonic()
    ctx["editionRecord"] = news_payload["editionRecord"]
    atomic_write_json(NEWS_JSON_PATH, news_payload)

    archive_payload: list[dict[str, Any]] = []
    if ARCHIVE_JSON_PATH.exists():
        try:
            existing = json.loads(ARCHIVE_JSON_PATH.read_text(encoding="utf-8"))
            if isinstance(existing, list):
                archive_payload = existing
        except Exception:
            archive_payload = []
    archive_payload.insert(0, news_payload)
    atomic_write_json(ARCHIVE_JSON_PATH, archive_payload[:60])
    # 本版若有稿子是從內部暫存區撈回的，刊出後從暫存區移除。
    consume_holding(enriched_stories)
    # 每天試運日報：由存檔內每版記錄彙整，同日三版逐步補齊。
    try:
        _records = [e["editionRecord"] for e in archive_payload
                    if isinstance(e, dict) and isinstance(e.get("editionRecord"), dict)]
        _report = edition_ops.daily_trial_report(today_str, _records)
        news_payload["dailyTrialReport"] = _report
        atomic_write_json(NEWS_JSON_PATH, news_payload)
        # 準備模式（TRANSBRIEF_DATA_DIR）不寫 repo 根目錄的試運日報：
        # 成品尚未上線，日報依待發存檔另行處理，避免未上線先留紀錄。
        if not _DATA_DIR_OVERRIDE:
            (ROOT_DIR / "trial_daily_report.md").write_text(_report, encoding="utf-8")
    except Exception as exc:  # 日報失敗不擋出刊（穩定優先）
        print(f"WARN: 試運日報產生失敗（不影響出刊）：{exc}")

    # 池子供稿：發布已落盤，本版實際刊出的池子稿在帳本標
    # published；現行抓料時 fp_map 為空表，不執行。
    if _pool_fp_map:
        _pool_mark_published(_pool_fp_map, enriched_stories,
                             today_str, now)

    print(f"PASS: 已更新 {NEWS_JSON_PATH}（{len(enriched_stories)} 則，時間 {news_payload['updatedAt']}）")
    ctx["stageMarks"]["publish"] = time.monotonic()
    ctx["outcome"] = "published"
    return 0


def main() -> int:
    """出刊主進入點：包一層出刊紀錄收尾（設計書 v2 設計四）。

    _main_impl 的所有一般出口（正常／降級／驗證擋下保留上一版／
    程式例外）都由 finally 寫獨立紀錄檔；未捕捉例外先標
    EXCEPTION_ABORT 再照原樣往外拋（__main__ 的行為不變）。
    """
    now = dt.datetime.now(TZ_TPE)
    ctx: dict[str, Any] = {
        "now": now,
        "todayStr": now.strftime("%Y-%m-%d"),
        "slot": edition_ops.slot_for_hour(now.hour),
        "startedMonotonic": time.monotonic(),
        "stageMarks": {},
        "eliminations": [],
        "editionRecord": None,
        "editionFailureCode": None,
        "outcome": None,
        "holdingRetrieveEnabled": holding_retrieve_enabled(),
        "lifecycleEventsStart": len(HOLDING_LIFECYCLE_EVENTS),
        "writingRejectionsStart": len(WRITING_REJECTIONS),
        "factGateStart": len(FACT_GATE_FINDINGS),
        "draftRepairStart": len(DRAFT_REPAIR_EVENTS),
    }
    try:
        return _main_impl(ctx)
    except Exception:
        if not ctx.get("editionFailureCode"):
            ctx["editionFailureCode"] = "EXCEPTION_ABORT"
        ctx["outcome"] = ctx.get("outcome") or "exception"
        raise
    finally:
        _finalize_edition_record(ctx)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
