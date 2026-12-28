#!/usr/bin/env python3
"""Post-build checks for TransBrief (standard library only)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

REQUIRED_FILES = [
    "index.html", "taiwan.html", "international.html", "impact.html",
    "support.html", "yesterday.html", "today.html", "privacy.html",
    "guides.html", "guide-1.html", "guide-2.html",
    "404.html", "feed.xml", "sitemap.xml", "robots.txt", "news.json",
    "app.js", "styles.css",
] + [f"news-{i}.html" for i in range(1, 15)]

SOCIAL_MARKERS = (
    "youtube.com/@TransBriefDaily",
    "facebook.com/profile.php?id=61597968384284",
    "instagram.com/transbrief",
)

BASE_PATH = "/NEWS"


def _has_valid_instagram_link(html_text: str) -> bool:
    for url in re.findall(r'https?://[^\s"\'<>]+', html_text):
        parsed = urlsplit(url if '://' in url else 'https://' + url)
        if parsed.hostname in ("instagram.com", "www.instagram.com"):
            if parsed.path.rstrip("/") == "/transbrief":
                return True
    return False


def _parse_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None

def _resolve_local_ref(ref: str, dist: Path) -> Path | None:
    """Resolve a local HTML reference safely inside the dist directory."""
    parsed = urlsplit(ref)

    if parsed.scheme or parsed.netloc:
        return None

    path = unquote(parsed.path)

    if not path:
        return None

    if path.startswith("/"):
        if path == BASE_PATH or path == BASE_PATH + "/":
            relative = ""
        elif path.startswith(BASE_PATH + "/"):
            relative = path[len(BASE_PATH) + 1:]
        else:
            return dist / "__invalid_external_root_path__"
    else:
        relative = path

    root = dist.resolve()
    target = (root / relative).resolve()

    try:
        target.relative_to(root)
    except ValueError:
        return dist / "__invalid_path__"

    if path.endswith("/") or not relative:
        target = target / "index.html"

    return target

_TAIWAN_SOURCE_IDS = {"tw_ey", "moea", "nstc", "moa", "mol", "mohw", "moe",
                      "motc", "moi", "fsc", "cbc", "cdc", "mof", "cwa", "boca"}


def _derived_zone(story: dict) -> str:
    source_id = str(story.get("sourceId") or (story.get("source") or {}).get("id") or "").strip()
    region = str(story.get("region") or "").strip().upper()
    if source_id in _TAIWAN_SOURCE_IDS or region == "TW":
        return "taiwan"
    if region:
        return "international"
    if story.get("zone") in ("taiwan", "international"):
        return story["zone"]
    return "international"


def _impact_is_valid(story: dict) -> bool:
    zone = _derived_zone(story)
    impact = story.get("impact") or {}
    if not isinstance(impact, dict):
        return False
    kind = str(impact.get("kind") or "").strip()
    relevant = impact.get("relevant")
    # 降級版 impact 依設計空白隱藏（kind=none＋relevant=False＋zh/en
    # 全空），與 redesign_rules.impact_is_valid 的豁免一致：只限帶
    # degraded 標記的故事，AI 稿不適用。
    if story.get("degraded") and kind == "none" and relevant is False and not str(impact.get("zh") or "").strip() and not str(impact.get("en") or "").strip():
        return True
    if not str(impact.get("zh") or "").strip() or not str(impact.get("en") or "").strip():
        return False
    if not isinstance(relevant, bool):
        return False
    if zone == "taiwan":
        return kind == "local" and relevant is True
    if kind in ("direct", "indirect"):
        return relevant is True
    if kind == "none":
        return relevant is False
    return False


def check(
    dist: Path,
    news_path: Path,
    now: datetime | None = None,
    max_age_minutes: float | None = None,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    try:
        data = json.loads(news_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return errors + [f"news.json 無法讀取：{exc}"], warnings

    stories = data.get("newsList") or data.get("stories") or []

    if len(stories) != 7 and not (8 <= len(stories) <= 14):
        errors.append(f"news.json 必須 14 則（完整版）、重點版每區 4–7 則，或過渡期舊版 7 則，目前 {len(stories)} 則")

    if len(stories) != 7 and 8 <= len(stories) <= 14:
        dict_stories = [story for story in stories if isinstance(story, dict)]
        taiwan_count = sum(1 for story in dict_stories if _derived_zone(story) == "taiwan")
        international_count = sum(
            1 for story in dict_stories if _derived_zone(story) == "international"
        )
        if not (4 <= taiwan_count <= 7 and 4 <= international_count <= 7):
            errors.append(
                f"news.json 必須台灣7+國際7（完整版）或每區 4–7 則（重點版），目前台灣 {taiwan_count} 則、國際 {international_count} 則"
            )
        for index, story in enumerate(dict_stories, 1):
            derived_zone = _derived_zone(story)
            if story.get("zone") in ("taiwan", "international") and story["zone"] != derived_zone:
                errors.append(
                    f"第{index}則 zone 與來源推導不一致：{story['zone']} != {derived_zone}"
                )
            if not _impact_is_valid(story):
                errors.append(f"第{index}則 impact 缺失或與{derived_zone}區不一致")
        # 單一來源／單一分類不得占滿一區（2026-12-26 站主規則）：與
        # publish_gate／validate_editorial_set 共用 redesign_rules 的
        # zone_concentration_errors，每區每來源 ≤2、每區每分類 ≤2。
        try:
            from redesign_rules import zone_concentration_errors
            errors.extend(zone_concentration_errors(dict_stories))
        except Exception as exc:
            errors.append(f"來源／分類集中度檢查失敗：{exc}")

    # Legacy 7-story editions only generate news-1..7; new editions
    # must ship all six pages plus one page per story (news-1..N).
    required = [n for n in REQUIRED_FILES
                if not (n.startswith("news-") and n.endswith(".html"))]
    required += [f"news-{i}.html" for i in range(1, len(stories) + 1)]
    for name in required:
        target = dist / name
        if not target.is_file() or target.stat().st_size == 0:
            errors.append(f"dist 缺少或空白：{name}")

    fallback_actual = sum(
        1 for story in stories
        if isinstance(story, dict) and story.get("isFallback")
    )

    if int(data.get("fallbackCount") or 0) != fallback_actual:
        errors.append(
            f"fallbackCount={data.get('fallbackCount')} "
            f"與實際補位 {fallback_actual} 不一致"
        )

    if fallback_actual > 6:
        errors.append(f"補位 {fallback_actual} 則超過上限 6 則")

    updated_raw = str(data.get("updatedAt") or "").strip()

    if not updated_raw:
        errors.append("news.json 缺少 updatedAt")
    else:
        updated_at = _parse_time(updated_raw)

        if updated_at is None:
            errors.append(
                f"news.json updatedAt 格式錯誤或缺少時區：{updated_raw}"
            )
        else:
            current = now or datetime.now(timezone.utc)
            age = current - updated_at

            if age < timedelta(minutes=-10):
                errors.append(f"news.json updatedAt 是未來時間：{updated_raw}")
            elif (
                max_age_minutes is not None
                and age > timedelta(minutes=max_age_minutes)
            ):
                errors.append(
                    f"news.json updatedAt 不是本次更新（{updated_raw}，"
                    f"距今 {age.total_seconds() / 60:.0f} 分鐘，"
                    f"上限 {max_age_minutes:.0f} 分鐘）"
                )
            elif age > timedelta(hours=24):
                warnings.append(
                    f"news.json updatedAt 距今超過 24 小時：{updated_raw}"
                )

    for story in stories:
        if not isinstance(story, dict):
            errors.append("news.json 有非物件的新聞項目")
            continue

        for field in (
            "title", "summary", "content",
            "category", "source",
        ):
            if not story.get(field):
                errors.append(
                    f"新聞 {story.get('id', '?')} 缺少欄位 {field}"
                )
        if not (story.get("url") or (story.get("source") or {}).get("url")):
            errors.append(f"新聞 {story.get('id', '?')} 缺少欄位 url")

    _ga_raw = os.environ.get("GA_MEASUREMENT_ID", "").strip()
    ga_id = "" if "GA_MEASUREMENT_ID" not in os.environ else (_ga_raw if re.fullmatch(r"G-[A-Z0-9]+", _ga_raw) and _ga_raw != "G-XXXXXXXXXX" else "G-5TQD846Z7R")

    for html_file in sorted(dist.glob("*.html")):
        html_text = html_file.read_text(
            encoding="utf-8",
            errors="replace",
        )

        if "<title>" not in html_text:
            errors.append(f"{html_file.name} 缺少 <title>")

        if "\ufffd" in html_text:
            errors.append(f"{html_file.name} 含亂碼替代字元")

        for ref in re.findall(
            r'(?:href|src)="([^"]+)"',
            html_text,
        ):
            if ref.startswith((
                "http://", "https://", "mailto:",
                "data:", "//", "javascript:",
            )):
                continue

            target = _resolve_local_ref(ref, dist)

            if target is not None and not target.exists():
                errors.append(
                    f"{html_file.name} 連結指向不存在檔案：{ref}"
                )

        if ga_id and "googletagmanager.com/gtag" not in html_text:
            errors.append(f"{html_file.name} 缺少 GA 代碼")

    index = dist / "index.html"

    if index.is_file():
        html_text = index.read_text(
            encoding="utf-8",
            errors="replace",
        )

        if "watermark" not in html_text:
            errors.append("index.html 缺少浮水印")

        for marker in SOCIAL_MARKERS:
            if marker not in html_text:
                errors.append(f"index.html 缺少社群連結 {marker}")
        if not _has_valid_instagram_link(html_text):
            errors.append("index.html 缺少正確 Instagram 連結 instagram.com/transbrief")

        if "yesterday.html" not in html_text:
            errors.append("index.html 缺少昨日短片連結 yesterday.html")

    # Voice is browser TTS: every playlist track must carry bilingual text
    # and no page may reference retired mp3 audio.
    for html_file in sorted(dist.glob("*.html")):
        text = html_file.read_text(encoding="utf-8", errors="replace")
        if "assets/audio/" in text or ".mp3" in text:
            errors.append(f"{html_file.name} 仍引用已退役 mp3 音檔")
    if index.is_file():
        m = re.search(r'id="playlist-data">(.*?)</script>', html_text, re.S)
        if not m:
            errors.append("index.html 缺少 playlist-data 語音資料")
        else:
            try:
                playlist = json.loads(m.group(1))
            except json.JSONDecodeError:
                playlist = []
                errors.append("playlist-data 不是有效 JSON")
            if len(playlist) != len(stories):
                errors.append(f"playlist 則數 {len(playlist)} != 新聞則數 {len(stories)}")
            for i, track in enumerate(playlist, 1):
                if not track.get("zhText") or not track.get("enText"):
                    errors.append(f"playlist 第{i}則缺少中英文語音文字")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument("--dist", default="dist")
    parser.add_argument("--news", default="news.json")
    parser.add_argument(
        "--max-age-minutes",
        type=float,
        default=None,
        help="新聞更新流程使用：updatedAt 超過此分鐘數視為非本次更新",
    )

    args = parser.parse_args()

    errors, warnings = check(
        Path(args.dist),
        Path(args.news),
        max_age_minutes=args.max_age_minutes,
    )

    for warning in warnings:
        print(f"WARN: {warning}")

    summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()

    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(
                    f"- check_build：錯誤 {len(errors)}、"
                    f"警告 {len(warnings)}\n"
                )
                for item in warnings:
                    fh.write(f"  - {item}\n")
        except OSError:
            pass

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)

        print(
            f"FAIL: check_build 發現 {len(errors)} 個錯誤，保留上一版",
            file=sys.stderr,
        )
        return 1

    print("PASS: check_build 全部通過")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
