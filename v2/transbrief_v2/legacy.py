"""舊版 news.json 單則新聞轉換規格的參考實作。

只讀舊資料、回傳新物件，不修改輸入。轉換後仍必須通過 contracts 驗證；
缺少可信來源登錄或授權資料時，標記 needs_review，不假裝 verified。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from .contracts import SCHEMA_VERSION


def convert_legacy_story(
    legacy: Mapping[str, Any],
    *,
    edition_id: str,
    checked_at: str,
    source_registry: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    old = deepcopy(dict(legacy))
    warnings: list[str] = []
    source = old.get("source") if isinstance(old.get("source"), Mapping) else {}
    source_id = str(old.get("sourceId") or source.get("id") or "")
    registered = (source_registry or {}).get(source_id)
    if registered is None:
        warnings.append("來源不在 v2 登錄表，需人工查證授權後才能 verified")
    source_name = source.get("name") or source.get("zh") or source_id
    source_name_en = source.get("en") or source_name
    if source.get("en") in (None, ""):
        warnings.append("舊資料缺來源英文名稱，暫以中文名稱填入待修正")
    story = {
        "schemaVersion": SCHEMA_VERSION,
        "storyId": f"legacy-{old.get('id', 'unknown')}",
        "editionId": edition_id,
        "candidateId": f"legacy-candidate-{old.get('id', 'unknown')}",
        "sourceIndex": old.get("sourceIndex", 0),
        "sourceId": source_id,
        "zone": old.get("zone"),
        "category": old.get("category"),
        "importance": old.get("importance"),
        "title": old.get("title"),
        "summary": old.get("summary"),
        "content": old.get("content"),
        "impact": old.get("impact"),
        "source": {
            "name": {"zh": source_name, "en": source_name_en},
            "url": old.get("url") or source.get("url"),
            "publishedAt": old.get("publishedAt") or source.get("publishedAt"),
            "licenseUrl": source.get("licenseUrl"),
            "attribution": source.get("attribution") or source.get("license"),
        },
        "verification": {
            "status": "verified" if registered and registered.get("enabled") else "needs_review",
            "checkedAt": checked_at,
            "checks": ["legacy_conversion", "source_registry"] if registered else ["legacy_conversion"],
        },
    }
    return story, warnings
