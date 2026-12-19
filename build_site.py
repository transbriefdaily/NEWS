#!/usr/bin/env python3
"""Render the multi-page, SEO-friendly TransBrief news site from news.json."""
from __future__ import annotations

import html
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from validate_news import validate

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "news.json"
SCRIPT_PATH = ROOT / "script.txt"
OUTPUT_PATH = ROOT / "index.html"
GA_MEASUREMENT_ID = "G-XXXXXXXXXX"
TAIPEI = ZoneInfo("Asia/Taipei")
ORDINALS = (
    "第一則",
    "第二則",
    "第三則",
    "第四則",
    "第五則",
    "第六則",
    "第七則",
)
TOTAL_PAGES = 9
SEO_KEYWORDS = "全球新聞,繁體中文新聞,台灣影響,國際新聞摘要,新聞旁白"
PUBLIC_ORIGIN = "https://transbriefdaily.github.io/NEWS/"


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def paragraphs(value: str) -> str:
    normalized = str(value).replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", normalized)
    return "".join(f"<p>{esc(block.strip())}</p>" for block in blocks if block.strip())


def speech_paragraphs(value: str) -> str:
    normalized = str(value).replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", normalized)
    rendered = []

    for block in blocks:
        text = block.strip()
        if text:
            rendered.append(
                f'<p><span class="speech-text">{esc(text)}</span></p>'
            )

    return "".join(rendered)


def speech_inline(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip()
    return f'<span class="speech-text">{esc(text)}</span>'

def analytics_tag() -> str:
    if not re.fullmatch(r"G-[A-Z0-9]+", GA_MEASUREMENT_ID) or GA_MEASUREMENT_ID == "G-XXXXXXXXXX":
        return "<script>window.TRANSBRIEF_GA_ENABLED = false;</script><!-- GA4 disabled until a real measurement ID is configured. -->"
    measurement_id = esc(GA_MEASUREMENT_ID)
    return f'''<script>window.TRANSBRIEF_GA_ENABLED = true;</script>
<script async src="https://www.googletagmanager.com/gtag/js?id={measurement_id}"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag() {{ dataLayer.push(arguments); }}
  gtag('js', new Date());
  gtag('config', '{measurement_id}');
</script>'''


def format_taipei_time(value: object) -> str:
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=TAIPEI)
        return parsed.astimezone(TAIPEI).strftime("%Y/%m/%d %H:%M（台灣時間）")
    except (TypeError, ValueError):
        return text


def nav(active: str) -> str:
    items = [("home", "index.html", "首頁")]
    items.extend((f"news-{idx}", f"news-{idx}.html", ORDINALS[idx - 1]) for idx in range(1, 8))
    items.append(("impact", "impact.html", "台灣影響"))
    links = []
    for key, href, label in items:
        current = ' aria-current="page"' if active == key else ""
        state = " active" if active == key else ""
        links.append(f'<a class="nav-link{state}"{current} href="{href}">{label}</a>')
    return "".join(links)


def narration_panel(zh: str, en: str, prefix: str, include_raw: bool = False, show_caption: bool = True, source_url: str = "", source_name: str = "") -> str:
    raw = ""
    if include_raw:
        raw_script = SCRIPT_PATH.read_text(encoding="utf-8")
        raw = f'<details class="narration-source"><summary>查看 script.txt 原始旁白稿</summary><pre>{esc(raw_script)}</pre></details>'
    zh_caption = "<span>中文旁白</span>" if show_caption else ""
    en_caption = "<span>English narration</span>" if show_caption else ""
    source_button = f'<a class="narration-source-button" href="{esc(source_url)}" target="_blank" rel="noopener noreferrer">↗ 查看{esc(source_name or "原始來源")}</a>' if source_url else ""
    return f'''<section class="narration" aria-labelledby="{prefix}-title">
  <div class="narration-heading"><div><p class="eyebrow" id="{prefix}-title">LISTENING DESK · 旁白導聽</p><p class="narration-note">內建語音・中文／English</p></div><span class="narration-live" id="speech-status" role="status" aria-live="polite">尚未播放</span></div>
  <div class="narration-grid">
    <article class="narration-card"><div class="narration-card-head"><span class="language-tag">繁體中文</span>{zh_caption}</div><p class="narration-text" id="{prefix}-zh">{esc(zh)}</p><div class="narration-actions"><button type="button" data-speak-target="{prefix}-zh" data-speak-lang="zh-TW">▶ 中文</button></div></article>
    <article class="narration-card narration-card-en"><div class="narration-card-head"><span class="language-tag">English</span>{en_caption}{source_button}</div><p class="narration-text" id="{prefix}-en" lang="en">{esc(en)}</p><div class="narration-actions"><button type="button" data-speak-target="{prefix}-en" data-speak-lang="en-US">▶ 英文</button></div></article>
  </div>
{raw}
</section>'''


