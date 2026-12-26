#!/usr/bin/env python3
"""Render the multi-page, SEO-friendly TransBrief news site from news.json."""
from __future__ import annotations

import html
import base64
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from validate_news import validate
from redesign_rules import split_zones, pick_hook, pick_home_big, impact_visible, zone_of, normalize_zh_numbers

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "news.json"
SCRIPT_PATH = ROOT / "script.txt"
OUTPUT_PATH = ROOT / "index.html"
_ga_raw = os.environ.get("GA_MEASUREMENT_ID", "").strip()
GA_MEASUREMENT_ID = _ga_raw if re.fullmatch(r"G-[A-Z0-9]+", _ga_raw) and _ga_raw != "G-XXXXXXXXXX" else "G-5TQD846Z7R"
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
REGION_LABELS = {
    "tw_ey": "台灣", "moea": "台灣", "nstc": "台灣", "moa": "台灣",
    "mol": "台灣", "mohw": "台灣", "moe": "台灣",
    "motc": "台灣", "moi": "台灣", "fsc": "台灣", "cbc": "台灣",
    "cdc": "台灣", "mof": "台灣", "cwa": "台灣", "japan_mod": "日本",
    "govuk": "歐洲", "eu_commission": "歐洲", "beehive": "大洋洲",
}
CONTINENT_LABELS = {
    "Asia": "亞洲", "Europe": "歐洲", "Africa": "非洲",
    "North America": "北美洲", "South America": "南美洲", "Oceania": "大洋洲",
}


CATEGORY_LABELS = {
    "security": "安全與外交", "energy": "能源與物價", "finance": "金融與貿易",
    "tech": "科技與供應鏈", "climate": "氣候與災害", "health": "健康與社會",
    "culture": "文化與生活", "south_america": "文化與生活",
    "north_america": "文化與生活", "europe": "安全與外交",
    "africa": "健康與社會", "oceania": "文化與生活", "asia": "安全與外交",
    "taiwan": "健康與社會", "china": "金融與貿易",
}


def category_label(item: dict) -> str:
    raw = str(item.get("category", {}).get("zh", "")).strip()
    return CATEGORY_LABELS.get(raw.lower(), raw or "文化與生活")


def region_label(item: dict) -> str:
    return REGION_LABELS.get(str(item.get("sourceId")), CONTINENT_LABELS.get(str(item.get("continent")), "全球"))
SEO_KEYWORDS = "全球新聞,繁體中文新聞,台灣影響,國際新聞摘要,新聞旁白"
PUBLIC_ORIGIN = "https://transbriefdaily.github.io/NEWS/"


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def zh_summary(item: dict) -> str:
    """Chinese summary, deriving from Chinese body if data is English.

    Guards against editions/fallback stories whose summary.zh was
    filled with the English source description.
    """
    summary = str(item.get("summary", {}).get("zh", "")).strip()
    cjk = len(re.findall(r"[\u4e00-\u9fff]", summary))
    latin = len(re.findall(r"[A-Za-z]", summary))
    if cjk >= 4 and cjk >= latin:
        return summary
    body = str(item.get("content", {}).get("zh", ""))
    first = re.split(r"。", body)[0].strip()
    if len(re.findall(r"[\u4e00-\u9fff]", first)) >= 4:
        return first + "。" if len(first) <= 110 else first[:110].rstrip("，、；：") + "。"
    return str(item.get("title", {}).get("zh", "")).strip()


