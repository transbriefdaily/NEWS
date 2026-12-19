#!/usr/bin/env python3
"""Generate free Edge TTS narration files for the current TransBrief edition."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import edge_tts

ROOT = Path(__file__).resolve().parent
NEWS_PATH = ROOT / "news.json"
AUDIO_DIR = ROOT / "assets" / "audio"
ZH_VOICE = "zh-TW-HsiaoChenNeural"
EN_VOICE = "en-US-AriaNeural"


def clean_text(value: object) -> str:
    return " ".join(str(value or "").replace("奈洛بي", "奈洛比").split())


async def synthesize(text: str, voice: str, output: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="-5%", pitch="0Hz")
    await communicate.save(str(output))


async def main() -> None:
    data = json.loads(NEWS_PATH.read_text(encoding="utf-8"))
    stories = data.get("newsList", [])
    if not isinstance(stories, list) or len(stories) != 7:
        raise RuntimeError("news.json 必須包含 7 則新聞，才能產生旁白")

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for index, story in enumerate(stories, 1):
        title = story.get("title", {})
        content = story.get("content", {})
        zh = clean_text(f"{title.get('zh', '')}。{content.get('zh', '')}")
        en = clean_text(f"{title.get('en', '')}. {content.get('en', '')}")
        await synthesize(zh, ZH_VOICE, AUDIO_DIR / f"news-{index}-zh.mp3")
        await synthesize(en, EN_VOICE, AUDIO_DIR / f"news-{index}-en.mp3")
        print(f"PASS: news-{index} audio generated")


if __name__ == "__main__":
    asyncio.run(main())
