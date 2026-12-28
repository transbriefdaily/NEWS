#!/usr/bin/env python3
"""Validate TransBrief editorial data before it can be published."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

REQUIRED_TOP = (
    "editionDate", "updatedAt", "timezone", "updateSchedule",
    "hook", "newsList", "taiwanImpact",
)
REQUIRED_NEWS = ("id", "category", "title", "summary", "content", "source", "editorial")
REQUIRED_SOURCE = ("name", "url", "publishedAt", "accessedAt", "status")
REQUIRED_IMPACT = ("security", "energy", "finance", "tech", "conclusion")
REQUIRED_BILINGUAL = ("category", "title", "summary", "content")

# Approved source hosts for NEW 14-story editions (2026-12-24 license
# cleanup): red sources (BBC, RNZ, ABC Australia, Australian Health,
# Brazil gov.br, UN News, VOA) are removed and must never publish again.
# 2026-12-27: Wikinews removed (site closed read-only, zero output);
# EU Commission Press Corner added (green, CC BY 4.0), matching v2.
# 2026-12-27: CWA （中央氣象署） added (green, OGDL v1) — base domain
# covers www.cwa.gov.tw （警特報頁） and scweb.cwa.gov.tw （地震報告頁）;
# the opendata API host is a fetch endpoint only, never a story link.
# 2026-12-28: BOCA （外交部領事事務局， green, OGDL v1) and JMA
# （日本氣象廳， green, Public Data License 1.0) added — for JMA the
# data.jma.go.jp telegraph XML is the official story document itself
# (no key in the URL), unlike the CWA API host.
# Keep in sync
# with ALLOWED_SOURCE_HOSTS / SOURCE_LICENSE_METADATA in update_news.py.
APPROVED_SOURCE_HOSTS = {
    "ec.europa.eu", "commission.europa.eu",
    "nstc.gov.tw", "ey.gov.tw", "moea.gov.tw", "moa.gov.tw",
    "mol.gov.tw", "mohw.gov.tw", "moe.gov.tw", "edu.tw",
    "motc.gov.tw", "moi.gov.tw", "fsc.gov.tw", "cbc.gov.tw",
    "cdc.gov.tw", "mof.gov.tw", "cwa.gov.tw", "mod.go.jp",
    "boca.gov.tw", "data.jma.go.jp",
    # 2026-12-28 batch 2A (all green): MLIT/MHLW/CAA (PDL 1.0),
    # ECDC (own copyright), FDA/CPSC (public domain), FSA (OGL v3.0;
    # story links are the alerts.food.gov.uk alert pages).
    "mlit.go.jp", "mhlw.go.jp", "caa.go.jp", "ecdc.europa.eu",
    "fda.gov", "cpsc.gov", "alerts.food.gov.uk",
    # 2026-12-28 batch 2B: Treasury (public domain), Japan MOF
    # (PDL 1.0), ECB (yellow, facts only).
    "treasury.gov", "mof.go.jp", "ecb.europa.eu",
    # 2026-12-28 batch 2C: EEA (CC BY), DfE/DCMS (OGL v3.0, gov.uk
    # already listed), NSF (public domain text), Japan Sports Agency
    # and Agency for Cultural Affairs (PDL 1.0), BPA (yellow).
    "eea.europa.eu", "nsf.gov", "mext.go.jp", "bunka.go.jp",
    "bundesregierung.de",
    "nasa.gov", "noaa.gov", "state.gov", "dol.gov",
    "beehive.govt.nz", "gov.uk", "globalvoices.org",
}
# Legacy 7-story transition edition already published before the cleanup
# may still display (so tonight's deploy does not freeze the site);
# it can never be written again and fallback may not reuse red stories.
LEGACY_SOURCE_HOSTS = APPROVED_SOURCE_HOSTS | {
    "news.un.org",
    "rnz.co.nz", "abc.net.au", "health.gov.au", "gov.br",
    "bbc.com", "bbc.co.uk", "bbci.co.uk", "feeds.bbci.co.uk",
}
DEFAULT_ALLOWED_SOURCE_HOSTS = APPROVED_SOURCE_HOSTS
OPEN_LICENSE_ALLOWED_SOURCE_HOSTS = APPROVED_SOURCE_HOSTS
RED_LICENSE_HOSTS = {
    "news.un.org", "un.org", "voanews.com",
    "rnz.co.nz", "abc.net.au", "health.gov.au", "gov.br",
    "bbc.com", "bbc.co.uk", "bbci.co.uk", "feeds.bbci.co.uk",
}


def is_non_empty_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_https_url(value: object, allowed_hosts: set[str] | None = None) -> bool:
    if not isinstance(value, str) or value != value.strip():
        return False
    parsed = urlparse(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    if allowed_hosts is None:
        return True
    hostname = parsed.hostname.lower().rstrip(".")
    return any(hostname == host or hostname.endswith("." + host) for host in allowed_hosts)



def has_forbidden_script(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return bool(re.search(r"[\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff]", value))

def parse_iso(value: object, field: str, errors: list[str]) -> bool:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} 必須是非空 ISO 8601 時間")
        return False
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} 不是有效 ISO 8601 時間：{value!r}")
        return False
    if parsed.tzinfo is None:
        errors.append(f"{field} 必須包含時區資訊：{value!r}")
        return False
    return True


def parse_edition_date(value: object, errors: list[str]) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        errors.append(f"editionDate 必須是 YYYY-MM-DD：{value!r}")
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append(f"editionDate 不是有效日期：{value!r}")
        return False
    return True


def allowed_source_hosts() -> set[str]:
    configured = os.environ.get("ALLOWED_SOURCE_HOSTS") or ""
    extra = {host.strip().lower().rstrip(".") for host in configured.split(",") if host.strip()}
    return set(DEFAULT_ALLOWED_SOURCE_HOSTS) | extra


def validate(data: object, allow_unverified: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["news.json 的最外層必須是 JSON object"]
    missing_top = [key for key in REQUIRED_TOP if key not in data]
    errors.extend(f"缺少頂層欄位：{key}" for key in missing_top)
    if missing_top:
        return errors

    parse_edition_date(data["editionDate"], errors)
    if not is_non_empty_string(data["hook"]):
        errors.append("hook 必須是非空字串")
    if data["timezone"] != "Asia/Taipei":
        errors.append("timezone 必須是 Asia/Taipei")
    if not isinstance(data["updateSchedule"], list) or data["updateSchedule"] != ["07:00", "12:00", "18:00"]:
        errors.append("updateSchedule 必須是台灣時間 07:00、12:00、18:00")
    parse_iso(data["updatedAt"], "updatedAt", errors)

    news_list = data["newsList"]
    if not isinstance(news_list, list):
        errors.append("newsList 必須是 JSON array")
        news_list = []
    elif len(news_list) != 7 and not (8 <= len(news_list) <= 14):
        # 7 = pre-redesign legacy edition (transition only, so merging
        # redesign-v2 does not freeze the live site before the first
        # 14-story edition). update_news.py never writes 7 any more;
        # new editions are full (7+7) or focused (each zone 4-7), and
        # the per-zone split is enforced by the publish gate below.
        errors.append("newsList 必須是完整版 14 則（台灣7+國際7）、重點版每區 4–7 則，或過渡期舊版 7 則")

    hosts = allowed_source_hosts()
    if len(news_list) == 7:
        hosts = hosts | LEGACY_SOURCE_HOSTS
    require_open_license = os.environ.get("REQUIRE_OPEN_LICENSE") == "1"
    seen_ids: set[str] = set()
    for index, item in enumerate(news_list, 1):
        prefix = f"newsList[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} 必須是 JSON object")
            continue
        missing_news = [key for key in REQUIRED_NEWS if key not in item]
        errors.extend(f"{prefix} 缺少欄位：{key}" for key in missing_news)
        if missing_news:
            continue
        story_id = item["id"]
        if not is_non_empty_string(story_id):
            errors.append(f"{prefix}.id 必須是非空字串")
        elif story_id in seen_ids:
            errors.append(f"{prefix} id 重複：{story_id}")
        else:
            seen_ids.add(story_id)

        for object_name in REQUIRED_BILINGUAL:
            value = item[object_name]
            if not isinstance(value, dict):
                errors.append(f"{prefix}.{object_name} 必須是 JSON object")
                continue
            for language in ("zh", "en"):
                if not is_non_empty_string(value.get(language)):
                    errors.append(f"{prefix}.{object_name}.{language} 必須是非空字串")
                if language == "zh" and has_forbidden_script(value.get(language)):
                    errors.append(f"{prefix}.{object_name}.zh 含有非中文異常字元")

        source = item["source"]
        if not isinstance(source, dict):
            errors.append(f"{prefix}.source 必須是 JSON object")
        else:
            missing_source = [key for key in REQUIRED_SOURCE if key not in source]
            errors.extend(f"{prefix}.source 缺少欄位：{key}" for key in missing_source)
            if not is_non_empty_string(source.get("name")):
                errors.append(f"{prefix}.source.name 必須是非空字串")
            if not is_https_url(source.get("url"), hosts):
                errors.append(f"{prefix}.source.url 必須是允許來源網域的 HTTPS URL")
            parse_iso(source.get("publishedAt"), f"{prefix}.source.publishedAt", errors)
            parse_iso(source.get("accessedAt"), f"{prefix}.source.accessedAt", errors)
            if not is_non_empty_string(source.get("status")):
                errors.append(f"{prefix}.source.status 必須是非空字串")
            elif source["status"] != "verified" and not allow_unverified:
                errors.append(f"{prefix} 來源尚未核對：status={source['status']!r}")
            if require_open_license and len(news_list) != 7:
                source_host = (urlparse(source.get("url", "")).hostname or "").lower().rstrip(".")
                if not any(source_host == host or source_host.endswith("." + host) for host in OPEN_LICENSE_ALLOWED_SOURCE_HOSTS):
                    errors.append(f"{prefix}.source.url 不是開放授權白名單來源")
            if require_open_license or any(key in source for key in ("license", "licenseUrl", "attribution")):
                if not is_non_empty_string(source.get("license")):
                    errors.append(f"{prefix}.source.license 必須是非空字串")
                if not is_https_url(source.get("licenseUrl")):
                    errors.append(f"{prefix}.source.licenseUrl 必須是 HTTPS URL")
                if not is_non_empty_string(source.get("attribution")):
                    errors.append(f"{prefix}.source.attribution 必須是非空字串")

        editorial = item["editorial"]
        if not isinstance(editorial, dict):
            errors.append(f"{prefix}.editorial 必須是 JSON object")
        elif editorial.get("verified") is not True and not allow_unverified:
            errors.append(f"{prefix} editorial.verified 必須為 true")

    # redesign-v2 發布門檻（新版才套用；舊版 7 則過渡顯示）。
    # publish_gate derives zone from source provenance and requires
    # each zone within 4-7 stories (full 7+7 or focused edition) plus
    # complete, zone-consistent impact.
    if len(news_list) != 7:
        try:
            from redesign_rules import publish_gate
            # Existing editions: template impact is hidden at display time,
            # not a deploy blocker. New editions are gated strictly in
            # update_news via publish_gate's default strict mode.
            errors.extend(publish_gate(news_list, strict_impact_path=False))
        except Exception as exc:
            errors.append(f"發布門檻檢查失敗：{exc}")
    impact = data["taiwanImpact"]
    if not isinstance(impact, dict):
        errors.append("taiwanImpact 必須是 JSON object")
    else:
        for key in REQUIRED_IMPACT:
            if not is_non_empty_string(impact.get(key)):
                errors.append(f"taiwanImpact.{key} 必須是非空字串")
    return errors


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "news.json")
    allow = "--allow-unverified" in sys.argv[1:]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"FAIL: 找不到檔案：{path}")
        return 1
    except json.JSONDecodeError as exc:
        print(f"FAIL: JSON 格式錯誤：第 {exc.lineno} 行，第 {exc.colno} 欄：{exc.msg}")
        return 1
    except OSError as exc:
        print(f"FAIL: 無法讀取 {path}：{exc}")
        return 1

    errors = validate(data, allow_unverified=allow)
    if errors:
        print("FAIL: news.json 未通過驗證")
        print("\n".join(f"- {error}" for error in errors))
        return 1
    print(f"PASS: {path} 已通過新聞資料驗證（{len(data['newsList'])} 則）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