def page_shell(title: str, description: str, body: str, active: str, path: str, edition_date: str) -> str:
    public_url = PUBLIC_ORIGIN if path == "/" else f"{PUBLIC_ORIGIN}{path.lstrip('/')}"
    public_image_url = f"{PUBLIC_ORIGIN}assets/images/icon-256.webp"
    og_type = "website" if active in {"home", "support"} else "article"
    organization_json = json.dumps(
        {"@context": "https://schema.org", "@type": "NewsMediaOrganization", "name": "譯界簡報 TransBrief", "url": PUBLIC_ORIGIN},
        ensure_ascii=False,
    )
    support_strip = '' if active == "support" else '<div class="page-support"><a class="support-button" href="support.html">支持譯界簡報 ↗</a></div>'
    return f'''<!doctype html>
<html lang="zh-Hant"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#071120"><meta name="color-scheme" content="dark light">
<title>{esc(title)}</title><meta name="description" content="{esc(description)}"><meta name="keywords" content="{SEO_KEYWORDS}"><link rel="canonical" href="{public_url}">
<link rel="icon" href="assets/images/icon-128.webp" type="image/webp"><meta property="og:type" content="{og_type}"><meta property="og:url" content="{public_url}"><meta property="og:site_name" content="譯界簡報 TransBrief"><meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(description)}"><meta property="og:image" content="{public_image_url}"><meta property="og:image:alt" content="譯界簡報 TransBrief 標誌">
<meta name="twitter:card" content="summary"><meta name="twitter:title" content="{esc(title)}"><meta name="twitter:description" content="{esc(description)}"><meta name="twitter:image" content="{public_image_url}">
<link rel="stylesheet" href="styles.min.css"><script type="application/ld+json">{organization_json}</script>{analytics_tag()}
</head><body><a class="skip-link" href="#main">跳至主要內容</a>
<header class="site-header"><div class="wrap header-inner"><a class="brand" href="index.html"><span class="seal">譯</span><span><strong>譯界簡報</strong><small>TRANSBRIEF · GLOBAL NEWS IN CHINESE</small></span></a><nav class="site-nav" aria-label="主要導覽">{nav(active)}</nav><div class="edition"><b>DAILY EDITION</b><span>每日更新三次 · 台灣時間 07:00、12:00、18:00</span></div></div></header><div class="watermark" aria-hidden="true"><picture><source type="image/webp" srcset="assets/images/transbrief-watermark-90.webp 90w, assets/images/transbrief-watermark-180.webp 180w, assets/images/transbrief-watermark-360.webp 360w" sizes="(max-width: 520px) 58px, 78px"><img src="assets/images/transbrief-watermark-180.png" srcset="assets/images/transbrief-watermark-180.png 180w" sizes="(max-width: 520px) 58px, 78px" width="180" height="176" loading="lazy" decoding="async" alt="TransBrief 譯界簡報 Logo 浮水印"></picture></div>
<main id="main" class="wrap">{body}{support_strip}</main>
<footer class="site-footer"><div class="wrap"><strong>譯界簡報 TransBrief</strong><p>內容以繁體中文整理開放授權資料，資料每日 07:00、12:00 與 18:00（台灣時間）更新。若發現錯誤，請先以原始來源為準。</p><p class="footer-meta">資料版次：{esc(edition_date)} · 本頁為預覽版本</p></div></footer><script src="app.min.js" defer></script></body></html>'''


def story_scripts(item: dict, idx: int) -> tuple[str, str]:
    zh = f'第{idx}則：{item["title"]["zh"]}。{item["content"]["zh"]}'
    en = f'Story {idx}: {item["title"]["en"]}. {item["content"]["en"]}'
    return zh, en


