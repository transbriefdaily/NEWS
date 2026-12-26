"""TransBrief v2 靜態網站產生器（階段5）。

只用標準函式庫。所有外部文字先跳脫；JSON-LD 另外跳脫 </script>。
缺原文連結、7+7 不完整、GA4 ID 格式錯誤時直接失敗，不產生半成品。
版面依使用者 2026-12-25 逐頁修正與全做決定（授權浮現＋10項特色，照層次排版），
2026-12-27 使用者指示分享／訂閱鈕對齊初手版後改為：頁首右上「分享這一頁」（全頁，比照初手版 page_shell）；
頁尾社群連結第一項是 YouTube 訂閱大鈕「▶ 訂閱 YouTube 每日短片」（全頁，比照初手版 SOCIAL_LINKS）；
內文區訂閱鈕維持放在英文播放鍵右手邊（昨日短片／支持頁放主要動作區）；「分享這則」只放單篇頁內文
（與來源連結同列），卡片／列表不放；來源名稱直接連原文；無「新聞頁」按鈕；播放鈕靠左縮小，
2026-12-27 B 批對齊：授權改初手版 PR #21 樣式（短標籤「授權」在原文鈕上方原地展開成條狀面板、
再點或點別處收合），授權顯示去重比照 PR #22（同一段授權/署名文字一卡只出現一次），
NewsArticle／Organization JSON-LD 補 image、author、publisher logo（比照 PR #36）；
文字「中文／English」，播放全部「中文七則／English (7)」（今日十四則比照）。
FB/IG 頁尾小圖示、Portaly 支持、電子報表單、折疊展開、英文折疊、compact 播放器。
"""
from __future__ import annotations
import html, json, re
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.sax.saxutils import escape as xml_escape

BRAND_ZH = "譯界簡報"; BRAND_EN = "TransBrief"
YOUTUBE_URL = "https://www.youtube.com/@TransBriefDaily"
YOUTUBE_SUBSCRIBE_URL = "https://www.youtube.com/@TransBriefDaily?sub_confirmation=1"
FACEBOOK_URL = "https://www.facebook.com/profile.php?id=61597968384284"
INSTAGRAM_URL = "https://www.instagram.com/transbrief/"
SUBSTACK_URL = "https://transbriefdaily.substack.com"
PORTALY_URL = "https://portaly.cc/transbriefdaily/support"
NAV = [("index.html","首頁"),("taiwan.html","台灣區"),("international.html","國際區"),
       ("today.html","今日新聞"),("yesterday.html","昨日短片"),("support.html","支持")]
GA_RE = re.compile(r"^G-[A-Z0-9]{6,20}$")
SEO_KEYWORDS = "台灣新聞,國際新聞,TransBrief,譯界簡報,台灣影響,雙語新聞"

