"""版次狀態機與發布冪等規則。"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

TRANSITIONS: dict[str, set[str]] = {
    "scheduled": {"collecting", "retryable_failed", "failed_keep_previous"},
    "collecting": {"selecting", "retryable_failed", "failed_keep_previous"},
    "selecting": {"generating", "retryable_failed", "failed_keep_previous"},
    "generating": {"validating", "retryable_failed", "failed_keep_previous"},
    "validating": {"ready", "retryable_failed", "failed_keep_previous"},
    "ready": {"deploying", "retryable_failed", "failed_keep_previous"},
    "deploying": {"published", "retryable_failed", "failed_keep_previous"},
    "published": {"distributing", "completed"},
    "distributing": {"completed", "retryable_failed"},
    "retryable_failed": {
        "collecting", "selecting", "generating", "validating",
        "deploying", "distributing", "failed_keep_previous",
    },
    "failed_keep_previous": set(),
    "completed": set(),
}


class InvalidTransition(ValueError):
    pass


def transition(current: str, target: str) -> str:
    if current not in TRANSITIONS:
        raise InvalidTransition(f"未知狀態：{current}")
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(f"不可由 {current} 直接轉到 {target}")
    return target


class PublicationLedger:
    """以 idempotencyKey 防止同一發布動作重複執行。"""

    def __init__(self, records: list[dict[str, Any]] | None = None) -> None:
        self._records = {r["idempotencyKey"]: deepcopy(r) for r in (records or [])}

    def claim(self, record: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        key = record["idempotencyKey"]
        existing = self._records.get(key)
        if existing is None:
            stored = deepcopy(record)
            stored["status"] = "running"
            self._records[key] = stored
            return "claimed", deepcopy(stored)
        if existing["status"] == "succeeded":
            return "already_succeeded", deepcopy(existing)
        if existing["status"] == "running":
            return "already_running", deepcopy(existing)
        if existing["status"] == "failed":
            existing["status"] = "running"
            existing["attempt"] = int(existing.get("attempt", 1)) + 1
            existing["error"] = None
            existing["completedAt"] = None
            return "retry_claimed", deepcopy(existing)
        return "already_recorded", deepcopy(existing)

    def complete(self, idempotency_key: str, external_url: str, completed_at: str) -> dict[str, Any]:
        record = self._records[idempotency_key]
        record.update(status="succeeded", externalUrl=external_url, completedAt=completed_at, error=None)
        return deepcopy(record)

    def fail(self, idempotency_key: str, error: str, completed_at: str) -> dict[str, Any]:
        record = self._records[idempotency_key]
        record.update(status="failed", error=error, completedAt=completed_at)
        return deepcopy(record)

    def records(self) -> list[dict[str, Any]]:
        return [deepcopy(r) for r in self._records.values()]
