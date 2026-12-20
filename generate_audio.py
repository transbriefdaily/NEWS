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
_SEM = asyncio.Semaphore(4)
async def make(text: str, voice: str, output: Path) -> None:
    async with _SEM:
        await edge_tts.Communicate(text=text, voice=voice, rate="-5%", pitch="+0Hz").save(str(output))
async def main() -> None:
    data = json.loads((ROOT / "news.json").read_text(encoding="utf-8"))
    stories = data.get("newsList", [])
    if len(stories) != 7:
        raise RuntimeError("news.json 必須包含 7 則新聞")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    impact = data.get("taiwanImpact") or {}
    impact_en = data.get("taiwanImpactEn") or {}
    # Match the page: sections labelled no-link are hidden there, so
    # the narration must not read them either.
    visible = [k for k in ("security", "energy", "finance", "tech")
               if not str(impact.get(k, "")).startswith("【無直接關聯】")]
    zh_impact = "台灣視角。" + "。".join(str(impact.get(k, "")) for k in visible) + "。結語。" + str(impact.get("conclusion", ""))
    en_impact = "Taiwan lens. " + " ".join(str(impact_en.get(k, "")) for k in visible) + " Conclusion. " + str(impact_en.get("conclusion", ""))
    jobs = [
        make(clean(zh_impact), ZH_VOICE, AUDIO_DIR / "impact-zh.mp3"),
        make(clean(en_impact), EN_VOICE, AUDIO_DIR / "impact-en.mp3"),
    ]
    for index, story in enumerate(stories, 1):
        title = story.get("title", {})
        content = story.get("content", {})
        jobs.append(make(clean(f"{title.get('zh', '')}。{content.get('zh', '')}"), ZH_VOICE, AUDIO_DIR / f"news-{index}-zh.mp3"))
        jobs.append(make(clean(f"{title.get('en', '')}. {content.get('en', '')}"), EN_VOICE, AUDIO_DIR / f"news-{index}-en.mp3"))
    await asyncio.gather(*jobs)
    print(f"PASS: audio {len(jobs)} files")
if __name__ == "__main__":
    asyncio.run(main())