def esc(v: Any) -> str: return html.escape(str(v), quote=True)
def json_ld(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")

def validate_site_input(bundle: Mapping[str, Any], config: Mapping[str, Any]) -> list[str]:
    errors = []; stories = bundle.get("stories", [])
    tw = [s for s in stories if s.get("zone") == "taiwan"]
    intl = [s for s in stories if s.get("zone") == "international"]
    if len(tw) != 7 or len(intl) != 7:
        errors.append(f"必須台灣7+國際7，目前{len(tw)}+{len(intl)}")
    for s in stories:
        src = s.get("source", {})
        if not src.get("url"): errors.append(f"{s.get('storyId')} 缺原文連結")
        if not src.get("licenseUrl"): errors.append(f"{s.get('storyId')} 缺授權連結")
        if not src.get("name", {}).get("zh"): errors.append(f"{s.get('storyId')} 缺來源名稱")
        if src.get("name", {}).get("zh") == "測試來源":
            errors.append(f"{s.get('storyId')} 不得使用測試來源")
    ga = config.get("ga4MeasurementId")
    if ga and not GA_RE.fullmatch(str(ga)): errors.append("GA4 Measurement ID 格式錯誤")
    if not config.get("siteUrl", "").startswith("https://"):
        errors.append("siteUrl 必須是 HTTPS")
    return errors

CSS = """
:root{--bg:#07111f;--panel:#0e1d31;--panel2:#12263f;--text:#f4f7fb;--muted:#b8c6d8;--accent:#7dd3fc;--line:#24425f;--fs:18px;--player-h:52px}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:linear-gradient(180deg,#07111f,#0a1830);color:var(--text);font-family:system-ui,-apple-system,'Noto Sans TC',sans-serif;font-size:var(--fs);line-height:1.65;padding-bottom:var(--player-h)}
a{color:var(--accent)}header{position:sticky;top:0;background:rgba(7,17,31,.97);border-bottom:1px solid var(--line);z-index:20}
.wrap{max-width:1120px;margin:auto;padding:0 20px}
.skip-link{position:absolute;left:-9999px}.skip-link:focus{left:12px;top:12px;background:#fff;color:#000;padding:8px;z-index:99}
.brand-row{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:14px 0 4px}
.brand{display:flex;align-items:center;gap:12px;text-decoration:none;color:var(--accent);font-size:clamp(28px,4.6vw,48px);font-weight:900;line-height:1.1}
.brand small{display:block;font-size:13px;letter-spacing:.16em;color:var(--muted)}
.seal{display:grid;place-items:center;width:52px;height:52px;border:2px solid var(--accent);border-radius:14px;font-size:30px;flex:none}
.yt-big{display:inline-flex;align-items:center;gap:6px;background:#ff0033;color:#fff!important;text-decoration:none;font-weight:900;font-size:16px;padding:9px 16px;border-radius:999px;box-shadow:0 6px 18px rgba(255,0,51,.3)}
.yt-big:hover{filter:brightness(1.12)}
.share-button{font-size:13px;padding:5px 10px}
.header-share{margin-left:auto;flex:0 0 auto;white-space:nowrap}
.footer-yt{margin:16px 0 6px}
nav{display:flex;gap:8px;overflow:auto;padding:10px 0 14px}nav a,nav button{white-space:nowrap;text-decoration:none;color:var(--text);border:1px solid var(--line);background:transparent;padding:7px 14px;border-radius:999px;font-size:16px;cursor:pointer}
nav a.active{background:var(--accent);color:#062033;font-weight:800}
main{padding:24px 0 44px}.hook{font-size:clamp(25px,4vw,42px);line-height:1.35;font-weight:900;margin:10px 0}
.hook-en{color:var(--muted);font-size:19px}.updated,.muted{color:var(--muted)}
.hero-actions{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0}
.entries{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:18px 0}
.entries a{border:1px solid var(--line);border-radius:14px;padding:10px 12px;text-decoration:none;color:var(--text);background:rgba(125,211,252,.07);font-weight:800;text-align:center;white-space:nowrap}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:18px;margin-top:20px}
.card{background:linear-gradient(160deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:20px;padding:22px;box-shadow:0 12px 32px rgba(0,0,0,.25)}
.card.featured{grid-column:span 2}.meta{color:var(--accent);font-weight:700;font-size:15px}
.card h2,.card h3{line-height:1.4;margin:8px 0}.card h2 a{color:var(--text);text-decoration:none}
.en{color:var(--muted)}.impact{border-left:4px solid var(--accent);background:rgba(125,211,252,.08);padding:12px 14px;border-radius:10px;margin:16px 0}
.source-line{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:flex-end;margin-top:14px}
.source-name{font-weight:700;font-size:13px;color:var(--accent);text-decoration:none;background:rgba(125,211,252,.1);border:1px solid var(--line);padding:3px 9px;border-radius:999px}
.license{color:var(--muted);font-size:13px;text-align:right;margin:6px 0 0}
details.english-fold{margin-top:12px;border-top:1px dashed var(--line);padding-top:10px}
details.english-fold summary{cursor:pointer;color:var(--muted);font-weight:700}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px;align-items:center;justify-content:flex-start}
.actions .spacer{flex:1 1 auto}
.hero-actions{align-items:center;justify-content:flex-start}
.hero-actions button{font-size:15px;padding:8px 14px}
button,.btn{border:1px solid var(--line);background:#173653;color:var(--text);border-radius:999px;padding:9px 15px;font-size:16px;cursor:pointer;text-decoration:none}
.big{font-size:21px;font-weight:900;padding:12px 22px}
.folded[hidden]{display:none}.expand-more{margin:18px 0;font-weight:900}
.pagination{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:26px 0}
.pagination a{border:1px solid var(--line);border-radius:999px;padding:9px 16px;text-decoration:none;color:var(--text)}
.support-panel{border:1px solid var(--line);border-radius:20px;padding:24px;background:linear-gradient(160deg,var(--panel2),var(--panel))}
footer{border-top:1px solid var(--line);padding:28px 0 34px;color:var(--muted)}
.footer-grid{display:grid;grid-template-columns:1.4fr 1fr;gap:28px}
.social-icons{display:flex;gap:10px;align-items:center;margin-top:14px}
.social-icons a.icon{display:grid;place-items:center;width:34px;height:34px;border:1px solid var(--line);border-radius:50%;text-decoration:none;color:var(--text);font-weight:900;font-size:16px;flex:none}
.social-icons a.text-link{font-size:15px}
.newsletter-form{display:flex;gap:8px;flex-wrap:wrap}.newsletter-form input{padding:10px 12px;border-radius:999px;border:1px solid var(--line);min-width:210px;font-size:16px}
.player{position:fixed;left:0;right:0;bottom:0;height:var(--player-h);max-height:var(--player-h);background:#0b1b2e;border-top:1px solid var(--line);padding:6px 10px;display:flex;gap:6px;align-items:center;justify-content:center;z-index:30;font-size:13px;flex-wrap:nowrap;overflow:hidden}
.player[hidden]{display:none}
.player button,.player select{height:36px;min-height:36px;padding:4px 10px;font-size:13px;white-space:nowrap;flex:none;border-radius:999px}
.player .player-main{width:40px;padding:4px 0;font-size:16px}
.player-info{display:flex;align-items:center;gap:8px;min-width:0;flex:1 1 auto}
#player-title{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:300px;font-size:13px}
#player-meta{color:var(--muted);white-space:nowrap;font-size:12px}
#player-progress{flex:1 1 90px;min-width:50px;max-width:220px;height:20px}
.watermark{position:fixed;right:14px;bottom:calc(var(--player-h) + 10px);opacity:.14;font-weight:900;color:var(--accent);pointer-events:none;z-index:1;font-size:15px}

.timeline-panel{border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin:18px 0;background:rgba(125,211,252,.05)}
.edition-timeline{display:flex;align-items:center;gap:0}
.edition-timeline .slot{display:flex;flex-direction:column;align-items:center;gap:2px;color:var(--muted);font-size:14px;min-width:64px}
.edition-timeline .dot{width:13px;height:13px;border-radius:50%;border:2px solid var(--line);background:transparent}
.edition-timeline .slot.current{color:var(--accent);font-weight:900}
.edition-timeline .slot.current .dot{background:var(--accent);border-color:var(--accent);box-shadow:0 0 0 5px rgba(125,211,252,.18)}
.edition-timeline .track{flex:1;height:2px;background:var(--line);margin-bottom:22px}
.reading-progress{margin-top:12px;font-size:14px;color:var(--muted);display:flex;align-items:center;gap:12px}
.reading-progress .bar{flex:1;height:8px;border-radius:99px;background:rgba(125,211,252,.15);overflow:hidden}
.reading-progress .fill{display:block;height:100%;width:0;background:var(--accent);border-radius:99px;transition:width .2s}
.shorts-strip{display:flex;gap:14px;overflow-x:auto;padding:6px 2px 14px;scroll-snap-type:x mandatory}
.short-card{flex:0 0 210px;scroll-snap-align:start;border:1px solid var(--line);border-radius:16px;padding:18px;text-decoration:none;color:var(--text);background:linear-gradient(160deg,rgba(255,0,51,.16),var(--panel))}
.short-card .play{display:grid;place-items:center;width:46px;height:46px;border-radius:50%;background:#ff0033;color:#fff;font-size:20px;margin-bottom:12px}
.short-card strong{display:block;line-height:1.4}.short-card span{color:var(--muted);font-size:14px}
.cat-chip{display:inline-block;padding:1px 10px;border-radius:999px;font-size:13px;font-weight:900;color:#07111f;background:var(--cat,#7dd3fc);vertical-align:1px}
.impact-meter{display:flex;align-items:center;gap:10px;margin-top:10px;font-size:13px;color:var(--muted)}
.impact-meter .bar{flex:0 0 120px;height:7px;border-radius:99px;background:rgba(125,211,252,.16);overflow:hidden}
.impact-meter .fill{display:block;height:100%;background:var(--accent);border-radius:99px}
.impact-path{display:grid;grid-template-columns:1fr 22px 1.4fr 22px 1fr;align-items:stretch;gap:4px;margin:16px 0}
.impact-path .step{border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:rgba(125,211,252,.06);font-size:14px;line-height:1.5}
.impact-path .step b{display:block;color:var(--accent);font-size:13px;letter-spacing:.08em}
.impact-path .arrow{display:grid;place-items:center;color:var(--accent);font-weight:900}
.next-teaser{margin:14px 0 0;font-size:14px;color:var(--muted)}
.next-teaser a{color:var(--muted);text-decoration:none}.next-teaser a:hover{color:var(--accent)}
.card.read{opacity:.58}.card.read h2 a{color:var(--muted)}
.license-wrap{display:block;box-sizing:border-box;max-width:100%;text-align:right;margin:6px 0 2px;cursor:pointer}
.license-label{display:inline-block;color:var(--muted);font-size:13px;text-decoration:underline;text-underline-offset:3px}
.license-wrap .license-note{display:none;box-sizing:border-box;width:100%;max-width:100%;margin:6px 0 4px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:#0b1b2e;color:var(--text);text-align:left;line-height:1.6;overflow-wrap:anywhere;word-break:break-word}
.license-wrap.is-open .license-note{display:block}
.license-wrap:hover .license-note{display:block}
.license-note .license-link{color:inherit;text-decoration:underline}
.key-numbers{display:flex;flex-wrap:wrap;gap:14px;margin:18px 0}
.key-number{border:1px solid var(--line);border-radius:16px;padding:14px 20px;background:rgba(125,211,252,.06);text-align:center}
.key-number strong{display:block;font-size:34px;line-height:1.15;color:var(--accent)}
.key-number span{font-size:13px;color:var(--muted)}
.related-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin:14px 0 26px}
.related-card{border:1px solid var(--line);border-radius:16px;padding:16px 18px;text-decoration:none;color:var(--text);background:var(--panel)}
.related-card strong{display:block;line-height:1.45;margin-top:8px}
@media(max-width:720px){
 .grid{grid-template-columns:1fr}.card.featured{grid-column:span 1}.wrap{padding:0 14px}
 .brand{font-size:27px}.seal{width:42px;height:42px;font-size:24px}.yt-big{font-size:13px;padding:8px 11px;white-space:nowrap}
 .footer-grid{grid-template-columns:1fr}
 .hero-actions{flex-wrap:nowrap;gap:7px}
 .hero-actions button{font-size:13px;padding:7px 10px;white-space:nowrap}
 .entries{grid-template-columns:repeat(3,1fr);gap:7px}
 .entries a{font-size:13px;padding:8px 2px;border-radius:11px}
 .entries a:last-child{grid-column:span 3;padding:7px 2px}
 :root{--player-h:44px}
 .player{justify-content:flex-start;padding:4px 6px;gap:4px;font-size:11px}
 .player button,.player select{height:28px;min-height:28px;padding:2px 6px;font-size:11px}
 .player .player-main{width:32px;font-size:13px}
 #player-title{max-width:48px;font-size:11px}#player-meta{display:none}#player-progress{display:none}
 #player-jump{max-width:56px}
 .impact-path{grid-template-columns:1fr;gap:6px}.impact-path .arrow{transform:rotate(90deg)}
 .related-grid{grid-template-columns:1fr}.short-card{flex-basis:172px}
 .edition-timeline .slot{min-width:52px}.key-number strong{font-size:27px}
}
"""

JS = """
const Tracks=JSON.parse(document.getElementById('playlist-data')?.textContent||'[]');
const Player=(()=>{let state='idle',idx=0,lang='zh',rate=1,queue=[];
 const el=id=>document.getElementById(id);
 function label(){const t=Tracks[idx];if(el('player-title'))el('player-title').textContent=t?t.title[lang]:'本版新聞';
  if(el('player-meta'))el('player-meta').textContent=Tracks.length?`${idx+1}／${Tracks.length} · ${lang==='zh'?'中文':'English'}`:'';
  if(el('player-jump'))el('player-jump').value=String(idx);
  if(el('player-toggle'))el('player-toggle').textContent=state==='playing'?'⏸':'▶';}
 function speak(){if(idx>=Tracks.length){state='idle';label();if(el('player-title'))el('player-title').textContent='本版播放完成';return;}
  queue=Tracks[idx].texts[lang];let qi=0;state='playing';label();
  const next=()=>{if(qi>=queue.length){idx++;speak();return;}
   const u=new SpeechSynthesisUtterance(queue[qi]);u.lang=lang==='zh'?'zh-TW':'en-US';u.rate=lang==='en'?rate*0.75:rate;
   u.onend=()=>{qi++;if(el('player-progress'))el('player-progress').value=String(Math.round(qi/queue.length*100));next();};
   speechSynthesis.speak(u);};next();}
 function play(i=0,l=lang){if(!Tracks.length)return;speechSynthesis.cancel();idx=Math.max(0,Math.min(i,Tracks.length-1));lang=l;
  el('player').hidden=false;track('audio_play',{language:l,page:document.body.dataset.page});speak();}
 function toggle(){if(state==='playing'){speechSynthesis.pause();state='paused';}
  else if(state==='paused'){speechSynthesis.resume();state='playing';}
  else{play(idx,lang);return;}label();}
 function stop(){speechSynthesis.cancel();state='idle';label();}
 function setRate(r){rate=r;if(el('player-speed'))el('player-speed').textContent=r+'×';}
 return{play,toggle,stop,setRate,get state(){return state},get lang(){return lang}};
})();
window.TransBriefPlayer=Player;
function track(name,params={}){window.dataLayer=window.dataLayer||[];window.dataLayer.push({event:name,...params});
 if(window.gtag)gtag('event',name,{page_path:location.pathname,page_title:document.title,...params});}

const readSet=new Set(JSON.parse(localStorage.getItem('tb-read')||'[]'));
function markRead(id){if(!id)return;readSet.add(id);localStorage.setItem('tb-read',JSON.stringify([...readSet]));
 document.querySelectorAll(`[data-story-id="${id}"]`).forEach(c=>c.classList.add('read'));}
document.querySelectorAll('[data-story-id]').forEach(c=>{if(readSet.has(c.dataset.storyId))c.classList.add('read')});
if(document.body.dataset.page.startsWith('news-'))markRead(document.body.dataset.page.slice(5,-5));
const licenseWraps=[...document.querySelectorAll('.license-wrap')];
const closeLicense=el=>{el.classList.remove('is-open');el.setAttribute('aria-expanded','false');};
const toggleLicense=el=>{const willOpen=!el.classList.contains('is-open');
 licenseWraps.forEach(closeLicense);
 if(willOpen){el.classList.add('is-open');el.setAttribute('aria-expanded','true');}
 else el.blur();};
licenseWraps.forEach(el=>{
 el.addEventListener('click',e=>{
  if(e.target.closest('a'))return;
  if(e.target.closest('.license-note'))return;
  toggleLicense(el);});
 el.addEventListener('keydown',e=>{
  if(e.key==='Enter'||e.key===' '){e.preventDefault();toggleLicense(el);}
  if(e.key==='Escape'){closeLicense(el);el.blur();}});
});
document.addEventListener('click',e=>{
 if(!e.target.closest('.license-wrap'))licenseWraps.forEach(closeLicense);});
document.addEventListener('click',e=>{
 const rl=e.target.closest('[data-story-open]');if(rl)markRead(rl.dataset.storyOpen);
 const b=e.target.closest('[data-play-index]');if(b){Player.play(Number(b.dataset.playIndex),b.dataset.playLang||'zh');return;}
 const all=e.target.closest('[data-play-all]');if(all){Player.play(0,all.dataset.playAll);return;}
 if(e.target.id==='player-toggle')Player.toggle();
 if(e.target.id==='player-stop')Player.stop();
 if(e.target.id==='player-prev')Player.play(Math.max(0,Number(document.getElementById('player-jump').value||0)-1),Player.lang);
 if(e.target.id==='player-next')Player.play(Number(document.getElementById('player-jump').value||0)+1,Player.lang);
 if(e.target.id==='player-lang')Player.play(Number(document.getElementById('player-jump').value||0),Player.lang==='zh'?'en':'zh');
 if(e.target.id==='player-speed'){const speeds=[0.85,1,1.15,1.3];const cur=parseFloat(e.target.textContent)||1;
  Player.setRate(speeds[(speeds.indexOf(cur)+1)%speeds.length]);}
 const ex=e.target.closest('[data-expand-more]');if(ex){const box=document.getElementById(ex.dataset.expandMore);
  const open=box.hidden;box.hidden=!open;ex.setAttribute('aria-expanded',String(open));
  ex.textContent=open?'收合 ▴':ex.dataset.label;}
 const s=e.target.closest('[data-social]');if(s)track('social_click',{platform:s.dataset.social});
 const story=e.target.closest('[data-story-open]');if(story)track('story_open',{story_id:story.dataset.storyOpen});
 const share=e.target.closest('.share-button');if(share){const payload={title:share.dataset.shareTitle||document.title,url:location.href};
  const original=share.textContent;
  const copied=ok=>{share.textContent=ok?'連結已複製':'複製失敗，請複製網址';setTimeout(()=>{share.textContent=original;},2000);};
  const fallback=()=>{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(payload.url).then(()=>copied(true),()=>copied(false));}
   else{try{const ta=document.createElement('textarea');ta.value=payload.url;document.body.appendChild(ta);ta.select();copied(document.execCommand('copy'));ta.remove();}catch(_){copied(false);}}};
  if(navigator.share){navigator.share(payload).catch(err=>{if(!err||err.name!=='AbortError')fallback();});}
  else fallback();
  track('share_click',{});}
});
document.getElementById('player-jump')?.addEventListener('change',e=>Player.play(Number(e.target.value),Player.lang));
let sent50=false,sentBottom=false;addEventListener('scroll',()=>{const h=document.documentElement;
 const fill=document.getElementById('read-progress-fill');
 if(fill){const max=h.scrollHeight-h.clientHeight;fill.style.width=(max>0?Math.min(100,h.scrollTop/max*100):100)+'%';}
 const p=(h.scrollTop+h.clientHeight)/h.scrollHeight;
 if(p>.5&&!sent50){sent50=true;track('scroll_50')}if(p>.95&&!sentBottom){sentBottom=true;track('scroll_bottom')}});
setTimeout(()=>{if(!document.hidden)track('stay_5_seconds')},5000);
function setFont(px){document.documentElement.style.setProperty('--fs',px+'px');localStorage.setItem('tb-font',px)}
const saved=localStorage.getItem('tb-font');if(saved)setFont(saved);
document.getElementById('font-toggle')?.addEventListener('click',()=>{
 const sizes=[16,18,21,24];const cur=parseInt(getComputedStyle(document.documentElement).getPropertyValue('--fs'))||18;
 setFont(sizes[(sizes.indexOf(cur)+1)%sizes.length]);});
"""

def story_texts(s, lang, homepage=False):
    if homepage: return [s["title"][lang], s["summary"][lang]]
    texts = [s["title"][lang], s["summary"][lang], s["content"][lang]]
    if s["impact"].get("relevant"): texts.append(s["impact"][lang])
    return texts

def playlist(stories, homepage=False):
    return [{"title": s["title"],
             "texts": {"zh": story_texts(s, "zh", homepage),
                       "en": story_texts(s, "en", homepage)}} for s in stories]


CATEGORY_COLORS = {"安全與外交": "#fda4af", "能源與物價": "#fcd34d", "金融與貿易": "#6ee7b7",
                   "科技與供應鏈": "#93c5fd", "氣候與災害": "#5eead4", "健康與社會": "#c4b5fd",
                   "文化與生活": "#f9a8d4"}
def cat_chip(s):
    color = CATEGORY_COLORS.get(s["category"]["zh"], "#7dd3fc")
    return (f'<span class="cat-chip" style="--cat:{color}">{esc(s["category"]["zh"])}</span>')
def impact_meter(s):
    kind = s["impact"].get("kind")
    width = {"direct": 88, "indirect": 56}.get(kind, min(92, max(30, int(s.get("importance", 3)) * 20)))
    return (f'<div class="impact-meter" aria-label="影響強度"><span>影響強度</span>'
            f'<span class="bar"><span class="fill" style="width:{width}%"></span></span></div>')
def impact_path(s):
    kind = "直接影響" if s["impact"].get("kind") == "direct" else "間接影響"
    return (f'<div class="impact-path" aria-label="台灣影響路徑">'
            f'<div class="step"><b>事件</b>{esc(s["title"]["zh"])}</div><div class="arrow">→</div>'
            f'<div class="step"><b>傳導</b>{esc(s["impact"]["zh"])}</div><div class="arrow">→</div>'
            f'<div class="step"><b>台灣</b>{kind}，請留意後續發展與辦理方式。</div></div>')
def license_note_text(source):
    """授權顯示文字（初手版 PR #22 顯示層去重，B3）：授權文字與署名
    兩欄內容相同時只顯示一次，不同才以「 · 」併列；兩者皆空時
    用「依原始來源條款」。作法對照初手版 license_note_html。"""
    lic = str(source.get("license") or "").strip()
    attr = str(source.get("attribution") or "").strip()
    parts = [lic] if lic else []
    if attr and attr != lic:
        parts.append(attr)
    return " · ".join(parts) or "依原始來源條款"

def license_block(s):
    """授權標籤（初手版 PR #21 樣式，B1）：短標籤「授權」，放在原文鈕
    上方；點開原地展開成條狀面板（不絕對定位、不溢出、不遮擋），
    再點或點別處收合，滑鼠停留也展開；行為邏輯在頁尾 JS。"""
    src = s["source"]
    return (f'<span class="license-wrap" tabindex="0" role="button" aria-label="授權資訊" '
            f'aria-expanded="false"><span class="license-label">授權</span>'
            f'<small class="license-note">{esc(license_note_text(src))} · '
            f'<a class="license-link" href="{esc(src["licenseUrl"])}" target="_blank" '
            f'rel="noopener noreferrer">授權條款</a></small></span>')

def source_line(s):
    return (f'<p class="source-line"><a class="source-name" href="{esc(s["source"]["url"])}" '
            f'target="_blank" rel="noopener noreferrer" '
            f'aria-label="來源：{esc(s["source"]["name"]["zh"])}（閱讀原文）" '
            f'title="來源：{esc(s["source"]["name"]["zh"])}（閱讀原文）">'
            f'{esc(s["source"]["name"]["zh"])} ↗</a></p>')

def card(s, index=0, featured=False, homepage=False, full=False, next_story=None, show_path=False):
    zone = "台灣區" if s["zone"] == "taiwan" else "國際區"
    impact = ""
    if s["impact"].get("relevant"):
        label = ("在地影響 · Local impact" if s["zone"] == "taiwan"
                 else f"台灣影響（{'直接' if s['impact']['kind']=='direct' else '間接'}） · Taiwan impact")
        impact = (f'<section class="impact"><strong>{esc(label)}</strong>'
                  f'<p>{esc(s["impact"]["zh"])}</p><p class="en">{esc(s["impact"]["en"])}</p>'
                  f'{impact_meter(s)}</section>')
    gv_top = ""
    if s.get("sourceId") == "global_voices":
        # 作者署名置於文首（對照初手版 gv_top_attribution_html）：只放
        # 來源名、原文與 CC BY 連結，不重複整段授權文字——同一段授權
        # 文字在一張卡只出現一次（授權面板內），顯示層去重（B3）。
        gv_top = (f'<p class="license">來源：{esc(s["source"]["name"]["zh"])}'
                  f'（{esc(s["source"]["name"]["en"])}） · '
                  f'<a href="{esc(s["source"]["url"])}" target="_blank" rel="noopener noreferrer">原文</a> · '
                  f'<a href="{esc(s["source"]["licenseUrl"])}" target="_blank" rel="noopener noreferrer">CC BY</a>'
                  f'，經摘要改寫</p>')
    english_open = " open" if full else ""
    content_zh = f'<p>{esc(s["content"]["zh"])}</p>' if full else ""
    path = impact_path(s) if (show_path and s["zone"] == "international"
                              and s["impact"].get("relevant")) else ""
    teaser = (f'<p class="next-teaser">下一則：<a data-story-open="{esc(next_story["storyId"])}" '
              f'href="news-{esc(next_story["storyId"])}.html">{esc(next_story["title"]["zh"])} →</a></p>'
              if next_story else "")
    # 「分享這則」只放單篇頁內文（full），比照初手版：卡片／列表不放（2026-12-27 對齊）
    share_btn = (f'<button class="share-button" data-share-title="{esc(s["title"]["zh"])}">分享這則</button>'
                 if full else "")
    return f'''<article class="card {'featured' if featured else ''}" id="{esc(s['storyId'])}" data-story-id="{esc(s['storyId'])}">
<div class="meta">{cat_chip(s)} {zone} · {esc(s['source']['publishedAt'][:16].replace('T',' '))}（台灣時間）</div>
<h2><a data-story-open="{esc(s['storyId'])}" href="news-{esc(s['storyId'])}.html">{esc(s['title']['zh'])}</a></h2>
<p>{esc(s['summary']['zh'])}</p>{content_zh}
<details class="english-fold" lang="en"{english_open}><summary>{esc(s['title']['en'])}</summary>
<p class="en">{esc(s['summary']['en'])}</p><p class="en">{esc(s['content']['en'])}</p></details>
{path}{impact}{gv_top}
<div class="actions"><button data-play-index="{index}" data-play-lang="zh">▶ 中文</button>
<button data-play-index="{index}" data-play-lang="en">▶ English</button>
<span class="spacer"></span>
{share_btn}</div>
{license_block(s)}
{source_line(s)}{teaser}</article>'''

def folded_cards(stories, uid, label, start_index=0):
    nxt = lambda i: stories[i + 1] if i + 1 < len(stories) else None
    if len(stories) <= 3:
        return '<section class="grid">' + "".join(
            card(s, start_index + i, i < 3, next_story=nxt(i)) for i, s in enumerate(stories)) + "</section>"
    head = "".join(card(s, start_index + i, True, next_story=nxt(i)) for i, s in enumerate(stories[:3]))
    rest = "".join(card(s, start_index + i, next_story=nxt(i)) for i, s in enumerate(stories[3:], 3))
    btn_label = f"展開{label}其餘 {len(stories[3:])} 則 ▾"
    return (f'<section class="grid">{head}</section>'
            f'<button type="button" class="expand-more" data-expand-more="{uid}" '
            f'data-label="{esc(btn_label)}" aria-expanded="false">{esc(btn_label)}</button>'
            f'<section class="grid folded" id="{uid}" hidden>{rest}</section>')

def social_footer():
    return f'''<nav class="social-icons" aria-label="追蹤 {BRAND_ZH} {BRAND_EN}">
<a class="icon" data-social="facebook" href="{FACEBOOK_URL}" target="_blank" rel="noopener noreferrer" aria-label="Facebook 粉專" title="Facebook 粉專">f</a>
<a class="icon" data-social="instagram" href="{INSTAGRAM_URL}" target="_blank" rel="noopener noreferrer" aria-label="Instagram" title="Instagram">◎</a>
<a class="text-link" data-social="substack" href="{SUBSTACK_URL}" target="_blank" rel="noopener noreferrer">電子報</a>
<a class="text-link" href="{PORTALY_URL}" target="_blank" rel="noopener noreferrer">支持／捐贈</a></nav>'''

def layout(title, page, body, config, description="台灣區與國際區新聞，每日更新。",
           tracks: Sequence[Mapping[str, Any]] = (), og_type="website",
           extra_ld: str = ""):
    ga = config.get("ga4MeasurementId"); ga_html = ""
    if ga:
        ga_html = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={esc(ga)}"></script>'
                   f'<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}'
                   f'gtag("js",new Date());gtag("config","{esc(ga)}");</script>')
    nav = "".join(f'<a class="{"active" if href==page else ""}" href="{href}">{label}</a>'
                  for href, label in NAV)
    base = config["siteUrl"].rstrip("/") + "/"
    canonical = base + ("" if page == "index.html" else page)
    org_ld = json_ld({"@context": "https://schema.org", "@type": "NewsMediaOrganization",
                      "name": f"{BRAND_ZH} {BRAND_EN}", "url": base,
                      "logo": {"@type": "ImageObject", "url": base + "icon.svg"},
                      "sameAs": [YOUTUBE_URL, FACEBOOK_URL, INSTAGRAM_URL, SUBSTACK_URL]})
    jump_options = "".join(
        f'<option value="{i}">第{i+1}則</option>' for i in range(len(tracks)))
    playlist_json = json_ld({"tracks": list(tracks)}) if False else json.dumps(
        list(tracks), ensure_ascii=False).replace("<", "\\u003c")
    return f'''<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}｜{BRAND_ZH} {BRAND_EN}</title>
<meta name="description" content="{esc(description)}"><meta name="keywords" content="{SEO_KEYWORDS}">
<link rel="canonical" href="{esc(canonical)}"><link rel="icon" href="icon.svg" type="image/svg+xml">
<meta name="robots" content="max-image-preview:large">
<meta property="og:type" content="{esc(og_type)}"><meta property="og:url" content="{esc(canonical)}">
<meta property="og:site_name" content="{BRAND_ZH} {BRAND_EN}">
<meta property="og:title" content="{esc(title)}｜{BRAND_ZH} {BRAND_EN}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:image" content="{esc(base)}share.svg">
<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{BRAND_ZH} {BRAND_EN}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}｜{BRAND_ZH} {BRAND_EN}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{esc(base)}share.svg">
<link rel="alternate" type="application/rss+xml" title="{BRAND_ZH} {BRAND_EN}" href="feed.xml">
<style>{CSS}</style><script type="application/ld+json">{org_ld}</script>{extra_ld}{ga_html}</head>
<body data-page="{esc(page)}"><a class="skip-link" href="#main">跳至主要內容</a>
<header><div class="wrap"><div class="brand-row">
<a class="brand" href="index.html"><span class="seal">譯</span><span>{BRAND_ZH} {BRAND_EN}<small>{BRAND_ZH} {BRAND_EN.upper()} · GLOBAL NEWS IN CHINESE</small></span></a>
<button type="button" class="share-button header-share" data-share-title="{BRAND_ZH} {BRAND_EN}">分享這一頁</button></div>
<nav aria-label="主要導覽">{nav}<button type="button" id="font-toggle" aria-label="切換字體大小">字體</button></nav></div></header>
<div class="watermark" aria-hidden="true">{BRAND_ZH} {BRAND_EN}</div>
<main id="main"><div class="wrap">{body}</div></main>
<footer><div class="wrap footer-grid"><div><p class="big">{BRAND_ZH} {BRAND_EN}</p>
<p>內容依各原始來源條款整理與摘要，資料每日 07:00、12:00 與 18:00（台灣時間）更新。若發現錯誤，請先以原始來源為準。</p>
<p class="footer-yt"><a class="yt-big" data-social="youtube" href="{YOUTUBE_SUBSCRIBE_URL}" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube 每日短片</a></p>
{social_footer()}<p>中文在上，英文在下。Taiwan and world news, explained for Taiwan.</p></div>
<section><h2>每日電子報</h2><p>每天一封，三版重點一次看完。</p>
<form class="newsletter-form" action="{SUBSTACK_URL}/api/v1/free?nojs=true" method="post" target="_blank">
<label>電子信箱 <input type="email" name="email" required placeholder="you@example.com"></label>
<button type="submit">訂閱</button></form></section></div></footer>
<div class="player" id="player" hidden>
<button type="button" class="player-main" id="player-toggle" aria-label="播放或暫停">▶</button>
<div class="player-info"><strong id="player-title">本版新聞</strong><span id="player-meta"></span>
<input type="range" id="player-progress" min="0" max="100" value="0" aria-label="播放進度"></div>
<select id="player-jump" aria-label="跳到第幾則">{jump_options}</select>
<button type="button" id="player-prev" aria-label="上一則">⏮</button>
<button type="button" id="player-next" aria-label="下一則">⏭</button>
<button type="button" id="player-speed" aria-label="播放速度">1×</button>
<button type="button" id="player-lang" aria-label="切換語言">EN</button>
<button type="button" id="player-stop" aria-label="停止">停止</button></div>
<script id="playlist-data" type="application/json">{playlist_json}</script>
<script>{JS}</script></body></html>'''