def speech_paragraphs(value: str) -> str:
    normalized = str(value).replace("\r\n", "\n").replace("\r", "\n")
    # Split AI Taiwan-analysis sentences out of single-paragraph bodies
    # so they can be labelled instead of blending into the facts.
    normalized = re.sub(r"\s*(對於台灣而言|對台灣而言)", r"\n\n\1", normalized)
    normalized = re.sub(r"\s+(For Taiwan\b)", r"\n\n\1", normalized)
    blocks = re.split(r"\n\s*\n", normalized)
    rendered = []

    for block in blocks:
        text = block.strip()
        if text:
            # AI Taiwan-analysis paragraphs inside the body must be
            # labelled as editorial analysis, not presented as fact.
            if re.match(r"^(對於台灣而言|對台灣而言|For Taiwan\b)", text):
                label = "編輯分析 · Editorial analysis" if text.startswith("對") else "Editorial analysis · 編輯分析"
                rendered.append(
                    f'<p class="narrate-para editorial-analysis"><strong class="editorial-label">{label}：</strong>'
                    f'<span class="speech-text">{esc(text)}</span></p>'
                )
            else:
                rendered.append(
                    f'<p class="narrate-para"><span class="speech-text">{esc(text)}</span></p>'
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
    items = [("home", "index.html", "首頁"), ("taiwan", "taiwan.html", "台灣區"), ("international", "international.html", "國際區"), ("today", "today.html", "今日新聞"), ("yesterday", "yesterday.html", "昨日短片"), ("support", "support.html", "支持"), ("guides", "guides.html", "民生指南")]
    links = []
    for key, href, label in items:
        current = ' aria-current="page"' if active == key else ""
        state = " active" if active == key else ""
        links.append(f'<a class="nav-link{state}"{current} href="{href}">{label}</a>')
    return "".join(links)

SOCIAL_LINKS = '<p class="footer-yt"><a class="yt-subscribe-big" href="https://www.youtube.com/@TransBriefDaily?sub_confirmation=1" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube 每日短片</a></p><nav class="social-links social-links-small" aria-label="追蹤 譯界簡報 TransBrief"><a href="https://www.facebook.com/profile.php?id=61597968384284" target="_blank" rel="noopener noreferrer" aria-label="Facebook 粉專">f</a><a href="https://www.instagram.com/transbrief/" target="_blank" rel="noopener noreferrer" aria-label="Instagram">◎</a><a href="https://transbriefdaily.substack.com" target="_blank" rel="noopener noreferrer">電子報</a></nav>'

PLAYLIST: list[dict] = []


def set_playlist(data: dict) -> None:
    global PLAYLIST
    PLAYLIST = [{
        "title": item["title"]["zh"], "titleEn": item["title"]["en"],
        "region": "台灣區" if zone_of(item)=="taiwan" else "國際區",
        "zhText": f"{item['title']['zh']}。{item['content']['zh']}",
        "enText": f"{item['title']['en']}. {item['content']['en']}",
        "href": f"news-{idx}.html",
    } for idx, item in enumerate(data["newsList"], 1)]


def player_html() -> str:
    playlist_json = json.dumps(PLAYLIST, ensure_ascii=False).replace("</", "<\\/")
    return f'''<div class="player" id="player" hidden>
  <button type="button" class="player-main" id="player-toggle" aria-label="播放或暫停">▶</button>
  <div class="player-info"><strong id="player-title">本版新聞</strong><span id="player-meta"></span>
  <input type="range" id="player-progress" min="0" max="100" value="0" aria-label="播放進度"></div>
  <select id="player-jump" aria-label="跳到第幾則"></select><button type="button" id="player-prev" aria-label="上一則">⏮</button>
  <button type="button" id="player-next" aria-label="下一則">⏭</button>
  <button type="button" id="player-speed" aria-label="播放速度">1×</button>
  <button type="button" id="player-lang" aria-label="切換語言">EN</button>
</div>
<script type="application/json" id="playlist-data">{playlist_json}</script>'''


def page_shell(title: str, description: str, body: str, active: str, path: str, edition_date: str, extra_structured_data: str = "") -> str:
    public_url = PUBLIC_ORIGIN if path == "/" else f"{PUBLIC_ORIGIN}{path.lstrip('/')}"
    public_image_url = f"{PUBLIC_ORIGIN}assets/images/share-1200x630.jpg"
    og_type = "article" if active.startswith("news-") or path.startswith("/guide-") else "website"
    organization_json = json.dumps(
        {"@context": "https://schema.org", "@type": "NewsMediaOrganization", "name": "譯界簡報 TransBrief", "url": PUBLIC_ORIGIN, "logo": f"{PUBLIC_ORIGIN}assets/images/icon-128.webp", "sameAs": ["https://www.youtube.com/@TransBriefDaily", "https://www.facebook.com/profile.php?id=61597968384284", "https://www.instagram.com/transbrief/", "https://transbriefdaily.substack.com"]},
        ensure_ascii=False,
    )
    return f'''<!doctype html>
<html lang="zh-Hant"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#071120"><meta name="color-scheme" content="dark light">
<title>{esc(title)}</title><meta name="description" content="{esc(description)}"><meta name="keywords" content="{SEO_KEYWORDS}"><link rel="canonical" href="{public_url}">
<link rel="icon" href="assets/images/icon-128.webp" type="image/webp"><meta property="og:type" content="{og_type}"><meta property="og:url" content="{public_url}"><meta property="og:site_name" content="譯界簡報 TransBrief"><meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(description)}"><meta property="og:image" content="{public_image_url}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta property="og:image:alt" content="譯界簡報 TransBrief">
<meta name="robots" content="max-image-preview:large"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{esc(title)}"><meta name="twitter:description" content="{esc(description)}"><meta name="twitter:image" content="{public_image_url}">
<link rel="stylesheet" href="styles.min.css"><link rel="alternate" type="application/rss+xml" title="譯界簡報 TransBrief" href="feed.xml"><script type="application/ld+json">{organization_json}</script>{extra_structured_data}{analytics_tag()}
</head><body><a class="skip-link" href="#main">跳至主要內容</a>
<header class="site-header"><div class="wrap header-inner"><a class="brand" href="index.html"><span class="seal">譯</span><span><strong>譯界簡報 TransBrief</strong><small>GLOBAL NEWS IN CHINESE</small></span></a><nav class="site-nav" aria-label="主要導覽">{nav(active)}<button type="button" class="nav-link font-toggle" id="font-toggle" aria-label="切換字體大小">字體</button></nav><button type="button" class="share-button header-share" data-share-title="譯界簡報 TransBrief">分享這一頁</button></div></header><div class="watermark" aria-hidden="true"><picture><source type="image/webp" srcset="assets/images/transbrief-watermark-90.webp 90w, assets/images/transbrief-watermark-180.webp 180w, assets/images/transbrief-watermark-360.webp 360w" sizes="(max-width: 520px) 58px, 78px"><img src="assets/images/transbrief-watermark-180.png" width="180" height="176" loading="lazy" decoding="async" alt=""></picture></div>
<main id="main" class="wrap">{body}</main>
<footer class="site-footer"><div class="wrap footer-grid"><div class="footer-left"><strong>譯界簡報 TransBrief</strong><p>內容依各原始來源條款整理與摘要，資料每日 07:00、12:00 與 18:00（台灣時間）更新。若發現錯誤，請先以原始來源為準。</p>{SOCIAL_LINKS}<p><a href="privacy.html">隱私政策 Privacy Policy</a></p></div><section class="newsletter"><h2>每日電子報</h2><p>每天一封，三版重點一次看完。</p><form class="newsletter-form" action="https://transbriefdaily.substack.com/api/v1/free?nojs=true" method="post" target="_blank"><label>電子信箱<input type="email" name="email" required placeholder="you@example.com"></label><button type="submit">訂閱</button></form><p class="newsletter-privacy">訂閱由 Substack 處理，信箱只用於寄送電子報；每封信末都有退訂連結，可隨時取消。送出後請到信箱點確認信完成訂閱。</p></section></div></footer>{player_html()}<script src="app.min.js" defer></script></body></html>'''


def source_button(item: dict) -> str:
    """Visible 閱讀原文 button on every news card (no need to open story page)."""
    source = item.get("source") or {}
    url = str(source.get("url") or item.get("url") or "").strip()
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    if not url.startswith("https://"):
        return ""
    return f'<a class="source-button" href="{esc(url)}" target="_blank" rel="noopener noreferrer">閱讀原文 ↗</a>'


YESTERDAY_LINK = '<a class="yesterday-button" href="https://www.youtube.com/@TransBriefDaily/shorts" target="_blank" rel="noopener noreferrer">🎬 昨日短片</a>'

# 昨日短片頁嵌入的公開完整版短片（新到舊；更新短片時改這裡即可）
YESTERDAY_SHORTS = (
    ("qzRLuAj0mD0", "批發業暴增47%", "最新完整版"),
    ("bKO4sTUqrYM", "關稅貸款229億", "完整版"),
    ("mnFTATeRemY", "核二再運轉", "完整版"),
    ("1UdwUUKDS-o", "油價凍漲", "完整版"),
)

def yesterday_shorts_html() -> str:
    cards = "".join(
        f'<article class="short-card"><div class="short-frame">'
        f'<iframe src="https://www.youtube-nocookie.com/embed/{vid}" title="譯界簡報 TransBrief 短片：{esc(title)}" '
        f'loading="lazy" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" '
        f'referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe></div>'
        f'<h2>{esc(title)}</h2><p>{esc(label)}</p>'
        f'<a class="hl-link" href="https://www.youtube.com/shorts/{vid}" target="_blank" rel="noopener noreferrer">在 YouTube 觀看 ↗</a></article>'
        for vid, title, label in YESTERDAY_SHORTS
    )
    return f'<div class="shorts-grid">{cards}</div>'

def hook_items(data: dict) -> list[str]:
    hook = str(data.get("hook") or "").strip()
    hook = re.sub(r"^本版重點[:：]\s*", "", hook).rstrip("。")
    return [x.strip() for x in re.split(r"[；;]", hook) if x.strip()]

def hook_html(data: dict) -> str:
    # Rebuild from the selected stories so a stale/model hook can never
    # describe news that is not in this edition.
    ranked = sorted(data["newsList"],
                    key=lambda x: (-int(x.get("importance") or 3),
                                   0 if zone_of(x) == "taiwan" else 1))[:3]
    items = "".join(f"<li>{esc(x['title']['zh'])}</li>" for x in ranked)
    return f'<div class="hook-block"><p class="hook-label">本版重點</p><ol class="hook-list">{items}</ol></div>'

def home_hook_html(data: dict) -> str:
    """Homepage hook sentence from the lead story; question in 「」 quotes."""
    first = data["newsList"][0]
    zh = str(first["title"]["zh"]).strip().rstrip("。")
    en = str(first["title"]["en"]).strip().rstrip(".")
    return (f'<a class="home-hook" href="news-1.html">'
            f'<span class="home-hook-zh">{esc(zh)}，「這對台灣有什麼影響？」</span>'
            f'<span class="home-hook-en" lang="en">{esc(en)}, \u201cWhat does it mean for Taiwan?\u201d</span></a>')

def clean_impact(text: str) -> str:
    t = str(text or "").strip()
    t = re.sub(r"（[^）]*）", "", t)  # remove duplicated summary in parentheses
    t = re.sub(r"後續可能透過國際市場與供應鏈傳導到台灣，實際影響程度請以原始來源的最新說明為準。?", "", t)
    t = t.rstrip("，、；： ").strip()
    if t and not t.endswith("。"):
        t += "。"
    return t

def story_index(data,item):
    return data["newsList"].index(item)+1

def impact_html(item):
    if not impact_visible(item): return ""
    imp=item.get("impact") or {}; zone=zone_of(item)
    if zone=="taiwan": label="在地影響 · Local impact"
    else: label="台灣影響（直接） · Taiwan impact (direct)" if imp.get("kind")=="direct" else "台灣影響（間接） · Taiwan impact (indirect)"
    en=f'<p lang="en">{esc(imp.get("en"))}</p>' if imp.get("en") else ""
    return f'<div class="impact-block"><strong>{label}</strong><p>{esc(imp.get("zh"))}</p>{en}</div>'

def license_note_html(source: dict) -> str:
    """右下授權標示：純文字風格，授權條款連結可點（非捷徑按鈕）。

    CC BY / OGL / 政府資料開放授權顯名聲明都要求授權連結，
    licenseUrl 必須顯示成連結才算標示完整。
    """
    lic_text = str(source.get("license") or "").strip()
    attr_text = str(source.get("attribution") or "").strip()
    # Old data stored the same paragraph in both fields; show it once.
    parts = [lic_text] if lic_text else []
    if attr_text and attr_text != lic_text:
        parts.append(attr_text)
    lic = esc(" · ".join(parts) or "依原始來源條款")
    url = str(source.get("licenseUrl") or "").strip()
    # 舊版資料 licenseUrl 可能等於原文網址，不得誤標為授權條款；
    # 已知來源改用官方條款頁，未知來源不顯示連結。
    if not url.startswith("https://") or url == str(source.get("url") or "").strip():
        url = {
            "tw_ey": "https://data.gov.tw/license",
            "moea": "https://data.gov.tw/license",
            "mohw": "https://data.gov.tw/license",
            "moe": "https://data.gov.tw/license",
            "motc": "https://data.gov.tw/license",
            "moi": "https://data.gov.tw/license",
            "fsc": "https://data.gov.tw/license",
            "cbc": "https://data.gov.tw/license",
            "cdc": "https://data.gov.tw/license",
            "mof": "https://data.gov.tw/license",
            "cwa": "https://data.gov.tw/license",
            "japan_mod": "https://www.mod.go.jp/en/notice.html",
            "mol": "https://data.gov.tw/license",
            "nstc": "https://data.gov.tw/license",
            "moa": "https://www.moa.gov.tw/ws.php?id=2446827",
            "nasa": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
            "noaa": "https://www.noaa.gov/noaa-collections/photo-library",
            "state_dept": "https://www.state.gov/copyright-information",
            "dol": "https://www.dol.gov/general/aboutdol/copyright",
            "govuk": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
            "eu_commission": "https://commission.europa.eu/resources/europa-web-guide/design-content-and-development/privacy-security-and-legal-notices/legal-notice-and-copyright_en",
            "global_voices": "https://globalvoices.org/about/global-voices-attribution-policy/",
            "beehive": "https://www.beehive.govt.nz/copyright",
        }.get(str(source.get("id") or ""), "")
    link = ""
    if url.startswith("https://"):
        link = (f' · <a class="license-link" href="{esc(url)}" '
                f'target="_blank" rel="noopener noreferrer">授權條款</a>')
    return (f'<span class="license-wrap" tabindex="0" role="button" aria-label="授權資訊" aria-expanded="false">'
            f'<span class="license-label">授權</span>'
            f'<small class="license-note">{lic}{link}</small></span>')


def gv_top_attribution_html(item: dict) -> str:
    """Global Voices 要求作者姓名＋原文連結在文章頂部（CC BY 3.0）。"""
    source = item.get("source") or {}
    if str(item.get("sourceId") or source.get("id") or "") != "global_voices":
        return ""
    author = str(source.get("author") or "").strip()
    who = f"{esc(author)}／" if author else ""
    url = str(source.get("url") or "").strip()
    orig = (f' · <a href="{esc(url)}" target="_blank" '
            f'rel="noopener noreferrer">原文</a>') if url.startswith("https://") else ""
    lic_url = str(source.get("licenseUrl") or "").strip()
    lic = (f' · <a href="{esc(lic_url)}" target="_blank" '
           f'rel="noopener noreferrer">CC BY 3.0</a>') if lic_url.startswith("https://") else " · CC BY 3.0"
    return (f'<p class="gv-attribution">來源：{who}Global Voices'
            f'{orig}{lic}，經摘要改寫</p>')


def card_html(data,item,big=True):
    idx=story_index(data,item); source=item["source"]
    lic=license_note_html(source)
    return f"""<article class="story-row {"story-row--big" if big else "story-row--small"}"><div class="row-main">
<p class="row-meta"><span class="region-tag">{esc(category_label(item))}</span><span>{"台灣區" if zone_of(item)=="taiwan" else "國際區"}</span><span>{esc(format_taipei_time(source["publishedAt"]))}</span></p>
{gv_top_attribution_html(item)}
<h3><a href="news-{idx}.html">{esc(item["title"]["zh"])}</a></h3>
<p class="row-summary">{esc(zh_summary(item))}</p>
<details class="english-fold" lang="en"><summary>{esc(item["title"]["en"])}</summary><p>{esc(item["content"]["en"])}</p></details>
{impact_html(item)}
<div class="play-all"><button type="button" class="play-all-button play-all-en" data-play-track="{idx-1}" data-play-end="{idx}" data-play-lang="zh">▶ 中文</button><button type="button" class="play-all-button play-all-en" data-play-track="{idx-1}" data-play-end="{idx}" data-play-lang="en">▶ English</button></div>
{lic}<p class="row-actions"><span class="source-name">{esc(source["name"])}</span>{source_button(item)}</p></div></article>"""

def folded_section(data,items,label,uid):
    first="".join(card_html(data,x,True) for x in items[:3])
    rest="".join(card_html(data,x,False) for x in items[3:])
    if not rest: return f'<div class="story-list">{first}</div>'
    return f"""<div class="story-list">{first}<div id="{uid}" hidden>{rest}</div>
<button type="button" class="expand-more" data-expand-more="{uid}" aria-expanded="false">展開{label}其餘 {len(items[3:])} 則 ▾</button></div>"""

def brand_block():
    # Brand lives once in the header (and once in the footer); page
    # bodies no longer repeat a third brand layer.
    return ""

def render_home(data: dict) -> str:
    big=pick_home_big(data["newsList"]); hook_zh,hook_en=pick_hook(data["newsList"])
    lead_idx=story_index(data,big[0]) if big else 1
    rows="".join(card_html(data,x,True) for x in big)
    brief=[{"title":x['title']['zh'],"titleEn":x['title']['en'],"region":"台灣區" if zone_of(x)=="taiwan" else "國際區","zhText":f"{x['title']['zh']}。{zh_summary(x)}","enText":f"{x['title']['en']}. {x.get('summary',{}).get('en','')}"} for x in big]
    brief_json=json.dumps(brief,ensure_ascii=False).replace("</","<\\/")
    body=f"""<section class="hero hero-compact">{brand_block()}
<a class="home-hook" href="news-{lead_idx}.html"><span class="home-hook-zh">{esc(hook_zh)}</span><span class="home-hook-en" lang="en">{esc(hook_en)}</span></a>
<div class="meta"><span>最後更新：{esc(format_taipei_time(data["updatedAt"]))}</span></div>
<div class="play-all"><button type="button" class="play-all-button play-all-en" data-play-brief="zh">▶ 播放中文</button><button type="button" class="play-all-button play-all-en" data-play-brief="en">▶ Play in English</button><a class="yt-subscribe-big" href="https://www.youtube.com/@TransBriefDaily?sub_confirmation=1" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube</a></div></section>
<section class="story-list" aria-label="本版重要新聞">{rows}</section>
<nav class="home-entries"><a class="hl-link" href="taiwan.html">台灣區：{len(split_zones(data["newsList"])[0])}則詳細 →</a><a class="hl-link" href="international.html">國際區：{len(split_zones(data["newsList"])[1])}則詳細 →</a><a class="hl-link" href="today.html">今日新聞 · TODAY：全部{len(data["newsList"])}則詳細，看這裡 →</a></nav>
<script type="application/json" id="brief-data">{brief_json}</script>"""
    return page_shell("譯界簡報 TransBrief｜台灣區與國際區新聞｜每日更新",f"台灣區與國際區{len(data['newsList'])}則中英文新聞，附在地與台灣影響。",body,"home","/",data["editionDate"])

def render_zone(data: dict, zone: str) -> str:
    tw,intl=split_zones(data["newsList"]); items=tw if zone=="taiwan" else intl
    label="台灣區" if zone=="taiwan" else "國際區"; en="TAIWAN" if zone=="taiwan" else "INTERNATIONAL"
    start=story_index(data,items[0])-1 if items else 0
    body=f"""<section class="story-page story-page--wide">{brand_block()}<p class="eyebrow page-title-eyebrow">{label} · {en}</p>
<div class="play-all"><button type="button" class="play-all-button play-all-en" data-play-track="{start}" data-play-end="{start+len(items)}" data-play-lang="zh">▶ 播放中文</button><button type="button" class="play-all-button play-all-en" data-play-track="{start}" data-play-end="{start+len(items)}" data-play-lang="en">▶ Play in English</button>{YESTERDAY_LINK}</div>
{folded_section(data,items,label,zone+"-more")}</section>"""
    return page_shell(f"譯界簡報 TransBrief｜{label}",f"{label}{len(items)}則詳細新聞。",body,zone,f"/{zone}.html",data["editionDate"])

def render_story(data: dict, idx: int, item: dict) -> str:
    source = item["source"]
    fallback_note = '<p class="fallback-notice" role="status">本則為最近成功版本補位新聞，並非本時段新抓取內容。</p>' if item.get("isFallback") else ""
    article_json = json.dumps({"@context": "https://schema.org", "@type": "NewsArticle", "headline": item["title"]["zh"], "description": zh_summary(item), "image": [f"{PUBLIC_ORIGIN}assets/images/share-1200x630.jpg"], "datePublished": source["publishedAt"], "dateModified": source["accessedAt"], "author": {"@type": "Organization", "name": "譯界簡報 TransBrief", "url": PUBLIC_ORIGIN}, "mainEntityOfPage": f"{PUBLIC_ORIGIN}news-{idx}.html", "publisher": {"@type": "Organization", "name": "譯界簡報 TransBrief", "logo": {"@type": "ImageObject", "url": f"{PUBLIC_ORIGIN}assets/images/icon-128.webp"}}}, ensure_ascii=False)
    prev_href = "index.html" if idx == 1 else f"news-{idx - 1}.html"
    prev_label = "首頁" if idx == 1 else f"第{idx-1}則"
    total = len(data["newsList"])
    next_href = "today.html" if idx == total else f"news-{idx + 1}.html"
    next_label = "今日新聞" if idx == total else f"第{idx+1}則"
    body = f'''<article class="story-page">{brand_block()}
  <p class="row-meta"><span class="region-tag">{esc(category_label(item))}</span><span>{esc(region_label(item))}</span><span>{esc(format_taipei_time(source["publishedAt"]))}</span></p>
  {gv_top_attribution_html(item)}
  <h1>{esc(item["title"]["zh"])}</h1>
  {fallback_note}
  <div class="play-all">
    <button type="button" class="play-all-button play-all-en" data-play-track="{idx - 1}" data-play-end="{idx}" data-play-lang="zh">▶ 中文</button>
    <button type="button" class="play-all-button play-all-en" data-play-track="{idx - 1}" data-play-end="{idx}" data-play-lang="en">▶ English</button>{YESTERDAY_LINK}
  </div>
  <div class="article-block">{speech_paragraphs(item["content"]["zh"])}</div>
  <details class="english-fold" lang="en" open><summary>英文原文（本站取得內容）：{esc(item["title"]["en"])}</summary>
    <div class="article-block">{speech_paragraphs(item["content"]["en"])}</div>
    <p class="en-note">本站取得之英文內容如上；部分來源僅提供摘要或節錄，全文請點下方「閱讀原文」至原始來源閱讀。</p>
  </details>{impact_html(item)}
  <footer class="story-source">
    {license_note_html(source) if source.get("license") else ''}
    <div class="story-source-row"><button type="button" class="share-button" data-share-title="{esc(item["title"]["zh"])}">分享這則</button>
    <a class="source-link" href="{esc(source["url"])}" rel="noopener noreferrer" target="_blank"><span class="source-name">{esc(source["name"])}</span> · 閱讀原文 ↗</a></div>
  </footer>
</article>
<nav class="page-pagination" aria-label="新聞導覽"><a href="{prev_href}">← {prev_label}</a><span>{idx}／{total}</span><a href="{next_href}">{next_label} →</a></nav>'''
    return page_shell(f"譯界簡報 TransBrief｜{item['title']['zh']}", zh_summary(item), body, f"news-{idx}", f"/news-{idx}.html", data["editionDate"], f'<script type="application/ld+json">{article_json}</script>')

def render_impact(data: dict) -> str:
    body='<section class="story-page">'+brand_block()+'<p>台灣影響已併入國際區每則新聞。</p><p><a class="hl-link" href="international.html">前往國際區 →</a></p></section><meta http-equiv="refresh" content="0; url=international.html">'
    return page_shell("譯界簡報 TransBrief｜國際區","台灣影響已併入國際區。",body,"international","/impact.html",data["editionDate"])


def render_today(data: dict) -> str:
    tw,intl=split_zones(data["newsList"]); total=len(data["newsList"])
    body=f"""<section class="story-page story-page--wide">{brand_block()}<p class="eyebrow page-title-eyebrow">今日新聞 · TODAY</p>
<div class="play-all"><button type="button" class="play-all-button play-all-en" data-play-all="zh">▶ 播放全部 {total} 則（中文）</button><button type="button" class="play-all-button play-all-en" data-play-all="en">▶ Play all {total} in English</button>{YESTERDAY_LINK}</div>
<h2>台灣區 · TAIWAN</h2>{folded_section(data,tw,"台灣區","today-taiwan-more")}
<h2>國際區 · INTERNATIONAL</h2>{folded_section(data,intl,"國際區","today-international-more")}
<p>也可以分開看<a class="hl-link" href="taiwan.html">台灣區</a>與<a class="hl-link" href="international.html">國際區</a>。</p></section>"""
    return page_shell("譯界簡報 TransBrief｜今日新聞",f"今日新聞{total}則：台灣區{len(tw)}則與國際區{len(intl)}則。",body,"today","/today.html",data["editionDate"])


def render_yesterday(data: dict) -> str:
    body = f"""<section class="story-page story-page--wide"><p class="eyebrow page-title-eyebrow">昨日重點短片 · YESTERDAY SHORTS</p><h1 class="visually-hidden">昨日重點短片</h1><p>台灣區與國際區完整版短片，直接在這裡看。每天一分鐘，看懂新聞對台灣的影響。</p><div class="play-all"><a class="yt-subscribe-big" href="https://www.youtube.com/@TransBriefDaily?sub_confirmation=1" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube 看每日短片</a><a class="yesterday-button" href="https://www.youtube.com/@TransBriefDaily/shorts" target="_blank" rel="noopener noreferrer">🎬 全部短片</a></div>{yesterday_shorts_html()}<p>今日最新新聞請看<a class="hl-link" href="index.html">首頁</a>。</p></section>"""
    return page_shell("譯界簡報 TransBrief｜昨日重點短片", "昨日重點短片：與台灣最相關的國際新聞一分鐘看懂。", body, "yesterday", "/yesterday.html", data["editionDate"])

def render_support(data: dict) -> str:
    body = f'''<section class="page-kicker"><a href="index.html">首頁</a><span>／</span><span>支持譯界簡報 TransBrief</span></section><section class="story-page-head support-head"><p class="eyebrow">支持 · SUPPORT</p><h1>讓有來源依據的新聞整理，<em>繼續被看見。</em></h1><p class="story-lead">譯界簡報 TransBrief以繁體中文整理全球焦點，保留原始來源、授權資訊與台灣視角，讓讀者更容易讀懂正在發生的事。</p><div class="meta"><span>保留原始來源</span><span>中英文整理</span><span>每日更新三次</span></div></section><section class="support-panel"><div><p class="eyebrow">一點支持 · A SMALL WAY TO HELP</p><h2>如果這份簡報對你有幫助</h2><p>你可以透過 Portaly 支持譯界簡報 TransBrief的持續整理與維護。支持完全出於自願，不會影響網站內容的閱讀權限，也不代表任何新聞立場或投資建議。</p><a class="support-button" href="https://portaly.cc/transbriefdaily/support" target="_blank" rel="noopener noreferrer">前往 Portaly 支持譯界簡報 TransBrief ↗</a> <a class="yt-subscribe-big" href="https://www.youtube.com/@TransBriefDaily?sub_confirmation=1" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube</a><nav class="social-links social-links-small" aria-label="追蹤 譯界簡報 TransBrief"><a href="https://www.facebook.com/profile.php?id=61597968384284" target="_blank" rel="noopener noreferrer" aria-label="Facebook 粉專">f</a><a href="https://www.instagram.com/transbrief/" target="_blank" rel="noopener noreferrer" aria-label="Instagram">◎</a><a href="https://transbriefdaily.substack.com" target="_blank" rel="noopener noreferrer">電子報</a></nav></div><div class="support-note"><strong>小提醒</strong><p>捐贈頁由 Portaly 提供。付款方式、個人資料與退款規則，請以 Portaly 頁面當下顯示的資訊為準。</p></div></section><nav class="page-pagination support-pagination" aria-label="支援頁導覽"><a href="index.html">← 回到首頁</a><span>支援頁</span><a href="news-1.html">開始閱讀第一則 →</a></nav>'''
    return page_shell("支持譯界簡報 TransBrief｜譯界簡報 TransBrief", "支持譯界簡報 TransBrief持續整理有來源依據的全球新聞，提供繁體中文、英文對照與台灣影響分析。", body, "support", "/support.html", data["editionDate"])


def render_privacy(data: dict) -> str:
    body = """<section class="story-page"><p class="eyebrow">隱私政策 · PRIVACY POLICY</p>
<h1>隱私政策 Privacy Policy</h1>
<p>譯界簡報 TransBrief 是免費新聞整理網站，不要求註冊帳號，也不販售個人資料。</p>
<h2>我們收集什麼</h2><p>網站使用 Google Analytics 4（GA4）統計瀏覽量、熱門頁面與停留時間。GA4 可能使用 cookie 與裝置/瀏覽器資訊，資料以彙總方式分析，不用來識別你的身分。你可在瀏覽器設定封鎖或刪除 cookie，封鎖後仍可正常閱讀。</p>
<h2>電子報</h2><p>訂閱電子報時，信箱由 Substack 處理，只用於寄送電子報；每封信末都有退訂連結，可隨時取消。</p>
<h2>外部連結</h2><p>本站連結 YouTube、Facebook、Instagram、Substack 與新聞原文網站；點開後適用各該網站的隱私政策。</p>
<h2>聯絡我們</h2><p>隱私相關問題請寄 <a href="mailto:transbriefdaily@gmail.com">transbriefdaily@gmail.com</a>。</p>
<hr><h2>Privacy Policy (English)</h2>
<p>TransBrief is a free news digest website. No account is required and we do not sell personal data. We use Google Analytics 4 (GA4), which may use cookies and device/browser information to measure aggregate traffic; you may block or delete cookies in your browser and still read the site. Newsletter email addresses are processed by Substack only for sending the newsletter, with an unsubscribe link in every email. External links (YouTube, Facebook, Instagram, Substack, and original news sources) are governed by those sites' own privacy policies. Contact: <a href="mailto:transbriefdaily@gmail.com">transbriefdaily@gmail.com</a>.</p>
<p>最後更新 Last updated: 2026-12-25</p></section>"""
    return page_shell("隱私政策 Privacy Policy｜譯界簡報 TransBrief", "譯界簡報 TransBrief 隱私政策：GA4、cookie、電子報與聯絡方式。", body, "privacy", "/privacy.html", data["editionDate"])


# --- 民生指南（2026-12-27 上線；版面照測試站定稿移植，欄名用「民生指南」） ---
GUIDE_TITLE = "普發 NT$10,000 元懶人包：2027 年 1 月 20 日預登記、1 月 26 日首批入帳"
GUIDE_INTRO = "民生問題一次講清楚，附上官方來源，有新消息就更新。第一篇：普發一萬元懶人包。"
GUIDE_SUMMARY = "財政部已公布初步時程。符合資格者每人可領 NT$10,000 元；登記入帳預登記為 2027 年 1 月 20 日至 1 月 24 日，依身分證字號或居留證號尾數分流，1 月 25 日起全面開放；首批入帳日為 1 月 26 日。現在尚未開放領取，官方登記網站也尚未公布，請不要提前在來路不明的網站填資料。"
GUIDE_DESCRIPTION = "普發一萬元懶人包：誰可以領、5 種領取方式、2027 年 1 月 20 日預登記與 1 月 26 日首批入帳時程、防詐提醒與官方來源，一次看懂。譯界簡報 TransBrief 民生指南。"
GUIDE_LIST_DESCRIPTION = "民生指南：民生問題一次講清楚，附上官方來源，有新消息就更新。第一篇：普發一萬元懶人包。"
GUIDE_DATE_LABEL = "2026/12/26 21:30（台灣時間）"
GUIDE_PUBLISHED_ISO = "2026-12-26T21:30:00+08:00"
GUIDE_SOURCE_NAME = "財政部、行政院、刑事警察局等政府機關"
GUIDE_LICENSE_SOURCE = {
    "id": "guide",
    "license": "本專題由譯界簡報 TransBrief 自行整理撰寫。文中事實資料引用財政部、行政院、內政部警政署刑事警察局等政府機關公開資訊；政府資料依『政府資料開放授權條款』使用。本站自撰內容歡迎註明出處『譯界簡報 TransBrief』後分享；引用內容之權利仍屬各原機關所有。",
    "attribution": "",
    "licenseUrl": "https://data.gov.tw/license",
    "url": "",
}

GUIDE_MAIN_HTML = """<div class="eg-callout"><p class="eg-callout-label">先講結論</p><p>財政部已公布初步時程。符合資格者每人可領 NT$10,000 元；登記入帳預登記為 2027 年 1 月 20 日至 1 月 24 日，依身分證字號或居留證號尾數分流，1 月 25 日起全面開放；首批入帳日為 1 月 26 日。現在尚未開放領取，官方登記網站也尚未公布，請不要提前在來路不明的網站填資料。</p></div>
<h2>一、重要時程先看懂</h2>
<div class="eg-table-scroll"><table class="eg-table"><thead><tr><th scope="col">日期</th><th scope="col">事項</th></tr></thead><tbody>
<tr><td>2027 年 1 月 8 日至 1 月 12 日</td><td>特定偏鄉地區辦理造冊登記</td></tr>
<tr><td>2027 年 1 月 20 日至 1 月 24 日</td><td>登記入帳預登記，依身分證字號或居留證號尾數分流</td></tr>
<tr><td>2027 年 1 月 25 日起</td><td>登記入帳全面開放</td></tr>
<tr><td>2027 年 1 月 26 日</td><td>首批入帳；完成偏鄉造冊登記者也自這天起開放領取</td></tr>
<tr><td>2027 年 2 月 15 日起</td><td>ATM 領現開放</td></tr>
<tr><td>2027 年 2 月 22 日起</td><td>郵局領現開放</td></tr>
<tr><td>2027 年 8 月 31 日</td><td>一般民眾領取期限，依財政部目前規劃</td></tr>
<tr><td>2028 年 1 月 31 日</td><td>2027 年 8 月 1 日至 12 月 31 日出生新生兒的領取期限，依財政部目前規劃</td></tr>
</tbody></table></div>
<p>財政部把上述時程稱為「初步規劃」。立法院已於 2026 年 12 月 18 日通過決議，同意 2027 年度中央政府總預算案中的普發現金預算先行動支；行政院於 2026 年 12 月 23 日接獲同意函。登記網站何時啟動、登記細節如何辦理，行政院預計於 2027 年 1 月上旬再召開記者會說明。</p>
<h2>二、誰可以領？</h2>
<p>財政部目前公布的領取資格，原則上比照 2023 年及 2025 年普發現金方式，包括：</p>
<ul>
<li>國內現有戶籍國民。</li>
<li>取得居留許可的無戶籍國民。</li>
<li>取得永久居留許可的外國人。</li>
<li>大陸地區、港澳或外國人，為我國國民的配偶並取得居留許可者。</li>
<li>政府機關因公派駐國外人員，及其具我國國籍的眷屬。</li>
<li>2027 年 12 月 31 日前在國內出生的新生兒，依財政部規劃納入發放對象。</li>
</ul>
<p>這次普發現金預算為 NT$235,700,000,000 元，發放金額為每人 NT$10,000 元。</p>
<div class="eg-callout"><p class="eg-callout-label">還沒公布的部分</p><p>本輪「直接入帳」的完整適用對象名單、登記時要填哪些資料、預登記尾數分流對照表，財政部在 2026 年 12 月 23 日的新聞稿中尚未逐項公布。要等行政院 2027 年 1 月上旬的正式說明，不要先用過去年度的資料自行推定這一輪的細節。</p></div>
<h2>三、5 種領取方式</h2>
<h3>1. 登記入帳</h3>
<ul>
<li>2027 年 1 月 20 日至 1 月 24 日先開放預登記，並依身分證字號或居留證號尾數分流。</li>
<li>2027 年 1 月 25 日起全面開放登記入帳。</li>
<li>在 1 月 20 日至 1 月 24 日完成預登記者，列入 1 月 26 日首批入帳。</li>
<li>官方登記網站尚未公布。在財政部或行政院正式公布前，不要點選簡訊、LINE、社群貼文或陌生網站提供的「提前登記」連結。</li>
</ul>
<h3>2. 直接入帳</h3>
<ul>
<li>財政部已公布，首批入帳對象包含直接入帳民眾，入帳日為 2027 年 1 月 26 日。</li>
<li>本輪直接入帳的完整適用對象與作業細節尚未公布，請等行政院 2027 年 1 月上旬的正式說明。</li>
</ul>
<h3>3. ATM 領現</h3>
<ul>
<li>預計自 2027 年 2 月 15 日起開放。</li>
<li>可使用哪些金融機構、ATM 機臺與操作方式，等官方後續公告。</li>
</ul>
<h3>4. 郵局領現</h3>
<ul>
<li>預計自 2027 年 2 月 22 日起開放。</li>
<li>臨櫃要帶的文件與代領規定，等官方後續公告。</li>
</ul>
<h3>5. 造冊發放</h3>
<ul>
<li>特定偏鄉地區先於 2027 年 1 月 8 日至 1 月 12 日辦理造冊登記。</li>
<li>完成造冊登記者，自 2027 年 1 月 26 日起開放領取。</li>
<li>哪些地區與指定地點適用造冊發放，等官方後續公告。</li>
</ul>
<h2>四、現在可以先做什麼？</h2>
<ul>
<li>先記住 3 個日期：2027 年 1 月 20 日預登記開始、1 月 25 日全面開放登記、1 月 26 日首批入帳。</li>
<li>等行政院公布官方登記網站後，再從財政部或行政院官方網站進入，不要從陌生訊息附的連結進入。</li>
<li>如果想在農曆春節前收到款項，財政部建議多利用「登記入帳」，不必出門排隊。</li>
<li>不要提前把身分證字號、銀行帳號、信用卡資料、銀行密碼或簡訊驗證碼交給任何自稱可以「提前登記」的人或網站。</li>
</ul>
<h2>五、防詐提醒：政府不會這樣要你的資料</h2>
<p>刑事警察局提醒，詐騙集團可能假冒政府機關，透過簡訊、LINE 或社群平台散布「提前登記」、「確認領取資格」、「補填帳戶資料」或「逾期未領取」等訊息，再用假網站騙取個資與金融資料。</p>
<p>請記住以下原則：</p>
<ul>
<li><strong>不點擊不明連結：</strong>收到宣稱可提前登記、查詢資格或領取現金的訊息，先到政府官方網站查證，不要直接點訊息裡的網址。</li>
<li><strong>不提供個人及金融資料：</strong>不要依照陌生訊息指示，輸入身分證字號、銀行帳號、信用卡資料或簡訊驗證碼。</li>
<li><strong>不依指示操作 ATM 或網路銀行：</strong>政府不會要求民眾透過 ATM 解除分期付款、設定約定帳戶或轉帳，也不會要求提供銀行密碼或驗證碼才能領取現金。</li>
<li><strong>政府不會主動通知你去登錄：</strong>財政部歷次官方防詐提醒均指出，政府不會主動發送簡訊或電子郵件通知領錢或登錄，也不會主動以電話要求民眾到 ATM 或使用網路銀行操作轉帳。</li>
<li><strong>只認正式公布的官方網站：</strong>這一輪普發現金的唯一官方網站目前尚未公布。任何在官方公布前就要求你登記、填帳號或繳費的網站與訊息，都應先停下來查證。</li>
<li><strong>有疑問打 165：</strong>遇到可疑網站、簡訊或電話，撥打 165 反詐騙專線。若已提供個人或金融資料，刑事警察局提醒應立即聯繫銀行處理，並儘速向警方報案。</li>
</ul>
<h2>六、常見問題</h2>
<div class="eg-faq"><p class="eg-q">現在就可以登記了嗎？</p><p>不行。財政部表示目前尚未開放領取，預登記要到 2027 年 1 月 20 日才開始，而且官方登記網站尚未公布。</p></div>
<div class="eg-faq"><p class="eg-q">預登記只有 1 月 20 日一天嗎？</p><p>不是。預登記期間是 2027 年 1 月 20 日至 1 月 24 日，期間依身分證字號或居留證號尾數分流；1 月 25 日起全面開放登記入帳。</p></div>
<div class="eg-faq"><p class="eg-q">1 月 26 日一定領得到嗎？</p><p>財政部公布的首批入帳對象，包括 1 月 20 日至 1 月 24 日完成預登記者，以及直接入帳民眾，款項將於 1 月 26 日當日入帳。完成偏鄉造冊登記者，也自 1 月 26 日起開放領取。</p></div>
<div class="eg-faq"><p class="eg-q">不想上網登記，可以領現金嗎？</p><p>可以等後續管道：ATM 領現預計 2027 年 2 月 15 日開放，郵局領現預計 2 月 22 日開放。詳細操作與文件規定仍要等官方公告。</p></div>
<div class="eg-faq"><p class="eg-q">官方登記網站是哪一個？</p><p>尚未公布。行政院預計於 2027 年 1 月上旬說明相關細節及登記網站啟動事宜。在正式公布前，不要使用搜尋廣告、簡訊或社群訊息提供的登記網址。</p></div>
<div class="eg-faq"><p class="eg-q">直接入帳有哪些人適用？</p><p>財政部只公布首批入帳包含直接入帳民眾，尚未在這次新聞稿逐項公布本輪完整適用名單。請等行政院 2027 年 1 月上旬的正式說明，不要直接把過去年度名單當成本輪最終名單。</p></div>"""
GUIDE_FACTS_HTML = """<h3>關鍵事實對照</h3>
<ol>
<li>每人 NT$10,000 元、預算 NT$235,700,000,000 元——財政部 2026 年 10 月 8 日新聞稿：普發現金每人 1 萬元，歲出編列 2,357 億元。來源：財政部全球資訊網。</li>
<li>領取資格——財政部 2026 年 10 月 8 日新聞稿列出：國內現有戶籍國民、取得居留許可的無戶籍國民、取得永久居留許可的外國人、大陸地區／港澳／外國人為我國國民配偶並取得居留許可、政府機關因公派駐國外人員及其具我國國籍眷屬。同稿規劃將 2027 年 12 月 31 日前國內出生新生兒納入發放對象。來源：財政部全球資訊網。</li>
<li>一般領取期限與新生兒期限——財政部 2026 年 10 月 8 日新聞稿：一般民眾原則可領取至 2027 年 8 月 31 日；2027 年 8 月 1 日至 12 月 31 日出生新生兒，領取期限至 2028 年 1 月 31 日。來源：財政部全球資訊網。</li>
<li>預登記、全面開放與首批入帳——財政部 2026 年 12 月 23 日新聞稿：2027 年 1 月 20 日至 1 月 24 日開放登記網站預登記並依證號尾數分流，1 月 25 日起全面開放登記入帳，1 月 26 日為首批入帳日。同稿指出，首批包含預登記與直接入帳民眾；完成偏鄉造冊登記者自 1 月 26 日起開放領取。來源：財政部全球資訊網。</li>
<li>ATM 與郵局領現日期——財政部 2026 年 12 月 23 日新聞稿：ATM 領現於 2027 年 2 月 15 日開放，郵局領現於 2 月 22 日開放。來源：財政部全球資訊網。</li>
<li>官方登記網站尚未公布——財政部國庫署 2026 年 12 月 4 日新聞稿：正式啟動後應認明普發現金唯一官方網站，但該網站目前尚未公布。財政部 2026 年 12 月 23 日新聞稿：相關細節及登記網站啟動事宜，行政院將於 2027 年 1 月上旬另召開記者會說明。來源：財政部全球資訊網、行政院全球資訊網轉載財政部國庫署資訊。</li>
<li>防詐原則——刑事警察局 2026 年 12 月 20 日公告：詐騙集團可能透過簡訊、LINE 及社群平台散布假登記與假連結；民眾應不點擊不明連結、不提供身分證字號／銀行帳號／信用卡資料／簡訊驗證碼、不依指示操作 ATM 或網路銀行。同公告指出，政府不會要求民眾透過 ATM 解除分期付款、設定約定帳戶或進行轉帳，也不會要求提供銀行密碼或驗證碼才能領取現金。財政部歷次普發現金官方防詐提醒：政府不會主動發送簡訊或電子郵件通知領錢或登錄，也不會主動以電話要求至 ATM 或網銀操作轉帳。來源：內政部警政署刑事警察局、財政部全球資訊網。</li>
</ol>"""

GUIDE_LINKS_HTML = """<ul>
<li>財政部，2026 年 12 月 23 日，<a href="https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=6064a7b95432499a8fb315d761036e33" target="_blank" rel="noopener noreferrer">「『AI紅利全民共享』普發現金規劃於116年1月20日起開放預登記，民眾最快可於1月26日領取普發現金」</a></li>
<li>財政部，2026 年 10 月 8 日，<a href="https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=538f88e21aca46359e4ced28c7d8ce2e" target="_blank" rel="noopener noreferrer">「『AI紅利 全民共享』普發現金1萬元將於116年度中央政府總預算案完成法定程序後儘速發放」</a></li>
<li>財政部國庫署，2026 年 12 月 4 日，<a href="https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=78beacb247c84f02a108b61f890e54b4" target="_blank" rel="noopener noreferrer">「116年度普發現金1萬元尚未開始發放 提醒民眾留意假訊息，遇可疑網站或訊息請撥打165反詐騙專線」</a></li>
<li>行政院全球資訊網，2026 年 12 月 4 日，<a href="https://www.ey.gov.tw/Page/88F151FFCE5C741E/aa9f9cac-2472-4979-bbf8-30a0cedd1643" target="_blank" rel="noopener noreferrer">同題消費資（警）訊</a></li>
<li>內政部警政署刑事警察局，2026 年 12 月 20 日，<a href="https://www.cib.npa.gov.tw/ch/app/news/view?module=news&amp;id=1887&amp;serno=cbbfb800-9afd-4151-9a7c-3e253c35522c" target="_blank" rel="noopener noreferrer">「普發現金尚未發放 小心詐團假通知、假連結騙個資」</a></li>
</ul>"""

GUIDE_PENDING_HTML = """<ul>
<li>本輪普發現金唯一官方登記網站網址：尚未公布。</li>
<li>預登記尾數分流的完整對照表：尚未公布。</li>
<li>登記入帳要填寫或準備的完整資料清單：尚未公布。</li>
<li>本輪直接入帳的完整適用對象名單：尚未公布。</li>
<li>ATM 可使用的完整機臺範圍與操作步驟：尚未公布。</li>
<li>郵局領現的完整文件與代領規定：尚未公布。</li>
<li>造冊發放的完整適用地區與指定地點：尚未公布。</li>
</ul>"""

_EG_ARROW = '<span class="expand-more-arrow" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m5 9 7 7 7-7"/></svg></span>'

# 收合區塊互動（照測試站定稿）：手風琴一次只開一個、展開後捲動讓標題停在
# 固定頁首下方（扣頁首實際高度）；收合不捲、區內授權標籤開合不觸發捲動。
GUIDE_FOLD_SCRIPT = """<script>
(function(){
  var egFolds=[['eg-sources-toggle','eg-sources-body'],['eg-pending-toggle','eg-pending-body']].map(function(ids){
    return {toggle:document.getElementById(ids[0]), body:document.getElementById(ids[1])};
  }).filter(function(f){ return !!(f.toggle && f.body); });
  function egScrollToFold(f){
    requestAnimationFrame(function(){
      var header=document.querySelector('.site-header');
      var offset=(header?header.offsetHeight:0)+10;
      var top=f.toggle.getBoundingClientRect().top+window.pageYOffset-offset;
      if(window.matchMedia('(prefers-reduced-motion: reduce)').matches){
        var de=document.documentElement, prevBehavior=de.style.scrollBehavior;
        de.style.scrollBehavior='auto';
        window.scrollTo(0, Math.max(0,top));
        de.style.scrollBehavior=prevBehavior;
      }else{
        window.scrollTo({top:Math.max(0,top), behavior:'smooth'});
      }
    });
  }
  egFolds.forEach(function(f){
    f.toggle.addEventListener('click',function(e){
      e.stopPropagation();
      var opening=f.body.hidden;
      if(opening){
        egFolds.forEach(function(other){
          if(other!==f && !other.body.hidden){
            other.body.hidden=true;
            other.toggle.setAttribute('aria-expanded','false');
          }
        });
      }
      f.body.hidden=!opening;
      f.toggle.setAttribute('aria-expanded', opening?'true':'false');
      if(opening) egScrollToFold(f);
    });
  });
  document.addEventListener('click',function(e){
    egFolds.forEach(function(f){
      if(!f.body.hidden && !f.body.contains(e.target) && !f.toggle.contains(e.target)){
        f.body.hidden=true;
        f.toggle.setAttribute('aria-expanded','false');
      }
    });
  });
})();
</script>"""


def _guide_speech_text() -> str:
    # 中文朗讀稿：標題＋先講結論＋第一至第六節（不含查證註記與來源清單），
    # 由本文 HTML 去標籤產生，確保朗讀內容與頁面文字一致。
    text = re.sub(r"<[^>]+>", " ", GUIDE_MAIN_HTML)
    return GUIDE_TITLE + "。" + re.sub(r"\s+", " ", html.unescape(text)).strip()


GUIDE_SPEECH_ZH = _guide_speech_text()


def set_guide_playlist() -> None:
    global PLAYLIST
    PLAYLIST = [{
        "title": GUIDE_TITLE, "titleEn": GUIDE_TITLE,
        "region": "民生指南",
        "zhText": GUIDE_SPEECH_ZH, "enText": GUIDE_SPEECH_ZH,
        "href": "guide-1.html",
    }]


def render_guides(data: dict) -> str:
    lic = license_note_html(GUIDE_LICENSE_SOURCE)
    body = f"""<section class="story-page story-page--wide">{brand_block()}
<p class="eyebrow page-title-eyebrow">民生指南 · <span lang="en">EVERYDAY GUIDES</span></p>
<h1 class="visually-hidden">民生指南</h1>
<p class="eg-intro">{esc(GUIDE_INTRO)}</p>
<article class="story-row story-row--big eg-card"><div class="row-main">
<p class="row-meta"><span class="region-tag">民生指南</span><span>{GUIDE_DATE_LABEL}</span></p>
<h3><a href="guide-1.html">{esc(GUIDE_TITLE)}</a></h3>
<p class="row-summary">{esc(GUIDE_SUMMARY)}</p>
<a class="eg-read" href="guide-1.html"><span class="eg-read-text">閱讀全文</span><span class="eg-read-arrow" aria-hidden="true">↓</span></a>
{lic}<p class="row-actions"><span class="source-name">{esc(GUIDE_SOURCE_NAME)}</span></p>
</div></article>
</section>
<nav class="page-pagination" aria-label="民生指南導覽"><a href="support.html">← 支持</a><span>民生指南</span><a href="index.html">回到首頁</a></nav>"""
    return page_shell("民生指南｜譯界簡報 TransBrief", GUIDE_LIST_DESCRIPTION, body, "guides", "/guides.html", data["editionDate"])


def render_guide_article(data: dict) -> str:
    article_json = json.dumps({"@context": "https://schema.org", "@type": "NewsArticle", "headline": GUIDE_TITLE, "description": GUIDE_SUMMARY, "image": [f"{PUBLIC_ORIGIN}assets/images/share-1200x630.jpg"], "datePublished": GUIDE_PUBLISHED_ISO, "dateModified": GUIDE_PUBLISHED_ISO, "author": {"@type": "Organization", "name": "譯界簡報 TransBrief", "url": PUBLIC_ORIGIN}, "mainEntityOfPage": f"{PUBLIC_ORIGIN}guide-1.html", "publisher": {"@type": "Organization", "name": "譯界簡報 TransBrief", "logo": {"@type": "ImageObject", "url": f"{PUBLIC_ORIGIN}assets/images/icon-128.webp"}}}, ensure_ascii=False)
    lic = license_note_html(GUIDE_LICENSE_SOURCE)
    body = f"""<article class="story-page eg-article">
<p class="row-meta"><span class="region-tag">民生指南</span><span>發布：{GUIDE_DATE_LABEL}</span><span>最後更新：{GUIDE_DATE_LABEL}</span></p>
<h1>{esc(GUIDE_TITLE)}</h1>
<p class="eg-updated">最後更新：{GUIDE_DATE_LABEL}</p>
<div class="play-all"><button type="button" class="play-all-button play-all-en" data-play-track="0" data-play-end="1" data-play-lang="zh">▶ 中文</button></div>
{GUIDE_MAIN_HTML}
<section class="eg-sources">
<h2><button type="button" class="eg-fold-toggle" id="eg-sources-toggle" aria-expanded="false" aria-controls="eg-sources-body"><span>查證註記與資料來源</span>{_EG_ARROW}</button></h2>
<div class="eg-fold-body" id="eg-sources-body" hidden>
{GUIDE_FACTS_HTML}
<h3>官方來源連結</h3>
<div class="eg-license">{lic}</div>
{GUIDE_LINKS_HTML}
</div>
<h3><button type="button" class="eg-fold-toggle" id="eg-pending-toggle" aria-expanded="false" aria-controls="eg-pending-body"><span>尚未公布、寫稿時不得自行補上的事項</span>{_EG_ARROW}</button></h3>
<div class="eg-fold-body" id="eg-pending-body" hidden>
{GUIDE_PENDING_HTML}
</div>
</section>
<footer class="story-source">
<div class="story-source-row"><button type="button" class="share-button" data-share-title="{esc(GUIDE_TITLE)}">分享這則</button>
<a class="source-link" href="guides.html"><span class="source-name">民生指南</span> · 回專區</a></div>
</footer>
</article>
<nav class="page-pagination" aria-label="民生指南導覽"><a href="guides.html">← 民生指南</a><span>民生指南</span><a href="index.html">回到首頁</a></nav>
{GUIDE_FOLD_SCRIPT}"""
    return page_shell(f"譯界簡報 TransBrief｜{GUIDE_TITLE}", GUIDE_DESCRIPTION, body, "guides", "/guide-1.html", data["editionDate"], f'<script type="application/ld+json">{article_json}</script>')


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


def _normalize_numbers(obj):
    if isinstance(obj, str):
        return normalize_zh_numbers(obj)
    if isinstance(obj, list):
        return [_normalize_numbers(v) for v in obj]
    if isinstance(obj, dict):
        return {k: (v if k in ("url", "sourceUrl", "licenseUrl", "id", "sourceId") else _normalize_numbers(v)) for k, v in obj.items()}
    return obj


def load_data() -> dict:
    try:
        return _normalize_numbers(json.loads(DATA_PATH.read_text(encoding="utf-8")))
    except FileNotFoundError as exc:
        raise RuntimeError(f"找不到新聞資料檔案：{DATA_PATH.name}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"news.json 格式錯誤：第 {exc.lineno} 行，第 {exc.colno} 欄：{exc.msg}") from exc


def render_sitemap(data: dict) -> str:
    updated = str(data.get("updatedAt") or data.get("editionDate") or "")[:10]
    paths = ["index.html", "taiwan.html", "international.html", "today.html"] + [f"news-{idx}.html" for idx in range(1, len(data["newsList"]) + 1)] + ["support.html", "yesterday.html", "privacy.html", "impact.html", "guides.html", "guide-1.html"]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path in paths:
        loc = PUBLIC_ORIGIN if path == "index.html" else f"{PUBLIC_ORIGIN}{path}"
        lines.append(f"  <url><loc>{esc(loc)}</loc><lastmod>{esc(updated)}</lastmod></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def render_feed(data: dict) -> str:
    items = []
    for idx, item in enumerate(data["newsList"], 1):
        items.append(
            f"  <item><title>{esc(item['title']['zh'])}</title>"
            f"<link>{PUBLIC_ORIGIN}news-{idx}.html</link>"
            f"<guid>{PUBLIC_ORIGIN}news-{idx}.html#{esc(data['editionDate'])}</guid>"
            f"<description>{esc(zh_summary(item))}</description>"
            f"<category>{esc(category_label(item))}</category></item>"
        )
    ranked = sorted(data["newsList"],
                    key=lambda x: (-int(x.get("importance") or 3),
                                   0 if zone_of(x) == "taiwan" else 1))[:3]
    feed_hook = "本版重點：" + "；".join(x["title"]["zh"] for x in ranked)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0"><channel>'
        "<title>譯界簡報 TransBrief</title>"
        f"<link>{PUBLIC_ORIGIN}</link>"
        f"<description>{esc(feed_hook)}</description>"
        "<language>zh-Hant</language>\n" + "\n".join(items) + "\n</channel></rss>\n"
    )


def main() -> int:
    try:
        data = load_data()
        errors = validate(data)
        if errors:
            raise RuntimeError("資料未通過驗證：\n" + "\n".join(f"- {error}" for error in errors))
        set_playlist(data)
        _share_b64 = ROOT / "assets" / "images" / "share-1200x630.jpg.b64"
        if _share_b64.exists():
            (ROOT / "assets" / "images" / "share-1200x630.jpg").write_bytes(base64.b64decode(_share_b64.read_text()))
        write_atomically(ROOT / "index.html", render_home(data))
        for idx, item in enumerate(data["newsList"], 1):
            write_atomically(ROOT / f"news-{idx}.html", render_story(data, idx, item))
        write_atomically(ROOT / "impact.html", render_impact(data))
        write_atomically(ROOT / "support.html", render_support(data))
        write_atomically(ROOT / "privacy.html", render_privacy(data))
        write_atomically(ROOT / "yesterday.html", render_yesterday(data))
        write_atomically(ROOT / "guides.html", render_guides(data))
        set_guide_playlist()
        write_atomically(ROOT / "guide-1.html", render_guide_article(data))
        set_playlist(data)
        write_atomically(ROOT / "today.html", render_today(data))
        write_atomically(ROOT / "taiwan.html", render_zone(data, "taiwan"))
        write_atomically(ROOT / "international.html", render_zone(data, "international"))
        write_atomically(ROOT / "sitemap.xml", render_sitemap(data))
        write_atomically(ROOT / "feed.xml", render_feed(data))
        routes = {"routes": [{"path": "/", "title": "首頁"}, {"path": "/taiwan.html", "title": "台灣區"}, {"path": "/international.html", "title": "國際區"}, {"path": "/today.html", "title": "今日新聞"}, {"path": "/yesterday.html", "title": "昨日短片"}, {"path": "/support.html", "title": "支持"}, {"path": "/guides.html", "title": "民生指南"}]}
        route_json = json.dumps(routes, ensure_ascii=False, separators=(",", ":"))
        write_atomically(ROOT / "manus-routes.json", route_json + "\n")
        write_atomically(ROOT / "public" / "manus-routes.json", route_json + "\n")
    except (RuntimeError, OSError) as exc:
        print(f"FAIL: 無法產生網站：{exc}")
        return 1
    print(f"PASS: generated 6 pages + news-1..{len(data['newsList'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
