#!/usr/bin/env python3
from __future__ import annotations
import asyncio, json
from pathlib import Path
import edge_tts
ROOT = Path(__file__).resolve().parent
AUDIO_DIR = ROOT / "assets" / "audio"
ZH_VOICE = "zh-TW-HsiaoChenNeural"
EN_VOICE = "en-US-AriaNeural"
def clean(value: object) -> str:
    return " ".join(str(value or "").replace("奈洛بي", "奈洛比").split())
async def make(text: str, voice: str, output: Path) -> None:
    await edge_tts.Communicate(text=text, voice=voice, rate="-5%", pitch="0Hz").save(str(output))
async def main() -> None:
    data = json.loads((ROOT / "news.json").read_text(encoding="utf-8"))
    stories = data.get("newsList", [])
    if len(stories) != 7:
        raise RuntimeError("news.json 必須包含 7 則新聞")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for index, story in enumerate(stories, 1):
        title = story.get("title", {})
        content = story.get("content", {})
        await make(clean(f"{title.get('zh', '')}。{content.get('zh', '')}"), ZH_VOICE, AUDIO_DIR / f"news-{index}-zh.mp3")
        await make(clean(f"{title.get('en', '')}. {content.get('en', '')}"), EN_VOICE, AUDIO_DIR / f"news-{index}-en.mp3")
        print(f"PASS: audio news-{index}")
if __name__ == "__main__":
    asyncio.run(main())
