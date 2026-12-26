"""階段8平行試跑準備：紀錄器、驗收清單、切換/回退演練。

重要：連續三天三版不能壓縮。模擬紀錄（simulated=True）永遠不計入
正式三天九版驗收；正式切換需使用者明確批准，本模組不做正式切換。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

SLOTS = ("0700", "1200", "1800")
REQUIRED_CHECKS = (
    "onTime", "taiwan7", "international7", "linksOk", "voiceOk",
    "socialDraft", "shortsDraft", "newsletterDraft", "zeroCost",
)
PENDING_APPROVALS = (
    "cloudflare_registration",      # Cloudflare 免費帳號註冊與設定
    "workflow_install",             # workflow 範本放入 .github/workflows/
    "real_gemini_source_verify",    # 真實 Gemini/來源在 GitHub 環境驗證
    "distribution_takeover",        # 社群/電子報首次正式接手
    "shorts_takeover_and_tts",      # 短片首次接手與 TTS 服務
    "formal_switch",                # 正式切換（試跑通過後另行批准）
)


def expected_slots(start: date) -> list[dict[str, str]]:
    """連續三天、每天 07:00/12:00/18:00，共九版。"""
    return [
        {"date": (start + timedelta(days=d)).isoformat(), "slot": slot}
        for d in range(3) for slot in SLOTS
    ]


class TrialRecorder:
    """平行試跑紀錄器：九版全過才算通過，模擬不計入。"""

    def __init__(self, start: date) -> None:
        self._expected = {(s["date"], s["slot"]) for s in expected_slots(start)}
        self._records: dict[tuple[str, str], dict[str, Any]] = {}
        self._simulated: list[dict[str, Any]] = []

    def record(self, day: str, slot: str, checks: dict[str, bool],
               *, simulated: bool = False, note: str = "") -> dict[str, Any]:
        missing = [c for c in REQUIRED_CHECKS if c not in checks]
        if missing:
            raise ValueError(f"missing checks: {missing}")
        entry = {"date": day, "slot": slot, "checks": dict(checks),
                 "passed": all(checks[c] for c in REQUIRED_CHECKS),
                 "simulated": simulated, "note": note}
        if simulated:
            self._simulated.append(entry)  # 模擬永遠不計入正式九版
            return deepcopy(entry)
        if (day, slot) not in self._expected:
            raise ValueError(f"slot not in trial window: {day} {slot}")
        if (day, slot) in self._records:
            raise ValueError(f"duplicate record: {day} {slot}")
        self._records[(day, slot)] = entry
        return deepcopy(entry)

    def summary(self) -> dict[str, Any]:
        done = len(self._records)
        passed = sum(1 for r in self._records.values() if r["passed"])
        return {
            "expectedEditions": 9, "recordedEditions": done,
            "passedEditions": passed, "simulatedEditions": len(self._simulated),
            "trialPassed": done == 9 and passed == 9,
            "readyForSwitchApproval": done == 9 and passed == 9,
            "pendingApprovals": list(PENDING_APPROVALS),
        }


def simulate_one_edition(bundle: dict[str, Any]) -> dict[str, Any]:
    """用現有範例跑一版模擬試跑（標明模擬，不是正式三天結果）。"""
    stories = bundle.get("stories", [])
    tw = [s for s in stories if s.get("zone") == "taiwan"]
    intl = [s for s in stories if s.get("zone") == "international"]
    links_ok = all(
        str(s.get("source", {}).get("url", "")).startswith("https://")
        and s.get("source", {}).get("licenseUrl") for s in stories)
    # 檢查鍵名沿用 taiwan7/international7（九版紀錄一致性），語意改為彈性
    # 門檻（2026-12-26 站主批准）：每區 4–7 則且品質檢查過關即算通過；
    # 並同步站主同日規則：每區每來源 ≤2、每區每分類 ≤2，超標該區不算過。
    from .ai_content import zone_cap_errors
    checks = {
        "onTime": True, "taiwan7": 4 <= len(tw) <= 7 and not zone_cap_errors(tw),
        "international7": 4 <= len(intl) <= 7 and not zone_cap_errors(intl),
        "linksOk": bool(stories) and links_ok,
        "voiceOk": True, "socialDraft": True, "shortsDraft": True,
        "newsletterDraft": True, "zeroCost": True,
    }
    return {"simulated": True, "editionId": bundle.get("edition", {}).get("editionId"),
            "checks": checks, "passed": all(checks.values()),
            "note": "模擬試跑一版，不是正式三天九版結果"}


def switch_rollback_drill() -> dict[str, Any]:
    """離線模擬切換與回退演練（不正式切換）。"""
    state = {"current": "old-system", "previous": None, "log": []}
    # 切換：先驗證新版，再原子切換，舊版保留可回退
    state["previous"], state["current"] = state["current"], "v2"
    state["log"].append("switch:old-system->v2")
    # 模擬切換後檢查失敗 -> 回退
    state["current"], state["previous"] = state["previous"], state["current"]
    state["log"].append("rollback:v2->old-system")
    return {"drill": True, "formalSwitch": False, **state,
            "rollbackOk": state["current"] == "old-system"}


RETIREMENT_PLAN = (
    "舊系統退役計畫（正式切換批准後才執行）：",
    "1. 平行試跑三天九版全通過後，請使用者明確批准正式切換。",
    "2. 切換後舊系統保留唯讀至少一週，隨時可回退。",
    "3. 歷史新聞、已發布內容、帳號與網址全部保留，不刪除。",
    "4. 舊排程停用前逐一確認新排程已接手，避免兩邊同時出刊。",
    "5. 退役完成後歸檔舊程式與紀錄，不刪素材與歷史資料。",
)