def summary_panel(item: dict, prefix: str, idx: int) -> str:
    label = ORDINALS[idx - 1]
    return f'''<div class="summary-panel" aria-label="中英文摘要"><div class="summary-language"><span class="summary-label">{label}摘要</span><p id="{prefix}-summary-zh">{esc(item["summary"]["zh"])}</p><button type="button" class="summary-speak" data-speak-target="{prefix}-summary-zh" data-speak-lang="zh-TW">▶ 中文摘要</button></div><div class="summary-language summary-language-en" lang="en"><span class="summary-label">English summary</span><p id="{prefix}-summary-en">{esc(item["summary"]["en"])}</p><button type="button" class="summary-speak" data-speak-target="{prefix}-summary-en" data-speak-lang="en-US">▶ English summary</button></div></div>'''


def inline_speech_button(target: str, language: str) -> str:
    label = "中文" if language == "zh-TW" else "English"
    return f'<button type="button" class="inline-speech" data-speak-target="{esc(target)}" data-speak-lang="{esc(language)}">▶ {label}</button>'


def render_home(data: dict) -> str:
    quick_cards = []
    for idx, item in enumerate(data["newsList"], 1):
        quick_cards.append(f'''<article class="quick-story"><div class="quick-story-number">{ORDINALS[idx - 1]}</div><div><p class="story-kicker">{esc(item["category"]["zh"])}</p><h3><a href="news-{idx}.html">{esc(item["title"]["zh"])}</a></h3>{summary_panel(item, f"home-{idx}", idx)}<a class="read-more" href="news-{idx}.html">閱讀{ORDINALS[idx - 1]}新聞 ↗</a></div></article>''')
    body = f'''<section class="page-kicker home-page-kicker"><span>第 1／{TOTAL_PAGES} 頁</span><span>首頁</span></section><section class="hero"><p class="eyebrow">TRANSBRIEF · 雙語摘要導讀</p><h1>{esc(data["hook"])}</h1><div class="meta"><span>最後更新：{esc(data["updatedAt"])}</span></div></section>
<section class="home-brief-note"><span>首頁導讀</span><p>首頁只保留摘要與入口，完整旁白放在各則新聞頁，最後一頁整理台灣視角與在地影響。</p></section><section class="section-head home-section-head"><p class="eyebrow">QUICK BRIEF · 首頁速覽</p><h2 id="stories-title">先看摘要，<em>再逐頁深入。</em></h2></section><section class="quick-stories" aria-labelledby="stories-title">{"".join(quick_cards)}</section>
<nav class="page-pagination home-pagination" aria-label="首頁分頁導覽"><span>第 1／{TOTAL_PAGES} 頁</span><a href="news-1.html">下一頁 →</a></nav>'''
    return page_shell("TransBrief 譯界簡報｜全球新聞與台灣影響速覽｜每日更新", "TransBrief 譯界簡報以繁體中文整理全球焦點新聞，提供中英文摘要、完整新聞內容、瀏覽器語音朗讀與台灣安全、能源、金融及科技供應鏈影響分析。", body, "home", "/", data["editionDate"])


def render_story(data: dict, idx: int, item: dict) -> str:
    zh, en = story_scripts(item, idx)
    source = item["source"]
    page_no = idx + 1
    story_narration = ""
    zh_speech = inline_speech_button(f"story-{idx}-zh", "zh-TW")
    en_speech = inline_speech_button(f"story-{idx}-en", "en-US")
    body = f'''<section class="page-kicker"><a href="index.html">首頁</a><span>／</span><span>第 {page_no}／{TOTAL_PAGES} 頁</span><span>· {ORDINALS[idx - 1]}</span></section><section class="story-page-head"><p class="eyebrow">GLOBAL STORY {idx:02d} · {esc(item["category"]["zh"])}</p><h1>{esc(item["title"]["zh"])}</h1>{summary_panel(item, f"story-{idx}", idx)}<div class="meta"><span>來源：{esc(source["name"])}</span><span>{esc(format_taipei_time(source["publishedAt"]))}</span></div></section>
{story_narration}<article class="story-content"><section class="language-section"><p class="eyebrow">CHINESE EDITION · 中文編譯</p><h2>{esc(item["title"]["zh"])}</h2><div class="article-block" id="story-{idx}-zh">{speech_paragraphs(item["content"]["zh"])}</div>{zh_speech}</section><section class="language-section english-section" lang="en"><p class="eyebrow">ENGLISH EDITION · 英文對照</p><h2>{esc(item["title"]["en"])}</h2><div class="article-block" id="story-{idx}-en">{speech_paragraphs(item["content"]["en"])}</div>{en_speech}</section><footer class="story-source"><span>編譯更新：{esc(format_taipei_time(source["accessedAt"]))}</span><a class="source-link" href="{esc(source["url"])}" rel="noopener noreferrer" target="_blank">{esc(source["name"])} · 閱讀原文 ↗</a>{f'<small>授權：<a href="{esc(source["licenseUrl"])}" target="_blank" rel="noopener noreferrer">{esc(source["license"])}</a> · 署名：{esc(source["attribution"])}</small>' if source.get("license") else ''}</footer></article>
<nav class="page-pagination" aria-label="新聞分頁導覽"><a href="{'index.html' if idx == 1 else f'news-{idx - 1}.html'}">← {'首頁' if idx == 1 else ORDINALS[idx - 2]}</a><span>第 {page_no}／{TOTAL_PAGES} 頁</span><a href="{'news-2.html' if idx == 1 else ('impact.html' if idx == 7 else f'news-{idx + 1}.html')}">{'下一則 →' if idx < 7 else '前往最後一頁 →' if idx == 5 else '下一頁 →'}</a></nav>'''
    return page_shell(f"譯界簡報｜{ORDINALS[idx - 1]} {item['title']['zh']}", item["summary"]["zh"], body, f"news-{idx}", f"/news-{idx}.html", data["editionDate"])


