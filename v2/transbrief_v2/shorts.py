"""階段7：短片系統（選題/腳本/字幕/封面/背景/旁白/影片/發布介面）。

只做系統與介面：不正式發布、不接新 TTS/素材服務。
硬規則：降級版不做短片（初手版 PR #30 明文規定，B7）——版次任一則
generationMode=template_fallback 即整版擋下，入口 plan_day 明文檢查。
規則：台灣/國際分開；19:00 台灣先、20:00 國際；4 支影片 6 則貼文；
完整版 3 則講完（YouTube），引流版最強 1 則留懸念（FB/IG），
畫面與旁白不得出現製作術語；第一幀即封面；字幕中文上英文下約52px、
65-77% 安全區；自然台灣男聲，不用女聲/中國大陸男聲；30-45 秒。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping, Protocol, Sequence

BRAND = "譯界簡報 TransBrief"
SITE_URL = "https://transbriefdaily.github.io/NEWS/"
BANNED_TERMS = ("留一半", "只講一半", "答案", "引流版", "完整版", "漏斗", "funnel", "製作術語")
SCHEDULE = {"taiwan": "19:00", "international": "20:00"}


class ShortBlocked(Exception):
    pass


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text).lower())


def score_story(story: Mapping[str, Any]) -> int:
    """9-10 直接影響、7-8 明確傳導、5-6 間接、<5 不選、<6 不湊數。"""
    base = int(story.get("importance", 0)) * 2
    impact = story.get("impact") or {}
    if not impact.get("relevant"):
        return min(base, 4)
    kind = impact.get("kind")
    if kind in ("local", "direct"):
        base += 1
    elif kind == "indirect":
        base -= 1
    return max(0, min(10, base))


def select_zone(stories: Sequence[Mapping[str, Any]], used_titles: Sequence[str] = (),
                used_story_ids: Sequence[str] = (), continuing_ids: Sequence[str] = (),
                count: int = 3) -> list[Mapping[str, Any]]:
    used_t = {_norm(t) for t in used_titles}
    used_i, cont = set(used_story_ids), set(continuing_ids)
    ranked = sorted(stories, key=lambda s: (-score_story(s), str(s.get("storyId"))))
    picked = []
    for s in ranked:
        if score_story(s) < 6:
            continue  # 不湊數
        if _norm(s["title"]["zh"]) in used_t and s["storyId"] not in cont:
            continue
        if s["storyId"] in used_i and s["storyId"] not in cont:
            continue
        picked.append(s)
        if len(picked) == count:
            return picked
    raise ShortBlocked(f"合格新聞不足 {count} 則（{len(picked)}），不降低門檻湊數")


def _big_number(story: Mapping[str, Any]) -> str:
    m = re.search(r"\d+(?:\.\d+)?\s*(?:%|億|萬|元|人|天|年|倍)?", story["title"]["zh"] + story["summary"]["zh"])
    return m.group(0).strip() if m else story["title"]["zh"][:8]


def _segment(kind: str, zh: str, en: str, story_id: str = "") -> dict[str, Any]:
    return {"kind": kind, "zh": zh, "en": en, "storyId": story_id}


def build_full_script(zone: str, stories: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if len(stories) != 3:
        raise ShortBlocked("完整版必須 3 則")
    segs = [_segment("hook", f"{_big_number(stories[0])}，今天{'台灣' if zone=='taiwan' else '國際'}三則重點一次看懂。",
                     "Three key stories, explained in full.")]
    for i, s in enumerate(stories):
        segs.append(_segment("story", f"{s['title']['zh']}。{s['summary']['zh']}",
                             f"{s['title']['en']}. {s['summary']['en']}", s["storyId"]))
        impact = (s.get("impact") or {}).get("zh", "")
        if impact:
            segs.append(_segment("impact", impact, (s.get("impact") or {}).get("en", ""), s["storyId"]))
        if i == 0:
            segs.append(_segment("question", "你覺得這件事會影響到你嗎？留言告訴我們。",
                                 "Will this affect you? Tell us in the comments."))
    segs.append(_segment("loop", "每天一分鐘，看懂新聞對台灣的影響，明天同一時間見。",
                         "One minute a day to understand the impact on Taiwan."))
    return _finish_script(zone, "full", stories, segs)


def build_funnel_script(zone: str, story: Mapping[str, Any]) -> dict[str, Any]:
    # 細緻但不講透：講背景與關鍵數字，結尾留懸念導回網站，不出現製作術語。
    segs = [
        _segment("hook", f"{_big_number(story)}，這件事為什麼重要？", "Why does this matter?"),
        _segment("story", f"{story['title']['zh']}。{story['summary']['zh']}",
                 f"{story['title']['en']}. {story['summary']['en']}", story["storyId"]),
        _segment("question", "你猜接下來會怎麼發展？留言告訴我們。",
                 "What do you think happens next? Tell us below."),
        _segment("loop", f"後續發展與對台灣的影響，完整十四則在{BRAND}網站，連結在簡介。",
                 "Full coverage is on our website, link in bio.", story["storyId"]),
    ]
    return _finish_script(zone, "funnel", [story], segs)


def _finish_script(zone: str, kind: str, stories: Sequence[Mapping[str, Any]],
                   segs: list[dict[str, Any]]) -> dict[str, Any]:
    text = "".join(s["zh"] for s in segs)
    for term in BANNED_TERMS:
        if term.lower() in text.lower() or any(term.lower() in s["en"].lower() for s in segs):
            raise ShortBlocked(f"腳本含製作術語：{term}")
    est = round(0.8 + len(text) / 5.2, 1)  # 約0.8秒開頭停頓＋自然語速估計
    return {"zone": zone, "kind": kind, "storyIds": [s["storyId"] for s in stories],
            "title": stories[0]["title"]["zh"], "segments": segs,
            "openingPauseSeconds": 0.8, "estimatedSeconds": est,
            "durationOk": 30 <= est <= 45}


def make_subtitle_cues(script: Mapping[str, Any]) -> list[dict[str, Any]]:
    cues, t = [], float(script["openingPauseSeconds"])
    for seg in script["segments"]:
        dur = max(2.0, len(seg["zh"]) / 5.2)
        cues.append({"start": round(t, 2), "end": round(t + dur, 2),
                     "zh": seg["zh"], "en": seg["en"], "order": "zh_top_en_bottom",
                     "fontPx": 52, "safeZoneTopPct": 65, "safeZoneBottomPct": 77})
        t += dur
    return cues


def cover_spec(script: Mapping[str, Any]) -> dict[str, Any]:
    return {"firstFrameIsCover": True, "blackOpening": False,
            "bigText": _big_number({"title": {"zh": script["title"]}, "summary": {"zh": ""}}),
            "title": script["title"], "brand": BRAND,
            "setBeforePublish": {"youtube": "custom_thumbnail", "instagram": "cover_image",
                                 "facebook": "first_frame_as_cover"}}


def check_backgrounds(assets: Sequence[Mapping[str, Any]]) -> list[str]:
    errors = []
    if not 2 <= len(assets) <= 3:
        errors.append("背景需 2-3 張主題實景圖")
    for a in assets:
        if not a.get("bright") or not a.get("topicMatched") or not a.get("realScene"):
            errors.append("背景須明亮、主題相關、實景")
        if not a.get("commercialUse") or not a.get("licenseUrl"):
            errors.append("背景授權未驗證可商用")
        if a.get("hasText") or a.get("hasWatermark") or a.get("politicalOrCelebrityFace") or a.get("fakeDisasterScene"):
            errors.append("背景含文字/浮水印/政治名人臉/假災難圖")
        if not a.get("textContrastOk"):
            errors.append("文字與背景對比不足")
    return errors


def validate_voice(spec: Mapping[str, Any]) -> list[str]:
    errors = []
    if spec.get("gender") != "male":
        errors.append("旁白必須男聲，不用女聲")
    if spec.get("accent") != "taiwan":
        errors.append("旁白必須自然台灣男聲，不用中國大陸男聲")
    if not spec.get("commercialUse") or not spec.get("licenseVerified"):
        errors.append("TTS 授權未驗證可商用")
    return errors


TTS_LICENSE_CHECKLIST = ("官方條款可商用", "台灣男聲自然度試聽", "免費額度與超額行為",
                         "不綁卡不自動升級", "輸出檔可長期使用", "新服務需使用者批准")


class NarrationProvider(Protocol):
    def synthesize(self, text: str, voice: Mapping[str, Any]) -> bytes: ...


def ffmpeg_command(video: str, audio: str, subtitles: str, cover: str, out: str) -> list[str]:
    return ["ffmpeg", "-y", "-loop", "1", "-i", cover, "-i", video, "-i", audio,
            "-filter_complex",
            "[1:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            f"subtitles={subtitles}:force_style='FontSize=52,Alignment=2,MarginV=420'[v];"
            "[2:a]loudnorm=I=-14:TP=-1.5[a]",
            "-map", "[v]", "-map", "[a]", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart", out]


def check_render(probe: Mapping[str, Any]) -> list[str]:
    errors = []
    if (probe.get("width"), probe.get("height")) != (1080, 1920):
        errors.append("影片須 1080x1920 直式")
    if not 30 <= float(probe.get("durationSeconds", 0)) <= 45:
        errors.append("影片須 30-45 秒")
    if not probe.get("hasAudio") or not probe.get("firstFrameIsCover") or probe.get("blackOpening"):
        errors.append("聲音或第一幀封面異常")
    return errors


def assert_not_degraded(bundle: Mapping[str, Any]) -> None:
    """降級版明文禁令（初手版 PR #30，B7）：任一則 generationMode 為
    template_fallback 即整版不做短片；stockpile 補版不在此禁令內。"""
    if any(s.get("generationMode") == "template_fallback"
           for s in bundle.get("stories", [])):
        raise ShortBlocked(
            "降級版不做短片（初手版 PR #30 明文規定）：本版含降級模板故事，不產生短片計畫")


def plan_day(bundle: Mapping[str, Any], used_titles: Sequence[str] = (),
             used_story_ids: Sequence[str] = ()) -> dict[str, Any]:
    assert_not_degraded(bundle)
    by_id = {s["storyId"]: s for s in bundle["stories"]}
    videos, posts = [], []
    for zone, key in (("taiwan", "taiwanStoryIds"), ("international", "internationalStoryIds")):
        stories = [by_id[i] for i in bundle["edition"][key]]
        picked = select_zone(stories, used_titles, used_story_ids)
        full = build_full_script(zone, picked)
        funnel = build_funnel_script(zone, picked[0])
        videos += [{"zone": zone, "kind": "full", "script": full, "publishAt": SCHEDULE[zone],
                    "platforms": ["youtube"]},
                   {"zone": zone, "kind": "funnel", "script": funnel, "publishAt": SCHEDULE[zone],
                    "platforms": ["facebook", "instagram"]}]
        posts += [{"zone": zone, "kind": "full", "platform": "youtube", "publishAt": SCHEDULE[zone]},
                  {"zone": zone, "kind": "funnel", "platform": "facebook", "publishAt": SCHEDULE[zone]},
                  {"zone": zone, "kind": "funnel", "platform": "instagram", "publishAt": SCHEDULE[zone]}]
    return {"videos": videos, "posts": posts, "videoCount": len(videos), "postCount": len(posts)}


class ShortLedger:
    """已用標題/新聞清單、發布與成效紀錄（查重、發布後2天查成效、一次一變因）。"""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}

    def record(self, date: str, zone: str, kind: str, title: str,
               story_ids: Sequence[str], links: Mapping[str, str] | None = None) -> dict[str, Any]:
        key = f"{date}-{zone}-{kind}"
        if key in self.records:
            return {**self.records[key], "duplicate": True}
        for r in self.records.values():
            if _norm(r["title"]) == _norm(title):
                raise ShortBlocked("標題與之前短片重複")
        rec = {"key": key, "date": date, "zone": zone, "kind": kind, "title": title,
               "storyIds": list(story_ids), "links": dict(links or {}),
               "contentHash": hashlib.sha256(title.encode()).hexdigest()[:16],
               "performance": None, "duplicate": False}
        self.records[key] = rec
        return rec

    def used_titles(self) -> list[str]:
        return [r["title"] for r in self.records.values()]

    def used_story_ids(self) -> list[str]:
        return [i for r in self.records.values() for i in r["storyIds"]]

    def record_performance(self, key: str, stayed_to_watch: float, avg_viewed_seconds: float,
                           changed_variable: str) -> dict[str, Any]:
        rec = self.records[key]
        rec["performance"] = {"stayedToWatch": stayed_to_watch,
                              "avgViewedSeconds": avg_viewed_seconds,
                              "changedVariable": changed_variable, "checkAfterDays": 2}
        return rec


def check_package(pkg: Mapping[str, Any]) -> list[str]:
    """完整檢查：封面、第一幀、字幕安全區、聲音、背景授權、製作術語、重複。"""
    errors: list[str] = []
    script = pkg["script"]
    cover = pkg.get("cover") or {}
    if not cover.get("firstFrameIsCover") or cover.get("blackOpening") or not cover.get("bigText"):
        errors.append("封面/第一幀異常")
    for cue in pkg.get("cues", []):
        if cue["order"] != "zh_top_en_bottom" or cue["fontPx"] < 48:
            errors.append("字幕順序或字級異常")
        if not (65 <= cue["safeZoneTopPct"] and cue["safeZoneBottomPct"] <= 77):
            errors.append("字幕超出 65-77% 安全區")
    errors += validate_voice(pkg.get("voice") or {})
    errors += check_backgrounds(pkg.get("backgrounds") or [])
    errors += check_render(pkg.get("probe") or {})
    text = "".join(s["zh"] + s["en"] for s in script["segments"])
    if any(t.lower() in text.lower() for t in BANNED_TERMS):
        errors.append("含製作術語")
    if _norm(script["title"]) in {_norm(t) for t in pkg.get("usedTitles", [])}:
        errors.append("標題重複")
    return errors


def check_twice(pkg: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    return check_package(pkg), check_package(pkg)
