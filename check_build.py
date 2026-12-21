#!/usr/bin/env python3
"""Post-build checks for TransBrief (standard library only).

Runs after `npm run build`, before commit/deploy.  Errors exit 1 so the
previous edition stays live; missing audio only warns (narration must
not block publishing).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

REQUIRED_FILES = [
    "index.html", "impact.html", "support.html", "yesterday.html",
    "404.html", "feed.xml", "sitemap.xml", "robots.txt", "news.json",
    "app.js", "styles.css",
] + [f"news-{i}.html" for i in range(1, 8)]

SOCIAL_MARKERS = ("youtube.com/@TransBriefDaily", "facebook.com/profile.php?id=61597968384284",
                  "instagram.com/transbrief")


def check(dist: Path, news_path: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    for name in REQUIRED_FILES:
        target = dist / name
        if not target.is_file() or target.stat().st_size == 0:
            errors.append(f"dist 缺少或空白：{name}")
    try:
        data = json.loads(news_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return errors + [f"news.json 無法讀取：{exc}"], warnings
    stories = data.get("newsList") or data.get("stories") or []
    if len(stories) != 7:
        errors.append(f"news.json 必須 7 則，目前 {len(stories)} 則")
    fallback_actual = sum(1 for s in stories if isinstance(s, dict) and s.get("isFallback"))
    if int(data.get("fallbackCount") or 0) != fallback_actual:
        errors.append(f"fallbackCount={data.get('fallbackCount')} 與實際補位 {fallback_actual} 不一致")
    if fallback_actual > 3:
        errors.append(f"補位 {fallback_actual} 則超過上限 3 則")
    if not str(data.get("updatedAt") or "").strip():
        errors.append("news.json 缺少 updatedAt")
    for story in stories:
        if not isinstance(story, dict):
            errors.append("news.json 有非物件的新聞項目")
            continue
        for field in ("title", "summary", "content", "category", "source", "url"):
            if not story.get(field):
                errors.append(f"新聞 {story.get('id', '?')} 缺少欄位 {field}")
    ga_id = os.environ.get("GA_MEASUREMENT_ID", "").strip()
    for html_file in sorted(dist.glob("*.html")):
        text = html_file.read_text(encoding="utf-8", errors="replace")
        if "<title>" not in text:
            errors.append(f"{html_file.name} 缺少 <title>")
        if "\ufffd" in text:
            errors.append(f"{html_file.name} 含亂碼替代字元")
        for ref in re.findall(r'(?:href|src)="([^"#]+)"', text):
            if ref.startswith(("http://", "https://", "mailto:", "data:", "//")):
                continue
            local = ref.split("?")[0].split("#")[0]
            if local and not (dist / local).exists():
                errors.append(f"{html_file.name} 連結指向不存在檔案：{ref}")
        if ga_id and "googletagmanager.com/gtag" not in text:
            errors.append(f"{html_file.name} 缺少 GA 代碼")
    index = dist / "index.html"
    if index.is_file():
        text = index.read_text(encoding="utf-8", errors="replace")
        if "watermark" not in text:
            errors.append("index.html 缺少浮水印")
        for marker in SOCIAL_MARKERS:
            if marker not in text:
                errors.append(f"index.html 缺少社群連結 {marker}")
    audio_dir = dist / "assets" / "audio"
    mp3s = list(audio_dir.glob("*.mp3")) if audio_dir.is_dir() else []
    nonempty = [f for f in mp3s if f.stat().st_size > 0]
    if len(nonempty) < len(mp3s) or not nonempty:
        warnings.append(f"音檔警告：assets/audio 有 {len(nonempty)}/{len(mp3s)} 個非空 MP3（不擋發布）")
    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", default="dist")
    parser.add_argument("--news", default="news.json")
    args = parser.parse_args()
    errors, warnings = check(Path(args.dist), Path(args.news))
    for warning in warnings:
        print(f"WARN: {warning}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(f"- check_build：錯誤 {len(errors)}、警告 {len(warnings)}\n")
                for item in warnings:
                    fh.write(f"  - {item}\n")
        except OSError:
            pass
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"FAIL: check_build 發現 {len(errors)} 個錯誤，保留上一版", file=sys.stderr)
        return 1
    print("PASS: check_build 全部通過")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
