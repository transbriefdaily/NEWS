"""TransBrief v2 靜態網站產生器（階段5）。

只用標準函式庫。所有外部文字先跳脫；JSON-LD 另外跳脫 </script>。
缺原文連結、7+7 不完整、GA4 ID 格式錯誤時直接失敗，不產生半成品。
"""
from __future__ import annotations
import html, json, re
from pathlib import Path
from typing import Any, Mapping
from xml.sax.saxutils import escape as xml_escape

BRAND_ZH="譯界簡報"; BRAND_EN="TransBrief"
NAV=[("index.html","首頁"),("taiwan.html","台灣區"),("international.html","國際區"),("today.html","今日新聞"),("yesterday.html","昨日短片"),("support.html","支持"),("font.html","字體")]
GA_RE=re.compile(r"^G-[A-Z0-9]{6,20}$")

def esc(v:Any)->str: return html.escape(str(v),quote=True)
def json_ld(data:Mapping[str,Any])->str:
    return json.dumps(data,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")

def validate_site_input(bundle:Mapping[str,Any],config:Mapping[str,Any])->list[str]:
    errors=[]; stories=bundle.get("stories",[]); edition=bundle.get("edition",{})
    tw=[s for s in stories if s.get("zone")=="taiwan"]; intl=[s for s in stories if s.get("zone")=="international"]
    if len(tw)!=7 or len(intl)!=7: errors.append(f"必須台灣7+國際7，目前{len(tw)}+{len(intl)}")
    for s in stories:
        if not s.get("source",{}).get("url"): errors.append(f"{s.get('storyId')} 缺原文連結")
        if not s.get("source",{}).get("licenseUrl"): errors.append(f"{s.get('storyId')} 缺授權連結")
    ga=config.get("ga4MeasurementId")
    if ga and not GA_RE.fullmatch(str(ga)): errors.append("GA4 Measurement ID 格式錯誤")
    if not config.get("siteUrl","").startswith("https://"): errors.append("siteUrl 必須是 HTTPS")
    return errors

CSS="""
:root{--bg:#07111f;--panel:#0e1d31;--panel2:#12263f;--text:#f4f7fb;--muted:#b8c6d8;--accent:#7dd3fc;--line:#24425f;--fs:18px}
*{box-sizing:border-box}body{margin:0;background:linear-gradient(180deg,#07111f,#0a1830);color:var(--text);font-family:system-ui,-apple-system,'Noto Sans TC',sans-serif;font-size:var(--fs);line-height:1.65}
a{color:var(--accent)}header{position:sticky;top:0;background:rgba(7,17,31,.96);border-bottom:1px solid var(--line);z-index:5}
.wrap{max-width:1120px;margin:auto;padding:0 20px}.brand{padding:18px 0 8px;color:var(--accent);font-size:clamp(30px,5vw,52px);font-weight:900;letter-spacing:.02em}.brand small{display:block;font-size:.42em;letter-spacing:.18em}
nav{display:flex;gap:8px;overflow:auto;padding:10px 0 16px}nav a{white-space:nowrap;text-decoration:none;color:var(--text);border:1px solid var(--line);padding:7px 14px;border-radius:999px}nav a.active{background:var(--accent);color:#062033;font-weight:800}
main{padding:28px 0 110px}.hook{font-size:clamp(26px,4vw,44px);line-height:1.35;font-weight:900;margin:12px 0}.hook-en{color:var(--muted);font-size:20px}.updated{color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:18px;margin-top:24px}.card{background:linear-gradient(160deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:20px;padding:22px;box-shadow:0 12px 32px rgba(0,0,0,.25)}
.card.featured{grid-column:span 2}.meta{color:var(--accent);font-weight:700;font-size:15px}.card h2,.card h3{line-height:1.4;margin:8px 0}.en{color:var(--muted)}.impact{border-left:4px solid var(--accent);background:rgba(125,211,252,.08);padding:12px 14px;border-radius:10px;margin:16px 0}
.actions{display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}button,.btn{border:1px solid var(--line);background:#173653;color:var(--text);border-radius:999px;padding:9px 15px;font-size:16px;cursor:pointer;text-decoration:none}
.player{position:fixed;left:0;right:0;bottom:0;background:#0b1b2e;border-top:1px solid var(--line);padding:10px 16px;display:flex;gap:10px;align-items:center;justify-content:center;z-index:10}.player button{white-space:nowrap}.player span{max-width:420px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--muted)}
footer{border-top:1px solid var(--line);padding:28px 0 90px;color:var(--muted)}.social{display:flex;gap:12px;flex-wrap:wrap}.big{font-size:22px;font-weight:800}
@media(max-width:720px){.grid{grid-template-columns:1fr}.card.featured{grid-column:span 1}.wrap{padding:0 14px}main{padding-top:18px}.player{justify-content:flex-start;overflow:auto}}
"""

JS="""
const Player=(()=>{let state='idle',queue=[],idx=0,lang='zh',rate=1,page=document.body.dataset.page||'';
function speakNext(){if(idx>=queue.length){state='idle';setLabel('本版播放完成');return;}
 const u=new SpeechSynthesisUtterance(queue[idx]);u.lang=lang==='zh'?'zh-TW':'en-US';u.rate=lang==='en'?rate*0.85:rate;
 u.onend=()=>{idx++;speakNext();};speechSynthesis.speak(u);state='playing';setLabel(queue[idx].slice(0,42));}
function setLabel(t){const e=document.getElementById('player-label');if(e)e.textContent=t;}
function play(texts,l,r=1){speechSynthesis.cancel();queue=texts;idx=0;lang=l;rate=r;speakNext();track('audio_play',{language:l,page});}
function toggle(){if(state==='playing'){speechSynthesis.pause();state='paused';setLabel('已暫停');}else if(state==='paused'){speechSynthesis.resume();state='playing';setLabel('繼續播放');}}
function stop(){speechSynthesis.cancel();state='idle';queue=[];idx=0;setLabel('已停止');}
return{play,toggle,stop,get state(){return state}}})();
window.TransBriefPlayer=Player;
function track(name,params={}){window.dataLayer=window.dataLayer||[];window.dataLayer.push({event:name,...params});if(window.gtag)gtag('event',name,params);}
document.addEventListener('click',e=>{const b=e.target.closest('[data-speech]');if(b){const d=JSON.parse(b.dataset.speech);Player.play(d.texts,d.lang,parseFloat(document.getElementById('speed')?.value||'1'));return;}
 if(e.target.id==='pause-btn')Player.toggle();if(e.target.id==='stop-btn')Player.stop();
 const s=e.target.closest('[data-social]');if(s)track('social_click',{platform:s.dataset.social});});
let sent50=false,sentBottom=false;addEventListener('scroll',()=>{const h=document.documentElement,p=(h.scrollTop+h.clientHeight)/h.scrollHeight;
 if(p>.5&&!sent50){sent50=true;track('scroll_50')}if(p>.95&&!sentBottom){sentBottom=true;track('scroll_bottom')}});
function setFont(px){document.documentElement.style.setProperty('--fs',px+'px');localStorage.setItem('tb-font',px)}
const saved=localStorage.getItem('tb-font');if(saved)setFont(saved);
"""

def speech_attr(texts,lang):
    return esc(json.dumps({"texts":texts,"lang":lang},ensure_ascii=False))

def story_texts(s,lang,homepage=False):
    if homepage: return [s["title"][lang],s["summary"][lang]]
    texts=[s["title"][lang],s["summary"][lang],s["content"][lang]]
    if s["impact"].get("relevant"): texts.append(s["impact"][lang])
    return texts

def card(s,featured=False,homepage=False):
    zone="台灣區" if s["zone"]=="taiwan" else "國際區"
    impact=""
    if s["impact"].get("relevant"):
        label="在地影響 · Local impact" if s["zone"]=="taiwan" else f"台灣影響（{'直接' if s['impact']['kind']=='direct' else '間接'}） · Taiwan impact"
        impact=f'<section class="impact"><strong>{esc(label)}</strong><p>{esc(s["impact"]["zh"])}</p><p class="en">{esc(s["impact"]["en"])}</p></section>'
    return f'''<article class="card {'featured' if featured else ''}" id="{esc(s['storyId'])}">
<div class="meta">{esc(s['category']['zh'])} · {zone} · {esc(s['source']['publishedAt'][:16].replace('T',' '))}</div>
<h2>{esc(s['title']['zh'])}</h2><p class="en">{esc(s['title']['en'])}</p>
<p>{esc(s['summary']['zh'])}</p><p class="en">{esc(s['summary']['en'])}</p>{impact}
<p class="en">{esc(s['source']['attribution'])} · <a href="{esc(s['source']['licenseUrl'])}">授權條款</a></p>
<div class="actions"><a class="btn" href="{esc(s['source']['url'])}" target="_blank" rel="noopener">閱讀原文 ↗</a>
<a class="btn" href="news-{esc(s['storyId'])}.html">新聞頁</a>
<button data-speech="{speech_attr(story_texts(s,'zh',homepage),'zh')}">播放中文</button>
<button data-speech="{speech_attr(story_texts(s,'en',homepage),'en')}">Play in English</button></div></article>'''

def layout(title,page,body,config,description="台灣區與國際區新聞，每日更新。"):
    ga=config.get("ga4MeasurementId"); ga_html=""
    if ga:
        ga_html=f'<script async src="https://www.googletagmanager.com/gtag/js?id={esc(ga)}"></script><script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag("js",new Date());gtag("config","{esc(ga)}");</script>'
    nav="".join(f'<a class="{"active" if href==page else ""}" href="{href}">{label}</a>' for href,label in NAV)
    ld=json_ld({"@context":"https://schema.org","@type":"WebSite","name":f"{BRAND_ZH} {BRAND_EN}","url":config["siteUrl"],"inLanguage":["zh-Hant","en"]})
    return f'''<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}｜{BRAND_ZH} {BRAND_EN}</title><meta name="description" content="{esc(description)}">
<meta property="og:title" content="{esc(title)}｜{BRAND_ZH} {BRAND_EN}"><meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{esc(config['siteUrl'].rstrip('/'))}/share.svg"><link rel="alternate" type="application/rss+xml" href="feed.xml">
<style>{CSS}</style><script type="application/ld+json">{ld}</script>{ga_html}</head>
<body data-page="{esc(page)}"><header><div class="wrap"><div class="brand">{BRAND_ZH} <small>{BRAND_EN.upper()}</small></div><nav>{nav}</nav></div></header>
<main><div class="wrap">{body}</div></main>
<footer><div class="wrap"><p class="big">{BRAND_ZH} {BRAND_EN}</p><div class="social">
<a data-social="youtube" href="https://www.youtube.com/@TransBriefDaily">YouTube 訂閱</a>
<a data-social="facebook" href="https://www.facebook.com/profile.php?id=61597968384284">Facebook</a>
<a data-social="instagram" href="https://www.instagram.com/transbrief/">Instagram</a>
<a href="https://transbriefdaily.substack.com">電子報</a></div>
<p>中文在上，英文在下。Taiwan and world news, explained for Taiwan.</p></div></footer>
<div class="player"><button id="pause-btn">暫停／繼續</button><button id="stop-btn">停止</button>
<label>速度 <select id="speed"><option>0.85</option><option selected>1</option><option>1.15</option></select></label>
<span id="player-label">語音播放器</span></div><script>{JS}</script></body></html>'''

def build_site(bundle,config,outdir):
    errors=validate_site_input(bundle,config)
    if errors: raise ValueError("；".join(errors))
    out=Path(outdir); out.mkdir(parents=True,exist_ok=True)
    stories={s["storyId"]:s for s in bundle["stories"]}; edition=bundle["edition"]
    tw=[stories[i] for i in edition["taiwanStoryIds"]]; intl=[stories[i] for i in edition["internationalStoryIds"]]
    featured=[stories[i] for i in edition["homepage"]["featuredStoryIds"]]
    updated=edition["publishedAt"][:16].replace("T"," ")
    home=f'<p class="updated">最後更新：{esc(updated)}（台灣時間）</p><h1 class="hook">{esc(edition["hook"]["zh"])}</h1><p class="hook-en">{esc(edition["hook"]["en"])}</p><section class="grid">'+"".join(card(s,True,True) for s in featured)+'</section>'
    pages={"index.html":layout("首頁","index.html",home,config)}
    def zone_page(title,items,page):
        body=f'<h1 class="hook">{title}</h1><p class="updated">最後更新：{esc(updated)}（台灣時間）· 共 {len(items)} 則</p><section class="grid">'+"".join(card(s,i<3) for i,s in enumerate(items))+"</section>"
        return layout(title,page,body,config)
    pages["taiwan.html"]=zone_page("台灣區",tw,"taiwan.html")
    pages["international.html"]=zone_page("國際區",intl,"international.html")
    pages["today.html"]=zone_page("今日新聞",tw+intl,"today.html")
    pages["yesterday.html"]=layout("昨日短片","yesterday.html",'<h1 class="hook">昨日短片</h1><p>到 YouTube 看昨日新聞短片。</p><p><a class="btn big" data-social="youtube" href="https://www.youtube.com/@TransBriefDaily">YouTube 訂閱與觀看</a></p>',config)
    pages["support.html"]=layout("支持","support.html",'<h1 class="hook">支持譯界簡報 TransBrief</h1><p>網站與 YouTube 是主要平台；Facebook、Instagram 與電子報把讀者帶回來。</p><div class="social"><a class="btn big" data-social="youtube" href="https://www.youtube.com/@TransBriefDaily">訂閱 YouTube</a><a class="btn" href="https://transbriefdaily.substack.com">訂閱電子報</a></div>',config)
    pages["font.html"]=layout("字體","font.html",'<h1 class="hook">字體大小</h1><p>選擇閱讀字體大小。</p><div class="actions"><button onclick="setFont(16)">小</button><button onclick="setFont(18)">中</button><button onclick="setFont(21)">大</button><button onclick="setFont(24)">特大</button></div>',config)
    pages["404.html"]=layout("找不到頁面","404.html",'<h1 class="hook">找不到這一頁</h1><p><a href="index.html">回到首頁</a></p>',config)
    for s in tw+intl:
        body='<section class="grid">'+card(s,True)+'</section>'
        pages[f"news-{s['storyId']}.html"]=layout(s["title"]["zh"],f"news-{s['storyId']}.html",body,config,s["summary"]["zh"])
    for name,content in pages.items(): (out/name).write_text(content,encoding="utf-8")
    base=config["siteUrl"].rstrip("/")+"/"
    items="".join(f"<item><title>{xml_escape(s['title']['zh'])}</title><link>{xml_escape(base+'news-'+s['storyId']+'.html')}</link><description>{xml_escape(s['summary']['zh'])}</description><pubDate>{xml_escape(s['source']['publishedAt'])}</pubDate></item>" for s in tw+intl)
    (out/"feed.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{BRAND_ZH} {BRAND_EN}</title><link>{xml_escape(base)}</link><description>台灣區與國際區新聞</description>{items}</channel></rss>',encoding="utf-8")
    urls="".join(f"<url><loc>{xml_escape(base+name)}</loc></url>" for name in pages if name!="404.html")
    (out/"sitemap.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',encoding="utf-8")
    (out/"share.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><rect width="1200" height="630" fill="#07111f"/><text x="70" y="270" font-size="92" font-weight="900" fill="#7dd3fc">{BRAND_ZH}</text><text x="74" y="380" font-size="64" fill="#f4f7fb">{BRAND_EN}</text><text x="74" y="470" font-size="36" fill="#b8c6d8">台灣區與國際區新聞 · 每日更新</text></svg>',encoding="utf-8")
    return sorted(p.name for p in out.iterdir())