def subscribe_button():
    return (f'<a class="yt-big" data-social="youtube" href="{YOUTUBE_SUBSCRIBE_URL}" '
            f'target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube</a>')

_CN_NUM = {7: "七", 14: "十四"}
def play_all_actions(count):
    zh = f"中文{_CN_NUM.get(count, count)}則"
    return (f'<div class="hero-actions"><button data-play-all="zh">▶ {zh}</button>'
            f'<button data-play-all="en">▶ English ({count})</button>'
            f'{subscribe_button()}</div>')

def build_site(bundle, config, outdir):
    errors = validate_site_input(bundle, config)
    if errors: raise ValueError("；".join(errors))
    out = Path(outdir); out.mkdir(parents=True, exist_ok=True)
    stories = {s["storyId"]: s for s in bundle["stories"]}; edition = bundle["edition"]
    tw = [stories[i] for i in edition["taiwanStoryIds"]]
    intl = [stories[i] for i in edition["internationalStoryIds"]]
    featured = [stories[i] for i in edition["homepage"]["featuredStoryIds"]]
    updated = edition["publishedAt"][:16].replace("T", " ")
    slot = str(edition.get("slot", "0700"))
    slots = [("0700", "07:00", "早版"), ("1200", "12:00", "午版"), ("1800", "18:00", "晚版")]
    timeline = '<div class="edition-timeline" aria-label="每日三版時間">' + '<span class="track"></span>'.join(
        f'<span class="slot{" current" if code == slot else ""}"><span class="dot"></span>{label}<small>{name}</small></span>'
        for code, label, name in slots) + "</div>"
    shorts_strip = ('<h2>昨日短片</h2><div class="shorts-strip">'
        + "".join(
            f'<a class="short-card" data-social="youtube" href="{YOUTUBE_URL}" target="_blank" rel="noopener noreferrer">'
            f'<span class="play">▶</span><strong>{t}</strong><span>{d}</span></a>'
            for t, d in [("台灣區短片", "昨日台灣重點一分鐘"), ("國際區短片", "國際新聞對台灣的影響"),
                         ("每日短片", "三版重點短片合輯")])
        + "</div>")
    home = f'''<p class="updated">最後更新：{esc(updated)}（台灣時間）</p>
<h1 class="hook">{esc(edition["hook"]["zh"])}</h1><p class="hook-en">{esc(edition["hook"]["en"])}</p>
<div class="hero-actions"><button data-play-all="zh">▶ 中文</button>
<button data-play-all="en">▶ English</button>
{subscribe_button()}</div>
<section class="timeline-panel">{timeline}
<div class="reading-progress"><span>本版 14 則 · 約 3 分鐘</span>
<span class="bar"><span class="fill" id="read-progress-fill"></span></span></div></section>
<div class="entries"><a href="taiwan.html">台灣區 · 7則</a><a href="international.html">國際區 · 7則</a>
<a href="today.html">今日新聞 · 14則</a><a href="yesterday.html">🎬 昨日短片</a></div>
<h2>本版重要新聞</h2><section class="grid">''' + "".join(
        card(s, i, True, True, next_story=featured[i + 1] if i + 1 < len(featured) else None,
             show_path=True) for i, s in enumerate(featured)) + "</section>" + shorts_strip
    pages = {"index.html": layout("首頁", "index.html", home, config,
                                  tracks=playlist(featured, True))}
    def zone_page(title, items, page):
        body = (f'<h1 class="hook">{title}</h1>'
                f'<p class="updated">最後更新：{esc(updated)}（台灣時間）· 共 {len(items)} 則</p>'
                + play_all_actions(len(items))
                + folded_cards(items, f"fold-{page}", title))
        return layout(title, page, body, config, tracks=playlist(items))
    pages["taiwan.html"] = zone_page("台灣區", tw, "taiwan.html")
    pages["international.html"] = zone_page("國際區", intl, "international.html")
    today_body = (f'<h1 class="hook">今日新聞</h1><p class="updated">最後更新：{esc(updated)}（台灣時間）</p>'
                  + play_all_actions(len(tw) + len(intl)) +
                  '<h2>台灣區 · TAIWAN</h2>' + folded_cards(tw, "fold-today-tw", "台灣區", 0) +
                  '<h2>國際區 · INTERNATIONAL</h2>' + folded_cards(intl, "fold-today-intl", "國際區", 7) +
                  '<p>也可以分開看<a href="taiwan.html">台灣區</a>與<a href="international.html">國際區</a>。</p>')
    pages["today.html"] = layout("今日新聞", "today.html", today_body, config,
                                 tracks=playlist(tw + intl))
    pages["yesterday.html"] = layout(
        "昨日短片", "yesterday.html",
        f'''<h1 class="hook">昨日重點短片</h1>
<p>每天一分鐘，看懂國際新聞對台灣的影響。短片挑選昨日三版中與台灣最相關的新聞。</p>
<p><a class="yt-big" data-social="youtube" href="{YOUTUBE_SUBSCRIBE_URL}" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube 看每日短片</a></p>
<p>今日最新新聞請看<a href="index.html">首頁</a>。</p>''', config)
    pages["support.html"] = layout(
        "支持", "support.html",
        f'''<h1 class="hook">支持{BRAND_ZH} {BRAND_EN}</h1>
<p>讓有來源依據的新聞整理，繼續被看見。網站與 YouTube 是主要平台；Facebook、Instagram 與電子報把讀者帶回來。</p>
<section class="support-panel"><h2>如果這份簡報對你有幫助</h2>
<p>你可以透過 Portaly 支持{BRAND_ZH} {BRAND_EN}的持續整理與維護。支持完全出於自願，不會影響網站內容的閱讀權限，也不代表任何新聞立場或投資建議。</p>
<div class="actions"><a class="btn big" href="{PORTALY_URL}" target="_blank" rel="noopener noreferrer">前往 Portaly 支持{BRAND_ZH} {BRAND_EN} ↗</a>
<a class="yt-big" data-social="youtube" href="{YOUTUBE_SUBSCRIBE_URL}" target="_blank" rel="noopener noreferrer">▶ 訂閱 YouTube</a>
<a class="btn" data-social="substack" href="{SUBSTACK_URL}" target="_blank" rel="noopener noreferrer">訂閱電子報</a></div>
<p class="muted">小提醒：捐贈頁由 Portaly 提供。付款方式、個人資料與退款規則，請以 Portaly 頁面當下顯示的資訊為準。</p></section>
<nav class="pagination" aria-label="支援頁導覽"><a href="index.html">← 回到首頁</a><span>支援頁</span>
<a href="news-{esc((tw+intl)[0]['storyId'])}.html">開始閱讀第一則 →</a></nav>''', config)
    pages["font.html"] = layout(
        "字體", "font.html",
        '<h1 class="hook">字體大小</h1><p>選擇閱讀字體大小，或用上方導覽的「字體」按鈕循環切換。</p>'
        '<div class="actions"><button onclick="setFont(16)">小</button><button onclick="setFont(18)">中</button>'
        '<button onclick="setFont(21)">大</button><button onclick="setFont(24)">特大</button></div>', config)
    pages["404.html"] = layout("找不到頁面", "404.html",
                               '<h1 class="hook">找不到這一頁</h1><p><a href="index.html">回到首頁</a></p>', config)
    all_stories = tw + intl
    for idx, s in enumerate(all_stories):
        prev_s = all_stories[idx - 1] if idx > 0 else None
        next_s = all_stories[idx + 1] if idx + 1 < len(all_stories) else None
        prev_html = (f'<a href="news-{esc(prev_s["storyId"])}.html">← 上一則：{esc(prev_s["title"]["zh"])}</a>'
                     if prev_s else '<a href="index.html">← 回到首頁</a>')
        next_html = (f'<a href="news-{esc(next_s["storyId"])}.html">下一則：{esc(next_s["title"]["zh"])} →</a>'
                     if next_s else '<a href="today.html">今日新聞 →</a>')
        article_base = config["siteUrl"].rstrip("/") + "/"
        article_ld = '<script type="application/ld+json">' + json_ld({
            "@context": "https://schema.org", "@type": "NewsArticle",
            "headline": s["title"]["zh"], "description": s["summary"]["zh"],
            "image": [article_base + "share.svg"],
            "datePublished": s["source"]["publishedAt"],
            "author": {"@type": "Organization", "name": f"{BRAND_ZH} {BRAND_EN}",
                       "url": article_base},
            "mainEntityOfPage": article_base + f"news-{s['storyId']}.html",
            "publisher": {"@type": "Organization", "name": f"{BRAND_ZH} {BRAND_EN}",
                          "logo": {"@type": "ImageObject",
                                   "url": article_base + "icon.svg"}}}) + "</script>"
        nums = []
        for m in re.finditer(r"(\d[\d,\.]*\s*(?:%|億|萬|倍|元|人|年|天|小時|分鐘))",
                             s["title"]["zh"] + s["summary"]["zh"] + s["content"]["zh"]):
            v = m.group(1).replace(" ", "")
            if v not in nums: nums.append(v)
        key_numbers = ('<div class="key-numbers" aria-label="重點數字">' + "".join(
            f'<div class="key-number"><strong>{esc(v)}</strong><span>重點數字</span></div>'
            for v in nums[:3]) + "</div>") if nums else ""
        related = [x for x in all_stories if x["storyId"] != s["storyId"]
                   and x["category"]["zh"] == s["category"]["zh"]]
        related += [x for x in all_stories if x["storyId"] != s["storyId"]
                    and x not in related and x["zone"] == s["zone"]]
        related_html = ('<h2>相關新聞</h2><div class="related-grid">' + "".join(
            f'<a class="related-card" data-story-open="{esc(x["storyId"])}" href="news-{esc(x["storyId"])}.html">'
            f'{cat_chip(x)}<strong>{esc(x["title"]["zh"])}</strong></a>'
            for x in related[:2]) + "</div>") if related else ""
        body = ('<section class="grid">' + card(s, 0, True, False, True) + "</section>"
                + key_numbers + related_html
                + f'<nav class="pagination" aria-label="新聞導覽">{prev_html}'
                f'<span>{idx+1}／{len(all_stories)}</span>{next_html}</nav>')
        pages[f"news-{s['storyId']}.html"] = layout(
            s["title"]["zh"], f"news-{s['storyId']}.html", body, config,
            s["summary"]["zh"], tracks=playlist([s]), og_type="article", extra_ld=article_ld)
    for name, content in pages.items():
        (out / name).write_text(content, encoding="utf-8")
    base = config["siteUrl"].rstrip("/") + "/"
    items = "".join(
        f"<item><title>{xml_escape(s['title']['zh'])}</title>"
        f"<link>{xml_escape(base+'news-'+s['storyId']+'.html')}</link>"
        f"<guid>{xml_escape(base+'news-'+s['storyId']+'.html')}</guid>"
        f"<description>{xml_escape(s['summary']['zh'])}</description>"
        f"<pubDate>{xml_escape(s['source']['publishedAt'])}</pubDate></item>"
        for s in all_stories)
    (out / "feed.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f'<title>{BRAND_ZH} {BRAND_EN}</title><link>{xml_escape(base)}</link>'
        f'<description>台灣區與國際區新聞</description>{items}</channel></rss>', encoding="utf-8")
    urls = "".join(
        f"<url><loc>{xml_escape(base + ('' if name=='index.html' else name))}</loc>"
        f"<lastmod>{xml_escape(edition['publishedAt'][:10])}</lastmod></url>"
        for name in pages if name != "404.html")
    (out / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
        encoding="utf-8")
    (out / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {base}sitemap.xml\n", encoding="utf-8")
    (out / "share.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630">'
        f'<rect width="1200" height="630" fill="#07111f"/>'
        f'<text x="70" y="270" font-size="92" font-weight="900" fill="#7dd3fc">{BRAND_ZH}</text>'
        f'<text x="74" y="380" font-size="64" fill="#f4f7fb">{BRAND_EN}</text>'
        f'<text x="74" y="470" font-size="36" fill="#b8c6d8">台灣區與國際區新聞 · 每日更新</text></svg>',
        encoding="utf-8")
    (out / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">'
        '<rect width="128" height="128" rx="24" fill="#07111f"/>'
        '<text x="64" y="88" font-size="72" font-weight="900" text-anchor="middle" fill="#7dd3fc">譯</text></svg>',
        encoding="utf-8")
    return sorted(p.name for p in out.iterdir())
