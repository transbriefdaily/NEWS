"""TransBrief v2 資料契約驗證。

只用 Python 標準函式庫。所有驗證函式回傳錯誤清單；空清單代表通過。
AI 或外部來源提供的 sourceId、zone、license 不可直接信任，必須和
來源登錄表與候選新聞交叉核對。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping
from urllib.parse import urlparse

SCHEMA_VERSION = "2.0"
ZONES = {"taiwan", "international"}
LICENSE_LEVELS = {"green", "yellow", "red", "unknown"}
LICENSE_USAGES = {"summary", "facts_only", "forbidden"}
CATEGORIES_ZH = {
    "安全與外交", "能源與物價", "金融與貿易", "科技與供應鏈",
    "氣候與災害", "健康與社會", "文化與生活",
}
SLOTS = {"0700", "1200", "1800"}
CHANNELS = {"website", "facebook", "instagram", "youtube", "substack"}
PUBLICATION_STATUSES = {"pending", "running", "succeeded", "failed", "skipped"}
FUTURE_TOLERANCE = timedelta(minutes=15)
MAX_CANDIDATE_AGE = timedelta(hours=48)
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_EDITION_ID = re.compile(r"^\d{4}-\d{2}-\d{2}-(0700|1200|1800)$")


def _is_text(value: Any, minimum: int = 1) -> bool:
    return isinstance(value, str) and len(value.strip()) >= minimum


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _https_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return (
        parsed.scheme == "https"
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and parsed.port in (None, 443)
    )


def _host(value: str) -> str:
    return (urlparse(value).hostname or "").lower()


def _bilingual(value: Any, field: str, errors: list[str], minimum: int = 1) -> None:
    if not isinstance(value, Mapping):
        errors.append(f"{field} 必須是包含 zh/en 的物件")
        return
    for lang in ("zh", "en"):
        if not _is_text(value.get(lang), minimum):
            errors.append(f"{field}.{lang} 不可空白")


def _version(data: Mapping[str, Any], errors: list[str]) -> None:
    if data.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(f"schemaVersion 必須是 {SCHEMA_VERSION}")


def validate_source(source: Mapping[str, Any], *, now: datetime | None = None) -> list[str]:
    errors: list[str] = []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    _version(source, errors)
    if not _SLUG.fullmatch(str(source.get("sourceId", ""))):
        errors.append("sourceId 格式錯誤")
    _bilingual(source.get("name"), "name", errors)
    if source.get("zone") not in ZONES:
        errors.append("zone 必須是 taiwan 或 international")
    if not _https_url(source.get("feedUrl")):
        errors.append("feedUrl 必須是安全的 HTTPS 網址")
    hosts = source.get("allowedHosts")
    if not isinstance(hosts, list) or not hosts or not all(_is_text(h) and "/" not in h and ":" not in h for h in hosts):
        errors.append("allowedHosts 必須是非空網域清單")
    elif _https_url(source.get("feedUrl")) and _host(source["feedUrl"]) not in {h.lower() for h in hosts}:
        errors.append("feedUrl 網域不在 allowedHosts")
    license_data = source.get("license")
    if not isinstance(license_data, Mapping):
        errors.append("license 必須是物件")
        return errors
    level, usage = license_data.get("level"), license_data.get("usage")
    if level not in LICENSE_LEVELS:
        errors.append("license.level 不合法")
    if usage not in LICENSE_USAGES:
        errors.append("license.usage 不合法")
    if level == "green" and usage != "summary":
        errors.append("綠燈來源 usage 必須是 summary")
    if level == "yellow" and usage != "facts_only":
        errors.append("黃燈來源 usage 必須是 facts_only")
    if level in {"red", "unknown"} and usage != "forbidden":
        errors.append("紅燈或未知授權來源 usage 必須是 forbidden")
    if not _https_url(license_data.get("url")):
        errors.append("license.url 必須是 HTTPS 網址")
    if not _is_text(license_data.get("attribution")):
        errors.append("license.attribution 不可空白")
    verified_at = _parse_time(license_data.get("verifiedAt"))
    if verified_at is None:
        errors.append("license.verifiedAt 必須含時區")
    elif verified_at > now + FUTURE_TOLERANCE:
        errors.append("license.verifiedAt 不可在未來")
    expires_at = license_data.get("expiresAt")
    if expires_at is not None:
        parsed_expiry = _parse_time(expires_at)
        if parsed_expiry is None:
            errors.append("license.expiresAt 必須含時區")
        elif source.get("enabled") is True and parsed_expiry <= now:
            errors.append("授權已過期，來源不可啟用")
    if not isinstance(source.get("enabled"), bool):
        errors.append("enabled 必須是布林值")
    elif source["enabled"] and level not in {"green", "yellow"}:
        errors.append("只有綠燈或黃燈來源可以啟用")
    return errors


def validate_candidate(
    candidate: Mapping[str, Any],
    sources: Mapping[str, Mapping[str, Any]],
    *,
    now: datetime | None = None,
) -> list[str]:
    errors: list[str] = []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    _version(candidate, errors)
    if not _is_text(candidate.get("candidateId")):
        errors.append("candidateId 不可空白")
    source = sources.get(str(candidate.get("sourceId", "")))
    if source is None:
        errors.append("sourceId 不存在於來源登錄表")
    else:
        errors.extend(f"來源不合格：{e}" for e in validate_source(source, now=now))
        if source.get("enabled") is not True:
            errors.append("來源未啟用")
        if candidate.get("zone") != source.get("zone"):
            errors.append("candidate.zone 與來源 zone 不一致")
        license_data = source.get("license") if isinstance(source.get("license"), Mapping) else {}
        if candidate.get("licenseLevel") != license_data.get("level"):
            errors.append("candidate.licenseLevel 與來源授權不一致")
        if candidate.get("licenseLevel") not in {"green", "yellow"}:
            errors.append("紅燈或未知授權候選不可進入候選池")
    if candidate.get("zone") not in ZONES:
        errors.append("zone 必須是 taiwan 或 international")
    if not isinstance(candidate.get("sourceIndex"), int) or candidate["sourceIndex"] < 0:
        errors.append("sourceIndex 必須是非負整數")
    if not _is_text(candidate.get("originalTitle")):
        errors.append("originalTitle 不可空白")
    if not _https_url(candidate.get("originalUrl")):
        errors.append("originalUrl 必須是安全的 HTTPS 網址")
    elif source is not None:
        hosts = {str(h).lower() for h in source.get("allowedHosts", [])}
        if _host(candidate["originalUrl"]) not in hosts:
            errors.append("originalUrl 網域不在來源 allowedHosts")
    published_at, fetched_at = _parse_time(candidate.get("publishedAt")), _parse_time(candidate.get("fetchedAt"))
    if published_at is None:
        errors.append("publishedAt 必須含時區")
    if fetched_at is None:
        errors.append("fetchedAt 必須含時區")
    if published_at and fetched_at:
        if published_at > fetched_at + FUTURE_TOLERANCE:
            errors.append("publishedAt 不可晚於抓取時間")
        if fetched_at - published_at > MAX_CANDIDATE_AGE:
            errors.append("候選新聞超過 48 小時")
    if fetched_at and fetched_at > now + FUTURE_TOLERANCE:
        errors.append("fetchedAt 不可在未來")
    if not _is_text(candidate.get("dedupeKey")):
        errors.append("dedupeKey 不可空白")
    return errors


def validate_story(
    story: Mapping[str, Any],
    *,
    candidate: Mapping[str, Any] | None = None,
    sources: Mapping[str, Mapping[str, Any]] | None = None,
    candidates: Mapping[str, Mapping[str, Any]] | None = None,
    now: datetime | None = None,
) -> list[str]:
    errors: list[str] = []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    _version(story, errors)
    for field in ("storyId", "candidateId"):
        if not _is_text(story.get(field)):
            errors.append(f"{field} 不可空白")
    if not _EDITION_ID.fullmatch(str(story.get("editionId", ""))):
        errors.append("editionId 格式必須是 YYYY-MM-DD-0700/1200/1800")
    if story.get("zone") not in ZONES:
        errors.append("zone 必須是 taiwan 或 international")
    category = story.get("category")
    _bilingual(category, "category", errors)
    if isinstance(category, Mapping) and category.get("zh") not in CATEGORIES_ZH:
        errors.append("category.zh 不在核准分類")
    if story.get("importance") not in {1, 2, 3, 4, 5}:
        errors.append("importance 必須是 1 到 5")
    _bilingual(story.get("title"), "title", errors, 4)
    _bilingual(story.get("summary"), "summary", errors, 10)
    _bilingual(story.get("content"), "content", errors, 20)

    impact = story.get("impact")
    if not isinstance(impact, Mapping):
        errors.append("impact 不可缺失")
    else:
        kind, relevant = impact.get("kind"), impact.get("relevant")
        if kind not in {"local", "direct", "indirect", "none"}:
            errors.append("impact.kind 不合法")
        if not isinstance(relevant, bool):
            errors.append("impact.relevant 必須是布林值")
        _bilingual(impact, "impact", errors, 10)
        if story.get("zone") == "taiwan" and (kind != "local" or relevant is not True):
            errors.append("台灣區 impact 必須是 local 且 relevant=true")
        if story.get("zone") == "international":
            if kind == "local":
                errors.append("國際區 impact 不可使用 local")
            if kind in {"direct", "indirect"} and relevant is not True:
                errors.append("國際區 direct/indirect 必須 relevant=true")
            if kind == "none" and relevant is not False:
                errors.append("國際區 none 必須 relevant=false")

    source = story.get("source")
    if not isinstance(source, Mapping):
        errors.append("source 不可缺失")
        source = {}
    _bilingual(source.get("name"), "source.name", errors)
    if not _https_url(source.get("url")):
        errors.append("source.url 原文連結必須是安全的 HTTPS 網址")
    if not _https_url(source.get("licenseUrl")):
        errors.append("source.licenseUrl 必須是 HTTPS 網址")
    if not _is_text(source.get("attribution")):
        errors.append("source.attribution 不可空白")
    published_at = _parse_time(source.get("publishedAt"))
    if published_at is None:
        errors.append("source.publishedAt 必須含時區")
    elif published_at > now + FUTURE_TOLERANCE:
        errors.append("source.publishedAt 不可在未來")

    verification = story.get("verification")
    if not isinstance(verification, Mapping) or verification.get("status") != "verified":
        errors.append("verification.status 必須是 verified")
    elif _parse_time(verification.get("checkedAt")) is None:
        errors.append("verification.checkedAt 必須含時區")

    if candidate is not None:
        comparisons = {
            "candidateId": candidate.get("candidateId"),
            "sourceId": candidate.get("sourceId"),
            "sourceIndex": candidate.get("sourceIndex"),
            "zone": candidate.get("zone"),
        }
        for field, expected in comparisons.items():
            if story.get(field) != expected:
                errors.append(f"{field} 與候選新聞不一致，疑似偽造或錯配")
        if source.get("url") != candidate.get("originalUrl"):
            errors.append("source.url 與候選原文連結不一致")
        if source.get("publishedAt") != candidate.get("publishedAt"):
            errors.append("source.publishedAt 與候選發布時間不一致")
    if sources is not None:
        registered = sources.get(str(story.get("sourceId", "")))
        if registered is None:
            errors.append("sourceId 不存在於來源登錄表")
        else:
            if story.get("zone") != registered.get("zone"):
                errors.append("story.zone 與來源 zone 不一致")
            if registered.get("enabled") is not True:
                errors.append("來源未啟用或授權不合格")
            if _https_url(source.get("url")):
                hosts = {str(h).lower() for h in registered.get("allowedHosts", [])}
                if _host(source["url"]) not in hosts:
                    errors.append("原文連結網域不在來源 allowedHosts")

    # 選填：多來源交叉補深度的補充來源清單（由程式從候選衍生，逐筆驗證）。
    additional = story.get("additionalSources")
    if additional is not None:
        if not isinstance(additional, list):
            errors.append("additionalSources 必須是清單")
        else:
            for idx, item in enumerate(additional):
                prefix = f"additionalSources[{idx}]"
                if not isinstance(item, Mapping):
                    errors.append(f"{prefix} 必須是物件")
                    continue
                if not _is_text(item.get("sourceId")):
                    errors.append(f"{prefix}.sourceId 不可空白")
                _bilingual(item.get("name"), f"{prefix}.name", errors)
                if not _https_url(item.get("url")):
                    errors.append(f"{prefix}.url 必須是安全的 HTTPS 網址")
                if _parse_time(item.get("publishedAt")) is None:
                    errors.append(f"{prefix}.publishedAt 必須含時區")
                if sources is not None and _is_text(item.get("sourceId")):
                    supp_source = sources.get(str(item["sourceId"]))
                    if supp_source is None:
                        errors.append(f"{prefix}.sourceId 不存在於來源登錄表")
                    elif _https_url(item.get("url")):
                        hosts = {str(h).lower() for h in supp_source.get("allowedHosts", [])}
                        if _host(item["url"]) not in hosts:
                            errors.append(f"{prefix}.url 網域不在該來源 allowedHosts")
                if candidates is not None and item.get("candidateId") is not None:
                    ref = candidates.get(str(item["candidateId"]))
                    if ref is None:
                        errors.append(f"{prefix}.candidateId 不存在於候選池")
                    else:
                        if ref.get("sourceId") != item.get("sourceId"):
                            errors.append(f"{prefix}.sourceId 與候選不一致")
                        if ref.get("originalUrl") != item.get("url"):
                            errors.append(f"{prefix}.url 與候選原文連結不一致")

    # 選填：本則實際使用的來源編號（第一筆必須是主來源），供數字追溯。
    used_ids = story.get("usedSourceIds")
    if used_ids is not None:
        if not isinstance(used_ids, list) or not used_ids or not all(_is_text(x) for x in used_ids):
            errors.append("usedSourceIds 必須是非空字串清單")
        else:
            if used_ids[0] != story.get("sourceId"):
                errors.append("usedSourceIds 第一筆必須是主來源 sourceId")
            if len(set(used_ids)) != len(used_ids):
                errors.append("usedSourceIds 不可重複")
            if sources is not None:
                for sid in used_ids:
                    if str(sid) not in sources:
                        errors.append(f"usedSourceIds 含未註冊來源 {sid}")
    return errors


def validate_edition(
    edition: Mapping[str, Any],
    stories: Iterable[Mapping[str, Any]],
    *,
    candidates: Mapping[str, Mapping[str, Any]] | None = None,
    sources: Mapping[str, Mapping[str, Any]] | None = None,
    now: datetime | None = None,
) -> list[str]:
    errors: list[str] = []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    story_list = list(stories)
    _version(edition, errors)
    edition_id = str(edition.get("editionId", ""))
    if not _EDITION_ID.fullmatch(edition_id):
        errors.append("editionId 格式錯誤")
    if edition.get("slot") not in SLOTS or not edition_id.endswith("-" + str(edition.get("slot"))):
        errors.append("slot 必須與 editionId 一致")
    if edition.get("timezone") != "Asia/Taipei":
        errors.append("timezone 必須是 Asia/Taipei")
    target_at = _parse_time(edition.get("targetAt"))
    if target_at is None:
        errors.append("targetAt 必須含時區")
    published_at = edition.get("publishedAt")
    if published_at is not None:
        parsed_published = _parse_time(published_at)
        if parsed_published is None:
            errors.append("publishedAt 必須含時區")
        elif parsed_published > now + FUTURE_TOLERANCE:
            errors.append("publishedAt 不可在未來")
    _bilingual(edition.get("hook"), "hook", errors, 10)

    taiwan_ids, international_ids = edition.get("taiwanStoryIds"), edition.get("internationalStoryIds")
    if not isinstance(taiwan_ids, list) or len(taiwan_ids) != 7:
        errors.append("台灣區必須恰好 7 則")
        taiwan_ids = taiwan_ids if isinstance(taiwan_ids, list) else []
    if not isinstance(international_ids, list) or len(international_ids) != 7:
        errors.append("國際區必須恰好 7 則")
        international_ids = international_ids if isinstance(international_ids, list) else []
    listed_ids = list(taiwan_ids) + list(international_ids)
    if len(listed_ids) != len(set(listed_ids)):
        errors.append("版次 storyId 不可重複")
    if len(story_list) != 14:
        errors.append("版次必須恰好 14 則新聞")
    by_id = {str(s.get("storyId")): s for s in story_list}
    if set(by_id) != set(listed_ids):
        errors.append("stories 與版次 storyId 清單不一致")
    for story_id in taiwan_ids:
        if by_id.get(str(story_id), {}).get("zone") != "taiwan":
            errors.append(f"{story_id} 不是台灣區新聞")
    for story_id in international_ids:
        if by_id.get(str(story_id), {}).get("zone") != "international":
            errors.append(f"{story_id} 不是國際區新聞")

    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    seen_candidates: set[str] = set()
    for story in story_list:
        if story.get("editionId") != edition_id:
            errors.append(f"{story.get('storyId')} editionId 不一致")
        candidate = candidates.get(str(story.get("candidateId"))) if candidates else None
        if candidates is not None and candidate is None:
            errors.append(f"{story.get('storyId')} candidateId 不存在")
        errors.extend(f"{story.get('storyId')}：{e}" for e in validate_story(story, candidate=candidate, sources=sources, now=now))
        url = str((story.get("source") or {}).get("url", "")).rstrip("/").lower()
        title = re.sub(r"\W+", "", str((story.get("title") or {}).get("zh", "")).lower())
        candidate_id = str(story.get("candidateId", ""))
        if url in seen_urls:
            errors.append("版次內原文連結重複")
        if title in seen_titles:
            errors.append("版次內中文標題重複")
        if candidate_id in seen_candidates:
            errors.append("版次內 candidateId 重複")
        seen_urls.add(url); seen_titles.add(title); seen_candidates.add(candidate_id)

    homepage = edition.get("homepage")
    if not isinstance(homepage, Mapping):
        errors.append("homepage 不可缺失")
    else:
        if homepage.get("hookStoryId") not in listed_ids:
            errors.append("homepage.hookStoryId 必須屬於本版")
        featured = homepage.get("featuredStoryIds")
        if not isinstance(featured, list) or not featured or any(x not in listed_ids for x in featured):
            errors.append("homepage.featuredStoryIds 必須屬於本版")
        else:
            # 首頁大卡配比（初手版 pick_home_big，B8）：恰 3 則不重複，
            # 台灣2+國際1，或第二則台灣重要度不足時的台灣1+國際2。
            if len(featured) != len(set(featured)):
                errors.append("homepage.featuredStoryIds 不可重複")
            if len(featured) != 3:
                errors.append("首頁大卡必須恰好 3 則（台灣2+國際1，或台灣1+國際2）")
            else:
                tw_n = sum(1 for x in featured
                           if by_id.get(str(x), {}).get("zone") == "taiwan")
                intl_n = len(featured) - tw_n
                if (tw_n, intl_n) not in {(2, 1), (1, 2)}:
                    errors.append(
                        f"首頁大卡配比必須台灣2+國際1或台灣1+國際2，目前台灣{tw_n}+國際{intl_n}")
    validation = edition.get("validation")
    if not isinstance(validation, Mapping) or validation.get("status") not in {"passed", "failed"}:
        errors.append("validation.status 必須是 passed 或 failed")
    return errors


def validate_publication_record(record: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    _version(record, errors)
    for field in ("actionId", "idempotencyKey"):
        if not _is_text(record.get(field)):
            errors.append(f"{field} 不可空白")
    if not _EDITION_ID.fullmatch(str(record.get("editionId", ""))):
        errors.append("editionId 格式錯誤")
    if record.get("channel") not in CHANNELS:
        errors.append("channel 不合法")
    if record.get("status") not in PUBLICATION_STATUSES:
        errors.append("status 不合法")
    if not isinstance(record.get("attempt"), int) or record["attempt"] < 1:
        errors.append("attempt 必須是正整數")
    started_at, completed_at = _parse_time(record.get("startedAt")), _parse_time(record.get("completedAt"))
    if record.get("status") in {"running", "succeeded", "failed"} and started_at is None:
        errors.append("已開始的發布紀錄必須有 startedAt")
    if record.get("status") in {"succeeded", "failed", "skipped"} and completed_at is None:
        errors.append("已結束的發布紀錄必須有 completedAt")
    if started_at and completed_at and completed_at < started_at:
        errors.append("completedAt 不可早於 startedAt")
    if record.get("status") == "succeeded" and not _https_url(record.get("externalUrl")):
        errors.append("發布成功必須記錄 HTTPS externalUrl")
    if record.get("status") == "failed" and not _is_text(record.get("error")):
        errors.append("發布失敗必須記錄 error")
    return errors