def render_impact(data: dict) -> str:
    impact = data["taiwanImpact"]
    english = {
    "security": "The U.S. State Department statement concerns immigration, diplomatic and national-security measures involving certain Somali nationals. For Taiwan, it is useful as a reference for how the United States applies immigration and national-security authorities to cross-border issues, but there is no evidence that it directly changes Taiwan's immigration or security policy.",
    "energy": "Today's five stories do not directly report changes in energy prices, electricity supply or Taiwan's energy policy. NASA's deep-space propulsion and cryogenic-fluid research may have long-term technical value, but it does not support an immediate conclusion about Taiwan's electricity prices or energy supply.",
    "finance": "NASA's SmallSat technology partnership shows how public research institutions continue to support aerospace development through collaboration. Taiwan's space-component suppliers and research institutions may use it to monitor international partnership opportunities, but there is no evidence that Taiwanese companies have already received orders or investment from this program.",
    "tech": "NASA's tilt-wing test data and single-photon quantum-communications experiment involve advanced air mobility and secure communications. Taiwan can monitor related testing standards, supply-chain needs and research opportunities, but these developments are technology trends rather than confirmed short-term business opportunities.",
    "conclusion": "Today's stories cover U.S. immigration and national-security policy, advanced aviation, SmallSat technology, deep-space propulsion and quantum communications. For Taiwan, the clearest areas to monitor are international technology cooperation and security-policy trends. Further policy, funding and market data are needed before drawing stronger conclusions about energy, finance or industry.",
}
    cards = "".join(f'<article class="impact-card"><span>{label}</span><h3 id="impact-{key}-zh">{speech_inline(impact[key])}</h3>{inline_speech_button(f"impact-{key}-zh", "zh-TW")}<div class="impact-english" lang="en"><span>English</span><p id="impact-{key}-en">{speech_inline(english[key])}</p>{inline_speech_button(f"impact-{key}-en", "en-US")}</div></article>' for key, label in (("security", "安全與外交"), ("energy", "能源與物價"), ("finance", "金融市場"), ("tech", "科技與供應鏈")))
    zh = "台灣視角：" + "；".join(impact[key] for key in ("security", "energy", "finance", "tech")) + "。結語：" + impact["conclusion"]
    en = "Taiwan lens: Global conflicts, disasters and supply-chain risks continue to shape Taiwan's security, energy, markets and technology outlook. Conclusion: When an event is still developing, please refer to the original source for later updates."
    body = f'''<section class="page-kicker"><a href="news-5.html">第五則</a><span>／</span><span>第 {TOTAL_PAGES}／{TOTAL_PAGES} 頁</span><span>· 台灣影響</span></section><section class="story-page-head"><p class="eyebrow">TAIWAN LENS · 在地影響</p><h1>今天的國際變化，<em>如何影響台灣？</em></h1><p class="story-lead">這一頁將原始新聞與編輯判讀分開，整理安全、能源、金融與科技供應鏈四個觀察角度。</p></section>
<section class="impact impact-page"><div class="impact-grid">{cards}</div><article class="conclusion"><span>編輯室結語</span><h3 id="impact-conclusion-zh">{speech_inline(impact["conclusion"])}</h3>{inline_speech_button("impact-conclusion-zh", "zh-TW")}<div class="impact-english" lang="en"><span>English conclusion</span><p id="impact-conclusion-en">{speech_inline(english["conclusion"])}</p>{inline_speech_button("impact-conclusion-en", "en-US")}</div></article></section><nav class="page-pagination" aria-label="最後一頁導覽"><a href="news-5.html">← 第五則</a><span>第 {TOTAL_PAGES}／{TOTAL_PAGES} 頁</span><a href="index.html">回到首頁 ↗</a></nav>'''
    return page_shell("譯界簡報｜台灣視角與在地影響", "整理今日國際新聞對台灣安全、能源、金融與科技供應鏈的觀察。", body, "impact", "/impact.html", data["editionDate"])


