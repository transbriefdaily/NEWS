#!/usr/bin/env python3
"""帶錯重寫與留底分流（2027-01-01 定案版・設計三/四・第 5 步）。

寫稿稿件被出生閘門淘汰後的修復鏈，固定順序：
程式直修（譯名表等確定性修正）→ 影響欄位程式判定（不呼叫模型）
→ 合批帶錯重寫（欄位級、四段式錯誤訊息）→ 淘汰分流。

本模組只放純邏輯與檔案寫入（分類、訊息組裝、直修、降級、計次
ledger、留底兩區寫入、統計彙總）；模型呼叫與出刊管線接線在
update_news（沿用既有 Lite 清單機制，本模組不呼叫任何模型）。

硬規則（定案版設計三/四）：
- impact 主張無來源證據 → 程式直接判定誠實 none，永不為 impact
  呼叫模型重寫、永不誘導模型升級影響；重寫 job 永不含 impact。
- 重寫計數以故事 cluster 計（story_id 為實例身分，跨來源同事件
  以 edition_ops.duplicate_verdict 疊加合併），每故事上限 2 輪；
  fact_gate blocking 錯誤（譯名／數字明確矛盾）不給重寫。
- 留底分流兩區嚴格分開：捏造/事實錯誤 → 隔離稽核區（只存出錯
  片段、不存草稿全文）；證據不足非捏造 → 留底待延續區（只存
  不撈）。稽核區內容絕不進 holding／延續池／任何模型 prompt。
- ⚠️ 未決項（第 1 步 A4）：AUDIT_QUARANTINE 定案的 GitHub
  Actions artifact 在公開 repo 並非私有儲存——加密或私有儲存
  方案待站主最終整包裁決；本模組照定案寫入本機目錄（env
  TRANSBRIEF_AUDIT_DIR），快照只含出錯片段、不含草稿全文。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import edition_ops
import fact_gate
import redesign_rules

TZ_TAIPEI = timezone(timedelta(hours=8))

# ── 定數（定案版設計四・成本護欄）──
PROMPT_VERSION = "draft-rewrite-v1"
VALIDATOR_VERSION = "birth-gate+fact-gate-20270101"
STATS_RULES_VERSION = "draft-repair-stats-v2"
# 每故事重寫上限（定案 3.4）：同 story cluster 最多 2 輪。
REWRITE_MAX_ROUNDS_PER_STORY = 2
# 每版合批重寫呼叫硬上限 = 4：兩區 × 兩輪全滿的硬頂。定案設計四
# 明示逐則呼叫（最壞 14 次）作廢、合批以 1–2 次為原則；4 次是
# 原則值的 2 倍寬限，仍遠低於逐則制。對照基線：正常一版寫稿呼叫
# 約 2–4 次，4 次合批約等於多寫一版的量——修復成本有硬頂。
REWRITE_MAX_BATCH_CALLS_PER_EDITION = 4
# 每區修復階段時間上限（秒）：到點未修完直接走淘汰，不拖出刊。
REWRITE_PHASE_MAX_SECONDS = 120
# 同一錯誤簽名命中幾個不同故事以上，歸類為系統性（提示詞層）。
SYSTEMIC_SIGNATURE_MIN_STORIES = 3
# 稽核快照只存出錯片段的長度上限（不存草稿全文）。
FRAGMENT_MAX_CHARS = 300
# 來源證據節錄長度上限（四段式訊息與重寫 prompt 的錨點）。
SOURCE_EVIDENCE_MAX_CHARS = 400

# 中文欄位（譯名直修的作用範圍，與 fact_gate._ZH_FIELDS＋impact.zh 同步）
_ZH_TEXT_FIELDS = ("title", "summary", "zhContent")

# impact 程式降級的誠實理由文字（第 5 步三方審查修正 V4）：語意
# 只能陳述「證據限制」——來源未提供可驗證的傳導路徑、未能評估，
# 不得寫成「對台灣無直接影響」這類斷言事實的結論句（證據不足
# ≠證明無影響）。過閘門靠的是證據限制語句本身含的關鍵字，不靠
# 斷言：update_news._impact_is_valid 對 kind=none 只驗
# relevant=False（文字不影響）；redesign_rules.impact_is_valid 對
# 非 degraded 稿的 none 要求 zh/en 帶無路徑理由文字（正則
# 無|沒有|不涉及|no direct|no .*path|not affect）——新文字 zh 以
# 「沒有可引用的影響證據」、en 以 "no direct, verifiable path"
# 滿足，兩道閘門都以原函式實測驗完為準（見 test_draft_repair）。
DOWNGRADE_IMPACT_ZH = ("來源未提供可驗證的對台灣影響傳導路徑，"
                       "未能評估對台灣的影響，沒有可引用的影響證據。")
DOWNGRADE_IMPACT_EN = ("The source provides no direct, verifiable path "
                       "of impact on Taiwan; its impact on Taiwan "
                       "cannot be assessed from the source.")

# ── reason code → 來源分類對照表（統計用，不靠模型判斷）──
# 模型：稿件內容不合格（模型產出端）。來源資料：來源本身缺錨點。
# 驗證器／組版／提示詞三類的判定規則在 summarize() docstring。
ERROR_SOURCE_BY_CODE: dict[str, str] = {
    "FACT_TERM": "模型",
    "FACT_NUMBER": "模型",
    "FACT_STATE": "模型",
    "ZH_FIELD": "模型",
    "EN_FIELD": "模型",
    "EVIDENCE": "模型",
    "MODEL_FORMAT": "模型",
    "FACT_SOURCE_MISSING": "來源資料",
    # 證據不足隔離（2027-01-02 修法包・方式三）：問題在把關
    # 證據面、不是模型捏造，歸「驗證器」類（與捏造分開統計）。
    "FACT_UNVERIFIABLE": "驗證器",
}
# 組版層淘汰代碼（出刊紀錄 eliminations 中屬配比淘汰者計「組版」）
COMPOSITION_CODES = {
    "ZERO_OVER", "SRC_OVER", "CAT_OVER",
    "CONTINENT_FAIL", "COUNT_BELOW_FLOOR", "VALIDATION_FAIL",
}
SOURCE_CATEGORIES = ("提示詞", "來源資料", "驗證器", "模型", "組版")


def now_iso() -> str:
    return datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")


def source_text_of(src: dict[str, Any]) -> str:
    """來源原文錨點（標題＋摘要）——事實關與重寫證據共用同一份。"""
    return f"{src.get('title') or ''}\n{src.get('description') or ''}"


def source_content_hash(src: dict[str, Any]) -> str:
    """來源內容指紋（標題＋摘要的 sha1 短碼）：重寫快取鍵的一
    部份（第 5 步三方審查修正 V5）——來源原文改版後，舊快取不
    得以同 story_id＋同錯誤簽名誤命中。"""
    return hashlib.sha1(
        source_text_of(src).encode("utf-8")).hexdigest()[:16]


def error_signature(detail: dict[str, Any]) -> str:
    """錯誤簽名＝（原因碼, 欄位, 事實關子型集合）。同故事同簽名
    代表同一種錯法：計次、快取、重犯率都以此為鍵的一部分。"""
    fact_types = sorted({str(f.get("type") or "")
                         for f in detail.get("factFindings") or []})
    return "|".join([str(detail.get("code") or ""),
                     str(detail.get("field") or ""),
                     ",".join(fact_types)])


def blocking_fact_types(detail: dict[str, Any]) -> list[str]:
    """明細中 blocking（明確衝突、直接擋）的事實關子型集合。
    _normalized_model_story 存進明細的 factFindings 只含 blocking
    筆；此處再按 blocking 旗標過濾，相容其他來源的明細形狀。"""
    return sorted({
        str(f.get("type") or "")
        for f in detail.get("factFindings") or []
        if isinstance(f, dict) and f.get("blocking")})


def is_major_fact_error(detail: dict[str, Any]) -> bool:
    """重大事實錯誤（第 5 步三方審查修正 V1）：任一 blocking 事實
    發現（譯名／數字明確衝突），或代碼本身就是 FACT_TERM／
    FACT_NUMBER。這類錯誤黏住整個 cluster：不給模型重寫、淘汰
    進隔離稽核區，且在淘汰當下就分流（不等修復階段）。"""
    if blocking_fact_types(detail):
        return True
    return str(detail.get("code") or "") in ("FACT_TERM", "FACT_NUMBER")


def detail_severity(detail: dict[str, Any]) -> int:
    """淘汰明細的嚴重度（數字小＝嚴重）：同一稿多次淘汰合併時，
    以最嚴重者為主明細、決定修復分類（V1）。數字矛盾（不可直
    修）＞身分偽造＞譯名（可直修）＞證據不足＞形式錯誤。"""
    types = blocking_fact_types(detail)
    code = str(detail.get("code") or "")
    subkind = str(detail.get("subkind") or "")
    if "FACT_NUMBER" in types or code == "FACT_NUMBER":
        return 0
    if code == "MODEL_FORMAT" and subkind in ("identity", "structure"):
        return 1
    if "FACT_TERM" in types or code == "FACT_TERM":
        return 2
    if code == "EVIDENCE":
        return 3
    return 4


def primary_detail(details: list[dict[str, Any]]) -> dict[str, Any]:
    """多次淘汰明細 → 主明細：最嚴重者；同級取最新一筆。回傳
    正規化副本——code 對齊最嚴重的 blocking 事實子型（明細的
    code 只是第一筆擋下原因，同稿可能另藏數字矛盾；快照
    reasonCode、修復分類、錯誤簽名都以主明細為準，必須看到
    FACT_NUMBER 而不是先擋下的 FACT_TERM）。"""
    best: dict[str, Any] | None = None
    for detail in details:
        if best is None or detail_severity(detail) <= detail_severity(best):
            best = detail
    if best is None:
        return {}
    out = dict(best)
    types = blocking_fact_types(best)
    if "FACT_NUMBER" in types:
        out["code"] = "FACT_NUMBER"
    elif "FACT_TERM" in types and out.get("code") != "FACT_NUMBER":
        out["code"] = "FACT_TERM"
    return out


def repair_route(detail: dict[str, Any]) -> str:
    """淘汰明細 → 修復路線。回傳：
    direct_fix（程式直修）／impact_program（影響程式判定）／
    rewrite（帶錯重寫）／eliminate（直接淘汰、不修）。
    重大事實錯誤（定案 3.4）：FACT_NUMBER 直接淘汰；FACT_TERM
    只給程式直修、不給模型重寫。明細代碼是第一筆擋下原因，
    factFindings 可能還藏著更嚴重的子型（例如代碼 FACT_TERM
    但同稿另有數字矛盾）——以最嚴重者為準（V1）。"""
    code = str(detail.get("code") or "")
    subkind = str(detail.get("subkind") or "")
    if "FACT_NUMBER" in blocking_fact_types(detail):
        return "eliminate"
    if code == "FACT_UNVERIFIABLE":
        # 證據不足隔離：重寫修不了錨點問題（刪數字過關正是要
        # 避免的傷害）→ 不修、直接淘汰，留底走 followup。
        return "eliminate"
    if code == "FACT_TERM":
        return "direct_fix"
    if code == "FACT_NUMBER":
        return "eliminate"
    if code == "EVIDENCE":
        return "impact_program"
    if code == "ZH_FIELD":
        # 標題混拉丁字串且命中譯名表 → 先直修；其餘（空白欄位
        # 等）直修無從下手、走重寫。update_news 會先試直修再
        # 依結果決定，本分類以「可能直修」回報 direct_fix，
        # 直修未癒時由呼叫端落入 rewrite（欄位仍在可重寫清單）。
        return "direct_fix" if subkind == "latin_title" else "rewrite"
    if code == "EN_FIELD":
        return "rewrite"
    if code == "MODEL_FORMAT":
        # 身分偽造（sourceId/zone 對不上）與結構錯誤 → 淘汰；
        # 分數／重要度等純量欄位 → 可重寫。
        return "rewrite" if subkind in ("score", "importance") else "eliminate"
    return "eliminate"


# 可重寫欄位：依淘汰欄位決定，永遠只有被點名的一個欄位。
# impact 不在任何清單內（定案硬規則）。
_REWRITEABLE_FIELDS = {
    "title", "summary", "zhContent",
    "enTitle", "enSummary", "enContent",
    "taiwanScore", "importance",
}


def allowed_rewrite_fields(detail: dict[str, Any]) -> list[str]:
    """本輪重寫唯一允許修改的欄位（欄位級修正、其他欄位鎖定）。"""
    if repair_route(detail) not in ("rewrite", "direct_fix"):
        return []
    field = str(detail.get("field") or "")
    return [field] if field in _REWRITEABLE_FIELDS else []


def elimination_route(detail: dict[str, Any]) -> str:
    """淘汰稿的留底分流（以最終淘汰代碼判定，兩區嚴格分開）：
    quarantine＝捏造/事實錯誤（譯名、數字矛盾、身分偽造）；
    followup＝證據不足非捏造（impact 證據類、事實關證據不足
    隔離 FACT_UNVERIFIABLE）；
    record_only＝其餘形式錯誤（只留出刊紀錄統計，不進兩區）。"""
    code = str(detail.get("code") or "")
    subkind = str(detail.get("subkind") or "")
    if code == "FACT_UNVERIFIABLE":
        # 證據不足、非捏造：與 EVIDENCE 同區（待複核／待延續），
        # 不進捏造隔離區（2027-01-02 修法包・方式三）。
        return "followup"
    if code in ("FACT_TERM", "FACT_NUMBER") or blocking_fact_types(detail):
        return "quarantine"
    if code == "MODEL_FORMAT" and subkind in ("identity", "structure"):
        return "quarantine"
    if code == "EVIDENCE":
        return "followup"
    return "record_only"


def build_error_feedback(detail: dict[str, Any], item: dict[str, Any],
                         src: dict[str, Any]) -> dict[str, Any]:
    """四段式錯誤訊息（定案 3.2）：類型＋位置＋來源證據＋允許
    修正範圍。全部由結構化欄位組裝，不用無證據的主觀形容詞。"""
    code = str(detail.get("code") or "")
    field = str(detail.get("field") or "")
    findings = detail.get("factFindings") or []
    evidence_parts: list[str] = []
    for finding in findings:
        if isinstance(finding, dict) and finding.get("detail"):
            evidence_parts.append(str(finding["detail"]))
    if detail.get("detail"):
        evidence_parts.append(str(detail["detail"]))
    source_title = str(src.get("title") or "")
    source_desc = str(src.get("description") or "")
    evidence_parts.append(
        f"來源標題：{source_title[:SOURCE_EVIDENCE_MAX_CHARS]}")
    if source_desc:
        evidence_parts.append(
            f"來源摘要：{source_desc[:SOURCE_EVIDENCE_MAX_CHARS]}")
    fields = allowed_rewrite_fields(detail)
    if fields:
        scope = (f"只能修改欄位 {fields[0]}；其他欄位與 impact "
                 "一律不得更動；不得新增來源原文沒有的人名、"
                 "數字、日期。")
    else:
        scope = "本錯誤不開放模型重寫（由程式判定或直接淘汰）。"
    feedback = {
        "type": code,
        "position": f"欄位 {field}（稿件標題：{item.get('title') or ''}）",
        "sourceEvidence": "；".join(evidence_parts),
        "allowedScope": scope,
        "field": field,
    }
    feedback["text"] = (
        f"錯誤類型：{feedback['type']}；位置：{feedback['position']}；"
        f"來源證據：{feedback['sourceEvidence']}；"
        f"允許修正範圍：{feedback['allowedScope']}")
    return feedback


def apply_term_fixes(item: dict[str, Any],
                     source_text: str) -> tuple[dict[str, Any], bool]:
    """程式直修（定案 3.1 第一順位）：譯名表的確定性修正——
    wrong_zh→correct_zh、latin_block 詞的原文→correct_zh，只動
    中文欄位（title／summary／zhContent／impact.zh）。來源未出現
    該詞的條目不啟動（與 fact_gate 啟動條件一致）。回傳
    (新稿, 是否有任何替換)；不改原稿。"""
    out = dict(item)
    changed = False

    def fix_text(value: Any) -> tuple[str, bool]:
        text = str(value or "")
        new = text
        for entry in fact_gate.TERM_TABLE:
            hit = next((t for t in entry["source_terms"]
                        if fact_gate._term_in_text(t, source_text)), None)
            if not hit:
                continue
            for wrong in entry.get("wrong_zh") or []:
                if wrong in new:
                    new = new.replace(wrong, entry["correct_zh"])
            if entry.get("latin_block"):
                # 與事實關 B5 同步：欄位已有正確譯名時，括號內的
                # 原文屬合法寫法，不替換（避免改壞合法稿）。
                if entry["correct_zh"] not in new:
                    pattern = re.compile(
                        rf"(?<![A-Za-z]){re.escape(hit)}(?![A-Za-z])",
                        re.IGNORECASE)
                    new = pattern.sub(entry["correct_zh"], new)
        return new, new != text

    for field in _ZH_TEXT_FIELDS:
        if field in out:
            new_value, did = fix_text(out.get(field))
            if did:
                out[field] = new_value
                changed = True
    impact = out.get("impact")
    if isinstance(impact, dict) and impact.get("zh"):
        new_impact = dict(impact)
        new_value, did = fix_text(new_impact.get("zh"))
        if did:
            new_impact["zh"] = new_value
            out["impact"] = new_impact
            changed = True
    return out, changed


def downgrade_impact_to_none(item: dict[str, Any]) -> dict[str, Any]:
    """impact 程式判定（定案 3.3）：主張附不出來源證據時，程式
    直接降為誠實 none——不呼叫模型、不誘導升級。理由文字同時
    滿足兩道 impact 驗證（見常數註解）。taiwanScore 同步歸 0
    （與 none 的分數推導一致）。不改原稿。"""
    out = dict(item)
    out["impact"] = {
        "kind": "none",
        "relevant": False,
        "zh": DOWNGRADE_IMPACT_ZH,
        "en": DOWNGRADE_IMPACT_EN,
    }
    out["taiwanScore"] = 0
    return out


# ── 留底存放 ──

def audit_root() -> Path:
    """留底根目錄：env TRANSBRIEF_AUDIT_DIR 優先；未設時用系統
    暫存目錄（避免本機／測試誤寫進 repo 被 commit——稽核區依
    定案必須在 repo 外）。workflow 明設 workspace 下目錄並以
    artifact 上傳（AUDIT_QUARANTINE 定案）。"""
    env_dir = str(os.environ.get(
        redesign_rules.AUDIT_QUARANTINE["local_dir_env"]) or "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(tempfile.gettempdir()) / "transbrief-audit-quarantine"


# workflow 定的稽核輸出目錄名：位於 workspace 內、但三條 workflow
# 的 git add 都是明確檔案清單（從不含本目錄），且 .gitignore 已列
# 入，實務上進不了 git——這是唯一允許落在 repo 內的稽核路徑。
_WORKFLOW_OUT_DIR_NAME = "audit_quarantine_out"


def _assert_audit_root_safe(root: Path) -> None:
    """隔離防呆（第 5 步三方審查修正 V8a）：稽核根目錄若落在
    repo 工作區內（本模組所在目錄樹），寫入器拒絕並報錯——防
    TRANSBRIEF_AUDIT_DIR 被誤設成本地路徑、快照被 git add 進
    公開 repo。唯一例外是 workflow 定案的輸出目錄（見上註）。"""
    repo_root = Path(__file__).resolve().parent
    resolved = root.resolve()
    if resolved == repo_root or repo_root in resolved.parents:
        if resolved.name != _WORKFLOW_OUT_DIR_NAME:
            raise ValueError(
                f"稽核目錄不得位於 repo 工作區內：{resolved}")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1,
                      sort_keys=True)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _safe_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or ""))[:48] or "x"


def _error_fragments(detail: dict[str, Any],
                     item: dict[str, Any]) -> list[dict[str, Any]]:
    """出錯片段（不是草稿全文）：每筆含欄位、錯誤說明、該欄位
    內容節錄（≤FRAGMENT_MAX_CHARS 字）。"""
    fragments: list[dict[str, Any]] = []
    findings = detail.get("factFindings") or []
    if findings:
        field_map = {"zh": "title", "en": "enTitle"}
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            field = str(finding.get("field") or "")
            item_field = field_map.get(field, field)
            raw = item.get(item_field)
            if isinstance(raw, dict):
                raw = raw.get("zh") or raw.get("en") or ""
            fragments.append({
                "type": str(finding.get("type") or ""),
                "field": field,
                "detail": str(finding.get("detail") or ""),
                "excerpt": str(raw or "")[:FRAGMENT_MAX_CHARS],
            })
    else:
        field = str(detail.get("field") or "")
        raw = item.get(field)
        if isinstance(raw, dict):
            raw = raw.get("zh") or raw.get("en") or ""
        fragments.append({
            "type": str(detail.get("code") or ""),
            "field": field,
            "detail": str(detail.get("detail") or ""),
            "excerpt": str(raw or "")[:FRAGMENT_MAX_CHARS],
        })
    return fragments


def write_quarantine_snapshot(
        root: Path, *, run_id: str, run_attempt: str, story_id: str,
        cluster: str, draft_id: str, attempt: int, model: str,
        detail: dict[str, Any], item: dict[str, Any]) -> str:
    """隔離稽核區快照（結構化、只含出錯片段）。回傳相對路徑；
    寫入失敗丟例外由呼叫端 WARN 處理（不擋出刊）。"""
    _assert_audit_root_safe(root)
    timestamp = now_iso()
    payload = {
        "kind": "audit_quarantine",
        "runId": run_id,
        "runAttempt": run_attempt,
        "storyId": story_id,
        "clusterKey": cluster,
        "draftId": draft_id,
        "attempt": attempt,
        "model": model,
        "promptVersion": PROMPT_VERSION,
        "validatorVersion": VALIDATOR_VERSION,
        "reasonCode": str(detail.get("code") or ""),
        "field": str(detail.get("field") or ""),
        "signature": error_signature(detail),
        "timestamp": timestamp,
        "errorFragments": _error_fragments(detail, item),
    }
    name = (f"{_safe_slug(run_id)}-{_safe_slug(cluster)}-"
            f"{_safe_slug(draft_id)}.json")
    path = root / "quarantine" / name
    _atomic_write_json(path, payload)
    return str(path.relative_to(root))


def write_followup_entry(
        root: Path, *, run_id: str, story_id: str, cluster: str,
        src: dict[str, Any], item: dict[str, Any],
        detail: dict[str, Any]) -> str:
    """留底待延續區條目（證據不足非捏造）：與稽核區不同目錄、
    不同結構標記（kind=followup_pending）。只存不撈——本步不
    啟用任何撈取（比照 holding 的先存不撈定案）。"""
    _assert_audit_root_safe(root)
    impact = item.get("impact") if isinstance(item, dict) else {}
    payload = {
        "kind": "followup_pending",
        "runId": run_id,
        "storyId": story_id,
        "clusterKey": cluster,
        "sourceId": str(src.get("sourceId") or ""),
        "sourceUrl": str(src.get("url") or ""),
        "sourceTitle": str(src.get("title") or ""),
        "draftTitleZh": str(item.get("title") or ""),
        "impactKind": str((impact or {}).get("kind") or ""),
        "reasonCodes": [str(detail.get("code") or "")],
        "note": "證據不足但非捏造，留底待延續追蹤；只存不撈。",
        "timestamp": now_iso(),
    }
    name = (f"{_safe_slug(run_id)}-{_safe_slug(cluster)}-"
            f"{_safe_slug(str(src.get('sourceIndex') or ''))}.json")
    path = root / "followup" / name
    _atomic_write_json(path, payload)
    return str(path.relative_to(root))


# ── 重寫計次／快取 ledger ──

class RewriteLedger:
    """重寫計次與結果快取（定案 3.4／3.6／設計四）。

    - cluster：先以 story_id（來源 URL 實例身分）為鍵；新來源
      與既有 cluster 代表稿以 duplicate_verdict 判定同事件
      （duplicate 或 is_update 都算）→ 併入同一 cluster，換
      來源不重置計次。
    - rounds：每 cluster 已付費的重寫輪次（上限
      REWRITE_MAX_ROUNDS_PER_STORY）。
    - cache：鍵＝（版次日期, cluster, 錯誤簽名, 來源內容 hash,
      prompt 版本, validator 版本）→ 已核准的欄位修正；同版重跑
      命中快取不重複付費（V5：來源改版或規則改版不誤命中）。
    - batch_calls：本版已用的合批呼叫數（上限
      REWRITE_MAX_BATCH_CALLS_PER_EDITION）。注意這是「合批呼叫
      次數」，不是實際 HTTP 嘗試數——單次合批呼叫內部可能因模型
      輪替／schema 重試產生多次 HTTP 嘗試，實際模型呼叫數另由
      出刊紀錄的 rewriteActualModelCalls 揭露（GEMINI_STATS 差）。
    - sticky_clusters：出現過 blocking 事實錯誤的 cluster（V1）
      ——本版永久排除重寫。只存記憶體、不持久化：同版重跑時
      模型會再產出同類壞稿、淘汰當下重新標記，效果等價。
    持久化只在 TRANSBRIEF_AUDIT_DIR 有明設時啟用（正式
    workflow 有設、同機重跑沿用）；未設時純記憶體（測試零
    污染）。誠實限制：ephemeral runner 跨 run 不保證檔案留存，
    跨 run 冪等主要靠既有防重避免同版重跑。
    """

    def __init__(self, date_str: str, run_id: str) -> None:
        self.date = str(date_str or "")
        self.run_id = str(run_id or "")
        self._cluster_by_base: dict[str, str] = {}
        self._representatives: dict[str, dict[str, Any]] = {}
        self.rounds: dict[str, int] = {}
        self.cache: dict[str, dict[str, Any]] = {}
        self.batch_calls = 0
        self.sticky_clusters: set[str] = set()
        # ledger 檔損壞旗標（V9）：True 表示舊檔不可用、本次不
        # 沿用任何舊快取/計次（已印 WARN，不靜默）。
        self.load_failed = False
        self._persist_path: Path | None = None

    # -- cluster --
    def cluster_for(self, src: dict[str, Any]) -> str:
        base = redesign_rules.story_id(src)
        if not base:
            base = f"idx:{src.get('sourceIndex')}"
        if base in self._cluster_by_base:
            return self._cluster_by_base[base]
        candidate = {
            "url": str(src.get("url") or ""),
            "title": str(src.get("title") or ""),
            "description": str(src.get("description") or ""),
        }
        cluster = base
        for known_cluster, rep in self._representatives.items():
            verdict = edition_ops.duplicate_verdict(candidate, [rep])
            if verdict.get("duplicate") or verdict.get("is_update"):
                cluster = known_cluster
                break
        self._cluster_by_base[base] = cluster
        if cluster not in self._representatives:
            self._representatives[cluster] = candidate
        return cluster

    # -- rounds / budget --
    def rounds_used(self, cluster: str) -> int:
        return int(self.rounds.get(cluster, 0))

    def note_round(self, cluster: str) -> None:
        self.rounds[cluster] = self.rounds_used(cluster) + 1

    def budget_left(self) -> int:
        return REWRITE_MAX_BATCH_CALLS_PER_EDITION - self.batch_calls

    def note_batch_call(self) -> None:
        self.batch_calls += 1

    # -- sticky（V1：重大事實錯誤黏住 cluster） --
    def mark_sticky(self, cluster: str) -> None:
        if cluster:
            self.sticky_clusters.add(cluster)

    def is_sticky(self, cluster: str) -> bool:
        return cluster in self.sticky_clusters

    # -- cache --
    def _cache_key(self, cluster: str, signature: str,
                   source_hash: str) -> str:
        return (f"{self.date}|{cluster}|{signature}|{source_hash}"
                f"|{PROMPT_VERSION}|{VALIDATOR_VERSION}")

    def cache_get(self, cluster: str, signature: str,
                  source_hash: str = "") -> dict[str, Any] | None:
        hit = self.cache.get(
            self._cache_key(cluster, signature, source_hash))
        return dict(hit) if isinstance(hit, dict) else None

    def cache_put(self, cluster: str, signature: str,
                  fields: dict[str, Any], source_hash: str = "") -> None:
        self.cache[self._cache_key(cluster, signature, source_hash)] = (
            dict(fields))

    # -- persistence（best effort） --
    def bind_persistence(self, root: Path) -> None:
        """TRANSBRIEF_AUDIT_DIR 有明設才綁定檔案持久化；讀入時
        日期或 run 不符就忽略（新一版重新計次，非損壞）。
        損壞處理（第 5 步三方審查修正 V9）：JSON 壞掉、欄位型別
        不符 → 印 WARN、設 load_failed、本次不沿用任何舊快取或
        舊計次（視為快取不可用），不崩潰、也不靜默清空假裝沒事
        ——同版重跑在這種情況下可能重複付費，靠既有防重避免，
        紀錄上以 load_failed 旗標＋WARN 留痕。"""
        if not str(os.environ.get(
                redesign_rules.AUDIT_QUARANTINE["local_dir_env"])
                or "").strip():
            return
        try:
            _assert_audit_root_safe(root)
        except ValueError as exc:
            print(f"WARN: 稽核目錄不安全，停用重寫 ledger 持久化"
                  f"：{exc}", flush=True)
            return
        self._persist_path = root / "rewrite_ledger.json"
        if not self._persist_path.exists():
            return
        try:
            data = json.loads(
                self._persist_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("ledger 內容不是 JSON 物件")
            if (data.get("date") != self.date
                    or data.get("runId") != self.run_id):
                return  # 不同版次/run：新 ledger（非損壞）
            rounds_raw = data.get("rounds") or {}
            cache_raw = data.get("cache") or {}
            if not isinstance(rounds_raw, dict) \
                    or not isinstance(cache_raw, dict):
                raise ValueError("ledger rounds/cache 欄位型別錯誤")
            rounds: dict[str, int] = {}
            for key, value in rounds_raw.items():
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError("ledger rounds 值型別錯誤")
                rounds[str(key)] = value
            cache: dict[str, dict[str, Any]] = {}
            for key, value in cache_raw.items():
                if not isinstance(value, dict):
                    raise ValueError("ledger cache 值型別錯誤")
                cache[str(key)] = dict(value)
            batch_calls = data.get("batchCalls") or 0
            if isinstance(batch_calls, bool) \
                    or not isinstance(batch_calls, int):
                raise ValueError("ledger batchCalls 型別錯誤")
        except Exception as exc:
            print(f"WARN: 重寫 ledger 讀取失敗（視為快取不可用，"
                  f"本次不沿用舊快取）：{exc}", flush=True)
            self.load_failed = True
            return
        self.rounds = rounds
        self.cache = cache
        self.batch_calls = batch_calls

    def save(self) -> None:
        if self._persist_path is None:
            return
        try:
            _atomic_write_json(self._persist_path, {
                "date": self.date,
                "runId": self.run_id,
                "rounds": self.rounds,
                "cache": self.cache,
                "batchCalls": self.batch_calls,
            })
        except Exception:
            pass  # best effort：寫入失敗不擋出刊


# ── 系統性事實失敗判定（2027-01-01 定案版第 7 步・補修落差 #1）──
# 定案設計二・三級罰：整版停發只保留給系統性事實失敗（多篇同類
# 捏造、來源整體錯位、事實關機制本身失效）。第 6 步驗收證實
# stats 的 systemicSignatures 只有標記、無人消費——本節函式是
# 那個標記的消費者：計數改以事實關自己的 blocking 發現紀錄
# （FACT_GATE_FINDINGS）為準，不讀修復事件、不讀模型自報。
#
# 計數口徑（第 7 步三方審查修正 W1／W2，標記 per-type-v1）：
# 「逐類型分別計數」——每則故事對它擁有的每個 blocking 類型各
# 計一次（故事內同型多筆仍只計一次），任一類型達 ≥
# SYSTEMIC_SIGNATURE_MIN_STORIES 個不同故事即觸發。第 7 步原
# 實作以「主型互斥＋完整簽名」分組：故事 A 有 NUMBER＋STATE、
# B／C 只有 STATE 時，STATE 實有 3 則卻因 A 被歸進 NUMBER 簽名
# 而湊不滿——逐型計數修掉這個漏觸發。簽名（error_signature＝
# 類型｜欄位｜類型集合，不含任何數字／人名／欄位值）在停發判定
# 中的角色也隨之改變：不再是聚合鍵，只作觸發類型的代表性描述
# 標籤（取該型最常見欄位組裝）；聚合鍵就是類型本身。
#
# 與 stats 的 systemicSignatures 口徑不同、勿混讀：stats 是對
# 修復事件的完整簽名（code｜欄位｜子型集合）分組計不同故事，
# 用途是「系統性重複發生」的量測標記；本節是對事實關發現的逐
# 型計數，用途是停發判定。兩者欄位名不同（systemicSignatures
# vs systemicFactFail）、資料來源不同、口徑版本各自標記
# （stats=draft-repair-stats-v2、本節=per-type-v1）。
SYSTEMIC_COUNTING_VERSION = "per-type-v1"
_FACT_TYPES = ("FACT_NUMBER", "FACT_TERM", "FACT_STATE")

# ── 系統性停發模式開關（2027-01-02 事實閘門修法包・站主核准）──
# 2027-01-02 07:00 版四支 run 全數被 FACT_NUMBER 系統性停發：
# 診斷證實主因是事實關規格覆蓋缺口（民國年、英文月份日期、百萬
# 量級、中文數字錨點等格式無法解析）被「同型 ≥3 則」門檻放大，
# 不是寫稿端系統性捏造。
#
# 兩段式上線（定版規格 G2 節）：新閘門（三態判定＋解析器）先以
# record_only 隨包上線——系統性評估照常計算、照常寫入出刊紀錄
# （typeCounts／triggers 全保留＋stopMode／stopSuppressed 標記），
# 但下游不得據此整版停發（影子期）；待重放（壞狀態基線）與移植
# 後的影子量測通過、且經站主核准，再由後續一步改回 "enforce"
# 武裝。逐則 blocking、補稿、受限重選、組版檢查全部不受影響。
#
# 本模式作用於整個判定點、三型（FACT_NUMBER／FACT_TERM／
# FACT_STATE）一致：三者共用 systemic_fact_evaluation 一條路，
# 不為拆分而大改（取捨理由見定版規格 2027-01-02・G2 節）。
# FACT_STATE 發現從來不是 blocking（B7），實務上不觸發。
SYSTEMIC_STOP_MODE = "record_only"


def systemic_stop_enforced() -> bool:
    """系統性停發是否生效（G2 模式開關的單一讀法）。"""
    return SYSTEMIC_STOP_MODE == "enforce"


def _blocking_types_by_story(
        findings: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """事實關發現 → {故事鍵: {sourceId, titleZh, types:set}}。

    只收 mode="gate" 且 blocking 的 FACT_* 發現。故事鍵優先用
    finding 的 storyKey（第 7 步審查修正 W3：捕捉點寫入的
    story_id，以來源 URL 為準，重寫改標題不變）；舊紀錄沒有
    storyKey 時退回 (sourceId, titleZh) 組合鍵。同一故事鍵的
    顯示用 sourceId／titleZh 取第一筆。"""
    stories: dict[str, dict[str, Any]] = {}
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if finding.get("mode") != "gate" or not finding.get("blocking"):
            continue
        # 系統性計數只計 CONFLICT（2027-01-02 修法包 G1）：證據
        # 不足（verdict=unverifiable）的發現在 fact_gate 端本來
        # 就不是 blocking，這裡再加一道明確過濾當雙保險——未來
        # 誰改動 blocking 語意，計數口徑也不會跟著漂移。
        if finding.get("verdict") == "unverifiable":
            continue
        type_ = str(finding.get("type") or "")
        if type_ not in _FACT_TYPES:
            continue
        source_id = str(finding.get("sourceId") or "")
        title_zh = str(finding.get("titleZh") or "")
        story_key = str(finding.get("storyKey") or "")
        key = story_key or f"legacy:{source_id}|{title_zh}"
        entry = stories.setdefault(key, {
            "sourceId": source_id, "titleZh": title_zh, "types": set(),
            "fields": []})
        entry["types"].add(type_)
        entry["fields"].append((type_, str(finding.get("field") or "")))
    return stories


def systemic_fact_type_counts(
        findings: list[dict[str, Any]]) -> dict[str, int]:
    """逐類型計數：{類型: 擁有該 blocking 類型的不同故事數}。
    只列 ≥1 的類型（出刊紀錄的可追查性欄位，W6）。"""
    counts: dict[str, int] = {}
    for entry in _blocking_types_by_story(findings).values():
        for type_ in entry["types"]:
            counts[type_] = counts.get(type_, 0) + 1
    return {t: counts[t] for t in _FACT_TYPES if counts.get(t)}


def systemic_fact_triggers(
        findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """本版事實關發現 → 系統性事實失敗觸發清單（per-type-v1）。

    任一 blocking 類型（FACT_TERM／FACT_NUMBER／FACT_STATE）
    命中 ≥ SYSTEMIC_SIGNATURE_MIN_STORIES 個不同故事即觸發
    該類型；回傳全部觸發類型 [{type, signature, storyCount,
    stories:[{sourceId, titleZh}]}]，依類型排序，未觸發回空
    清單。signature 是描述標籤（該型最常見欄位組裝的
    error_signature），不是聚合鍵——聚合鍵是類型本身（W2）。"""
    by_type: dict[str, list[dict[str, Any]]] = {}
    for entry in _blocking_types_by_story(findings).values():
        for type_ in entry["types"]:
            by_type.setdefault(type_, []).append(entry)
    triggers: list[dict[str, Any]] = []
    for type_ in _FACT_TYPES:
        group = by_type.get(type_) or []
        if len(group) < SYSTEMIC_SIGNATURE_MIN_STORIES:
            continue
        field_counts: dict[str, int] = {}
        for entry in group:
            for f_type, f_field in entry["fields"]:
                if f_type == type_:
                    field_counts[f_field] = field_counts.get(f_field, 0) + 1
        modal_field = sorted(
            field_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        signature = error_signature({
            "code": type_, "field": modal_field,
            "factFindings": [{"type": type_}]})
        triggers.append({
            "type": type_,
            "signature": signature,
            "storyCount": len(group),
            "stories": sorted(
                ({"sourceId": e["sourceId"], "titleZh": e["titleZh"]}
                 for e in group),
                key=lambda s: (s["sourceId"], s["titleZh"])),
        })
    return triggers


def systemic_fact_evaluation(
        findings: list[dict[str, Any]]) -> dict[str, Any]:
    """停發判定的一次完整評估（供出刊紀錄 systemicFactFail）：
    門檻、計數口徑版本、逐類型計數與觸發清單一次給全（W6）。
    G2 影子期：另附 stopMode 與 stopSuppressed——
    record_only 模式下 triggers 照常計算與紀錄，但下游不得據此
    停發；stopSuppressed=True 表示「本應觸發而未停發」。"""
    triggers = systemic_fact_triggers(findings)
    return {
        "threshold": SYSTEMIC_SIGNATURE_MIN_STORIES,
        "counting": SYSTEMIC_COUNTING_VERSION,
        "typeCounts": systemic_fact_type_counts(findings),
        "triggers": triggers,
        "stopMode": SYSTEMIC_STOP_MODE,
        "stopSuppressed": bool(triggers) and not systemic_stop_enforced(),
    }


# ── 重寫結果四態記帳（八項優化第 4 項・規格 5.B／5.G）──

def rewrite_outcome_states(
        events: list[dict[str, Any]]) -> dict[str, int]:
    """重寫結果四態分開記帳：成功／失敗／skipped_slim／輪次
    用盡。以 cluster 為單位，每個 cluster 只計一個最終態，
    優先序 accepted > skipped_slim > exhausted > failed：
    - accepted：任一 rewrite_outcome outcome="accepted"（含快取
      命中收下）。
    - skipped_slim：被精簡收斂跳過（步驟 2 終態）——沒嘗試、
      不耗輪次，不得併入失敗或用盡，否則錯誤型態統計與日後
      重試資格判讀會被污染（規格 5.B 統計隔離）。
    - exhausted：明確 outcome="exhausted"，或 failed 發生在
      第 REWRITE_MAX_ROUNDS_PER_STORY 輪（輪次已用滿）。
    - failed：有重寫判定失敗、但輪次未用滿也未被收斂跳過。
    call_failed（signatureAfter=None 且 outcome 非上述者）不
    構成任何一態——呼叫壞掉不是故事的結果。"""
    rank_of = {"accepted": 4, "skipped_slim": 3, "exhausted": 2,
               "failed": 1}
    best: dict[str, tuple[int, str]] = {}
    for event in events:
        # skipped_slim 用獨立 kind（rewrite_skipped）發事件，
        # exhausted 用獨立 kind（rewrite_exhausted，F6），兩者
        # 都不進 summarize 既有的 rewrite_outcome 指標（那些指
        # 標量的是「有嘗試」的故事）；本函式三種都讀。
        if event.get("kind") not in (
                "rewrite_outcome", "rewrite_skipped",
                "rewrite_exhausted"):
            continue
        cluster = str(event.get("cluster") or "")
        if not cluster:
            continue
        outcome = str(event.get("outcome") or "")
        # round 型別防呆（F10・Gemini）：事件來自 JSON 紀錄，
        # round 可能是字串／None／缺欄——轉型失敗退 0，不得讓
        # 統計本身拋錯。
        try:
            event_round = int(event.get("round") or 0)
        except (TypeError, ValueError):
            event_round = 0
        if outcome == "failed" and event_round >= (
                REWRITE_MAX_ROUNDS_PER_STORY):
            outcome = "exhausted"
        rank = rank_of.get(outcome, 0)
        if rank and rank > best.get(cluster, (0, ""))[0]:
            best[cluster] = (rank, outcome)
    counts = {"accepted": 0, "failed": 0, "skippedSlim": 0,
              "exhausted": 0}
    key_of = {"accepted": "accepted", "failed": "failed",
              "skipped_slim": "skippedSlim", "exhausted": "exhausted"}
    for _rank, outcome in best.values():
        counts[key_of[outcome]] += 1
    return counts


# ── 錯誤樣態統計 ──

def summarize(events: list[dict[str, Any]],
              writing_rejections: list[dict[str, Any]],
              fact_findings: list[dict[str, Any]],
              eliminations: list[dict[str, Any]]) -> dict[str, Any]:
    """每版錯誤樣態彙總（定案 3.7）。分類規則（countingRules=
    draft-repair-stats-v2，全部以代碼對照、不靠模型判斷）：
    - 寫稿淘汰（writing_rejections）依 ERROR_SOURCE_BY_CODE 歸
      模型／來源資料——一律用原始代碼分類。同一錯誤簽名命中
      ≥3 個不同故事屬「系統性重複發生」，只另列
      systemicSignatures 並標 systemic，不覆蓋原始歸因（v2 變
      更，見下）：同簽名重複可能來自模型、來源或驗證器，單憑
      次數推論根因在提示詞層並不可靠（三方審查共識）。
    - 「驗證器」＝fact_findings 中 blocking=False 且 mode="gate"
      的筆數（未擋下的驗證器發現，量測誤判候選）。
    - 「組版」＝eliminations 中 reasonCode 屬 COMPOSITION_CODES
      的筆數。
    - repeatErrorRate（v2 定義固定）＝「重寫後同簽名再次出現
      的故事數（cluster 計）」÷「有重寫嘗試的故事數（cluster
      計，含快取命中與付費嘗試；呼叫失敗無判定者不計）」；同
      時存分子 repeatErrorNumerator／分母
      repeatErrorDenominator，分母 0 時 rate 為 null。v1 舊定義
      的分母含「signatureAfter 非空」的收稿事件、分子以事件計
      可能重複計同一故事——v2 改以 cluster 計並排除收稿事件。
    - avgRewriteRoundsPerStory＝實際付費重寫輪次總數 ÷ 進過
      重寫的故事數（cluster 計）；分母 0 時為 0。
    - rewriteActualModelCalls＝合批呼叫內部實際發生的模型
      HTTP 嘗試數合計（事件 actualModelCalls 加總，與
      GEMINI_STATS 差同值）——與 rewriteBatchCalls（合批呼叫
      次數）並列揭露，成本口徑不混淆（V5）。
    """
    by_code: dict[str, int] = {}
    for rejection in writing_rejections:
        code = str(rejection.get("reasonCode") or "")
        if code:
            by_code[code] = by_code.get(code, 0) + 1

    # 系統性簽名：以完整簽名計不同故事數（cluster 計）。只作
    # 「系統性重複」標記，不作根因歸因（v2）。
    signature_stories: dict[str, set[str]] = {}
    for event in events:
        signature = str(event.get("signature") or "")
        story_key = str(event.get("cluster") or event.get("sourceId") or "")
        if signature and story_key:
            signature_stories.setdefault(signature, set()).add(story_key)
    systemic = [
        {"signature": sig, "storyCount": len(stories), "systemic": True}
        for sig, stories in sorted(signature_stories.items())
        if len(stories) >= SYSTEMIC_SIGNATURE_MIN_STORIES]

    by_category: dict[str, int] = {name: 0 for name in SOURCE_CATEGORIES}
    for rejection in writing_rejections:
        code = str(rejection.get("reasonCode") or "")
        by_category[ERROR_SOURCE_BY_CODE.get(code, "模型")] += 1
    for finding in fact_findings:
        if finding.get("mode") == "gate" and not finding.get("blocking"):
            by_category["驗證器"] += 1
    for elimination in eliminations:
        if str(elimination.get("reasonCode") or "") in COMPOSITION_CODES:
            by_category["組版"] += 1

    rewrite_outcomes = [e for e in events
                        if e.get("kind") == "rewrite_outcome"]
    outcome_clusters = {str(e.get("cluster") or "")
                        for e in rewrite_outcomes}
    paid_rounds = sum(1 for e in rewrite_outcomes if not e.get("cached"))
    # repeatErrorRate（v2）：分子/分母都以 cluster 計。有重寫
    # 嘗試＝有判定結果（signatureAfter 非空，含收稿的
    # "accepted"）；重犯＝判定為淘汰且簽名與重寫前相同。呼叫
    # 失敗的 outcome（signatureAfter=None）不進分母。
    verdict_clusters = {
        str(e.get("cluster") or "") for e in rewrite_outcomes
        if e.get("signatureAfter") is not None}
    repeated_clusters = {
        str(e.get("cluster") or "") for e in rewrite_outcomes
        if e.get("signatureAfter") not in (None, "accepted")
        and e.get("signatureAfter") == e.get("signatureBefore")}
    eliminated = {"quarantine": 0, "followup": 0, "recordOnly": 0}
    for event in events:
        if event.get("kind") == "eliminated":
            route = str(event.get("route") or "")
            if route == "quarantine":
                eliminated["quarantine"] += 1
            elif route == "followup":
                eliminated["followup"] += 1
            else:
                eliminated["recordOnly"] += 1
    return {
        "countingRules": STATS_RULES_VERSION,
        "repairEvents": len(events),
        "directFixSaved": sum(
            1 for e in events
            if e.get("kind") == "direct_fix" and e.get("outcome") == "accepted"),
        "impactDowngraded": sum(
            1 for e in events
            if e.get("kind") == "impact_downgrade"
            and e.get("outcome") == "accepted"),
        "rewriteBatchCalls": sum(
            1 for e in events if e.get("kind") == "rewrite_call"),
        "rewriteActualModelCalls": sum(
            int(e.get("actualModelCalls") or 0)
            for e in events if e.get("kind") == "rewrite_call"),
        "rewriteStories": len(outcome_clusters),
        "rewriteOutcomeStates": rewrite_outcome_states(events),
        "rewriteRoundsTotal": paid_rounds,
        "avgRewriteRoundsPerStory": (
            round(paid_rounds / len(outcome_clusters), 2)
            if outcome_clusters else 0),
        "repeatErrorNumerator": len(repeated_clusters),
        "repeatErrorDenominator": len(verdict_clusters),
        "repeatErrorRate": (
            round(len(repeated_clusters) / len(verdict_clusters), 2)
            if verdict_clusters else None),
        "cacheHits": sum(1 for e in events if e.get("cacheHit")),
        "eliminated": eliminated,
        "byReasonCode": by_code,
        "bySourceCategory": by_category,
        "systemicSignatures": systemic,
    }
