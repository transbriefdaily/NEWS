"""出刊管線：狀態機、冪等、原子切換、部署綁定、回退與通知介面。

本模組不做網路呼叫、不接正式排程。部署、檢查、通知皆由外部注入，
階段 4 只以 Mock 驗證行為；接正式排程前需使用者另行批准。
"""
from __future__ import annotations

import hashlib
import hmac
import json
from copy import deepcopy
from typing import Any, Callable, Protocol

from .state_machine import PublicationLedger, transition


class Notifier(Protocol):
    def notify(self, event: dict[str, Any]) -> None: ...


class CollectingNotifier:
    """測試用通知器；正式通知（Issue/Email）之後注入同一介面。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._seen: set[str] = set()

    def notify(self, event: dict[str, Any]) -> None:
        key = event.get("dedupeKey") or json.dumps(event, sort_keys=True, ensure_ascii=False)
        if key in self._seen:
            return  # 失敗通知去重：同一版同一錯誤只通知一次
        self._seen.add(key)
        self.events.append(deepcopy(event))


def idempotency_key(edition_id: str, channel: str = "website") -> str:
    return f"{edition_id}:{channel}:publish"


def verify_trigger_signature(secret: str, payload: bytes, signature_hex: str) -> bool:
    """Cloudflare 敲門簽名驗證（HMAC-SHA256）；secret 由正式環境注入，不寫入 repo。"""
    if not secret or not signature_hex:
        return False
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex)


class EditionPublisher:
    """一版的出刊流程。

    - 同一 editionId 觸發兩次只出刊一次（冪等鍵）。
    - 先部署到暫存版本、檢查通過，才原子切換 current 指標。
    - 檢查或部署失敗：保留舊版、通知去重、可重試。
    - 部署綁定 base SHA：遠端已前進（競態）就停止，不覆寫。
    """

    def __init__(
        self,
        *,
        deployer: Callable[[dict[str, Any], str], str],
        checker: Callable[[dict[str, Any], str], list[str]],
        notifier: Notifier | None = None,
        ledger: PublicationLedger | None = None,
    ) -> None:
        self._deployer = deployer      # (edition, base_sha) -> deployed_sha
        self._checker = checker        # (edition, deployed_sha) -> errors[]
        self._notifier = notifier or CollectingNotifier()
        self._ledger = ledger or PublicationLedger()
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._current_edition_id: str | None = None
        self._current_sha: str | None = None
        self._states: dict[str, str] = {}

    @property
    def current_edition_id(self) -> str | None:
        return self._current_edition_id

    @property
    def current_sha(self) -> str | None:
        return self._current_sha

    def state(self, edition_id: str) -> str | None:
        return self._states.get(edition_id)

    def _set_state(self, edition_id: str, target: str) -> None:
        current = self._states.get(edition_id, "scheduled")
        self._states[edition_id] = transition(current, target)

    def _fail(self, edition_id: str, key: str, error: str, now: str) -> dict[str, Any]:
        self._ledger.fail(key, error, now)
        # 失敗保留舊版：不動 current 指標
        try:
            self._set_state(edition_id, "retryable_failed")
        except Exception:
            self._states[edition_id] = "retryable_failed"
        self._notifier.notify({
            "type": "publish_failed",
            "editionId": edition_id,
            "error": error,
            "keptPreviousEditionId": self._current_edition_id,
            "dedupeKey": f"{edition_id}:publish_failed:{error}",
        })
        return {"status": "failed_keep_previous", "editionId": edition_id,
                "error": error, "currentEditionId": self._current_edition_id}

    def publish(self, edition: dict[str, Any], *, base_sha: str,
                remote_sha: str, now: str) -> dict[str, Any]:
        edition_id = edition["editionId"]
        key = idempotency_key(edition_id)
        claim, _record = self._ledger.claim({
            "schemaVersion": "2.0",
            "actionId": key,
            "idempotencyKey": key,
            "editionId": edition_id,
            "channel": "website",
            "status": "pending",
            "attempt": 1,
            "startedAt": now,
            "completedAt": None,
            "externalUrl": None,
            "error": None,
        })
        if claim == "already_succeeded":
            return {"status": "already_published", "editionId": edition_id,
                    "currentEditionId": self._current_edition_id}
        if claim == "already_running":
            return {"status": "already_running", "editionId": edition_id,
                    "currentEditionId": self._current_edition_id}

        # BASE_SHA 競態：產生期間遠端已前進就停止，避免覆寫新版
        if remote_sha != base_sha:
            return self._fail(edition_id, key,
                              f"remote advanced: base={base_sha} remote={remote_sha}", now)

        # 內容驗證未通過不出刊
        validation = edition.get("validation") or {}
        if validation.get("status") != "passed":
            return self._fail(edition_id, key, "validation not passed", now)
        if len(edition.get("taiwanStoryIds") or []) != 7 or                 len(edition.get("internationalStoryIds") or []) != 7:
            return self._fail(edition_id, key, "edition must be taiwan 7 + international 7", now)

        self._states.setdefault(edition_id, "scheduled")
        for step in ("collecting", "selecting", "generating", "validating", "ready", "deploying"):
            if self._states[edition_id] != step:
                try:
                    self._set_state(edition_id, step)
                except Exception:
                    self._states[edition_id] = step

        try:
            deployed_sha = self._deployer(deepcopy(edition), base_sha)
        except Exception as exc:  # 部署失敗保留舊版
            return self._fail(edition_id, key, f"deploy failed: {exc}", now)

        errors = self._checker(deepcopy(edition), deployed_sha)
        if errors:  # 檢查失敗不切換
            return self._fail(edition_id, key, "check failed: " + "; ".join(errors), now)

        # 原子切換：快照先存，指標最後一次切換
        snapshot = deepcopy(edition)
        snapshot["deployment"] = {"version": deployed_sha, "deployedAt": now}
        self._snapshots[edition_id] = snapshot
        previous = self._current_edition_id
        self._current_edition_id = edition_id
        self._current_sha = deployed_sha
        self._set_state(edition_id, "published")
        self._ledger.complete(key, "https://transbriefdaily.github.io/NEWS/", now)
        self._notifier.notify({
            "type": "published", "editionId": edition_id,
            "previousEditionId": previous, "sha": deployed_sha,
            "dedupeKey": f"{edition_id}:published",
        })
        return {"status": "published", "editionId": edition_id,
                "sha": deployed_sha, "previousEditionId": previous}

    def rollback(self, edition_id: str, *, now: str) -> dict[str, Any]:
        """回退到已發布過的舊版快照；目標不存在就拒絕，不清空現行版。"""
        snapshot = self._snapshots.get(edition_id)
        if snapshot is None:
            return {"status": "rollback_rejected", "error": f"unknown edition {edition_id}",
                    "currentEditionId": self._current_edition_id}
        previous = self._current_edition_id
        self._current_edition_id = edition_id
        self._current_sha = (snapshot.get("deployment") or {}).get("version")
        self._notifier.notify({
            "type": "rollback", "editionId": edition_id,
            "previousEditionId": previous,
            "dedupeKey": f"rollback:{previous}->{edition_id}:{now}",
        })
        return {"status": "rolled_back", "editionId": edition_id,
                "previousEditionId": previous, "sha": self._current_sha}