def render_support(data: dict) -> str:
    body = '''<section class="page-kicker"><a href="index.html">首頁</a><span>／</span><span>支持譯界簡報</span></section><section class="story-page-head support-head"><p class="eyebrow">SUPPORT TRANSBRIEF · 支持譯界簡報</p><h1>讓開放授權的新聞整理，<em>繼續被看見。</em></h1><p class="story-lead">譯界簡報以繁體中文整理全球焦點，保留原始來源、授權資訊與台灣視角，讓讀者更容易讀懂正在發生的事。</p><div class="meta"><span>開放授權來源</span><span>中英文整理</span><span>每日更新三次</span></div></section><section class="support-panel"><div><p class="eyebrow">A SMALL WAY TO HELP · 一點支持</p><h2>如果這份簡報對你有幫助</h2><p>你可以透過 Portaly 支持譯界簡報的持續整理與維護。支持完全出於自願，不會影響網站內容的閱讀權限，也不代表任何新聞立場或投資建議。</p><a class="support-button" href="https://portaly.cc/transbriefdaily/support" target="_blank" rel="noopener noreferrer">前往 Portaly 支持譯界簡報 ↗</a></div><div class="support-note"><strong>小提醒</strong><p>捐贈頁由 Portaly 提供。付款方式、個人資料與退款規則，請以 Portaly 頁面當下顯示的資訊為準。</p></div></section><nav class="page-pagination support-pagination" aria-label="支援頁導覽"><a href="index.html">← 回到首頁</a><span>支援頁</span><a href="news-1.html">開始閱讀第一則 →</a></nav>'''
    return page_shell("支持譯界簡報｜TransBrief", "支持譯界簡報持續整理開放授權的全球新聞，提供繁體中文、英文對照與台灣影響分析。", body, "support", "/support.html", data["editionDate"])


def write_atomically(path: Path, content: str) -> None:
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=ROOT, prefix=f".{path.stem}.", suffix=".tmp", delete=False) as temporary:
            temporary.write(content)
            temporary_path = temporary.name
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path:
            Path(temporary_path).unlink(missing_ok=True)
        raise RuntimeError(f"無法寫入 {path.name}：{exc}") from exc


def load_data() -> dict:
    try:
        return json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"找不到新聞資料檔案：{DATA_PATH.name}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"news.json 格式錯誤：第 {exc.lineno} 行，第 {exc.colno} 欄：{exc.msg}") from exc


def main() -> int:
    try:
        data = load_data()
        errors = validate(data)
        if errors:
            raise RuntimeError("資料未通過驗證：\n" + "\n".join(f"- {error}" for error in errors))
        write_atomically(ROOT / "index.html", render_home(data))
        for idx, item in enumerate(data["newsList"], 1):
            write_atomically(ROOT / f"news-{idx}.html", render_story(data, idx, item))
        write_atomically(ROOT / "impact.html", render_impact(data))
        write_atomically(ROOT / "support.html", render_support(data))
        routes = {"routes": [{"path": "/", "title": "譯界簡報首頁"}] + [{"path": f"/news-{idx}.html", "title": ORDINALS[idx - 1]} for idx in range(1, 10)] + [{"path": "/impact.html", "title": "台灣影響"}, {"path": "/support.html", "title": "支持譯界簡報"}]}
        route_json = json.dumps(routes, ensure_ascii=False, separators=(",", ":"))
        write_atomically(ROOT / "manus-routes.json", route_json + "\n")
        write_atomically(ROOT / "public" / "manus-routes.json", route_json + "\n")
    except (RuntimeError, OSError) as exc:
        print(f"FAIL: 無法產生網站：{exc}")
        return 1
    print("PASS: generated index.html, news-1.html..news-7.html, impact.html, support.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
