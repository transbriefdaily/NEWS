#!/usr/bin/env python3
"""redesign-v2 純邏輯：分區、排序、鉤子、2+1、影響隱藏、發布門檻。"""
from __future__ import annotations
import re
from datetime import datetime, timezone, timedelta

CATEGORIES = ["安全與外交","能源與物價","金融與貿易","科技與供應鏈","氣候與災害","健康與社會","文化與生活"]
ZONE_STORY_TARGET = 7  # 每區目標則數（完整版）
ZONE_STORY_MIN = 4     # 彈性門檻（2026-12-26 站主批准）：每區最低則數，低於此不出刊、不拿舊稿湊數
TAIWAN_SOURCE_IDS = {"tw_ey","moea","nstc","moa","mol","mohw","moe","motc","moi","fsc","cbc","cdc","mof","cwa","boca"}
CATEGORY_KEYWORDS = {
 "安全與外交": r"外交|國防|軍事|戰|安全|聯合國|使館|台海|飛彈|演習|緝毒|毒品|summit|diplomat|military|security|war|drug|narcotic",
 "能源與物價": r"油價|電價|能源|物價|通膨|汽油|天然氣|oil|energy|price|inflation|gas",
 "金融與貿易": r"股|匯率|關稅|貿易|金融|銀行|貸款|出口|進口|tariff|trade|bank|stock|market",
 "科技與供應鏈": r"晶片|半導體|科技|人工智慧|供應鏈|台積電|chip|semiconductor|technology|supply",
 "氣候與災害": r"颱風|地震|洪水|氣候|災害|豪雨|寒流|storm|flood|climate|earthquake|weather",
 "健康與社會": r"健康|醫療|疾病|疫情|社會|教育|勞工|防疫|廚餘|養豬|糧食|農業|缺工|求職|health|disease|hospital|social|fao|food|agricultur",
 "文化與生活": r"文化|影展|生活|旅遊|節慶|運動|culture|film|travel|festival|sport",
}
_ZH_DIGITS={"零":"0","○":"0","〇":"0","一":"1","二":"2","三":"3","四":"4","五":"5","六":"6","七":"7","八":"8","九":"9"}
_ZH_DIGIT_CLASS="零○〇一二三四五六七八九"
def _zh_digit_seq(seq):
    return "".join(_ZH_DIGITS.get(ch,ch) for ch in seq)
def _cn_small_number(text):
    if "點" in text:
        whole,frac=text.split("點",1)
        w=_cn_small_number(whole)
        if w is None or not frac or any(ch not in _ZH_DIGITS for ch in frac): return None
        return f"{w}.{_zh_digit_seq(frac)}"
    total=0; current=0; seen=False
    for ch in text:
        if ch in _ZH_DIGITS and ch not in "零○〇":
            current=int(_ZH_DIGITS[ch]); seen=True
        elif ch in "零○〇":
            current=0; seen=True
        elif ch=="十":
            total+=(current or 1)*10; current=0; seen=True
        elif ch=="百":
            total+=(current or 1)*100; current=0; seen=True
        else:
            return None
    return str(total+current) if seen else None
def normalize_zh_numbers(text):
    """年份/版本/小數/百分比保留阿拉伯數字：二○二七年->2027年、一一六年->116年、
    一。零版/一點零版/1。0版->1.0版、百分之四十七->47%。一萬元等自然中文不動。"""
    text=str(text or "")
    text=text.translate(str.maketrans("０１２３４５６７８９","0123456789"))
    text=re.sub(rf"([0-9{_ZH_DIGIT_CLASS}])\s*(?:點|。|．|\.)\s*([0-9{_ZH_DIGIT_CLASS}]{{1,3}})(?=\s*(?:版|倍|％|%))",
                lambda m:f"{_zh_digit_seq(m.group(1))}.{_zh_digit_seq(m.group(2))}",text)
    def _pct(m):
        val=_cn_small_number(m.group(1))
        return f"{val}%" if val is not None else m.group(0)
    text=re.sub(rf"百分之([{_ZH_DIGIT_CLASS}十百點]+)",_pct,text)
    text=re.sub(rf"([{_ZH_DIGIT_CLASS}])(?=個百分點)",lambda m:_zh_digit_seq(m.group(1)),text)
    text=re.sub(r"([一二三四五六七八九])0(?=[週周年歲])",lambda m:f"{_ZH_DIGITS[m.group(1)]}0",text)
    text=re.sub(rf"([{_ZH_DIGIT_CLASS}]{{3,4}})(?=年)",lambda m:_zh_digit_seq(m.group(1)),text)
    text=re.sub(rf"[{_ZH_DIGIT_CLASS}]{{3,}}",lambda m:_zh_digit_seq(m.group(0)) if any(c in m.group(0) for c in "零○〇") else m.group(0),text)
    return text
def zone_of(story):
    """Derive zone from source provenance before trusting stored zone."""
    source_id=str(story.get("sourceId") or (story.get("source") or {}).get("id") or "").strip()
    region=str(story.get("region") or "").strip().upper()
    if source_id in TAIWAN_SOURCE_IDS or region=="TW": return "taiwan"
    if region: return "international"
    if story.get("zone") in ("taiwan","international"): return story["zone"]
    return "international"
def impact_is_valid(story):
    zone=zone_of(story)
    imp=story.get("impact") or {}
    if not isinstance(imp,dict): return False
    kind=str(imp.get("kind") or "").strip()
    relevant=imp.get("relevant")
    # 降級版 impact 依設計空白隱藏（update_news.template_story_item 明文
    # 覆寫為 kind=none＋relevant=False＋zh/en 全空，update_news 的
    # _impact_is_valid 同步放行）；此豁免只限帶 degraded 標記的故事，
    # AI 稿的空白/缺失 impact 仍照下方規則擋下。
    if story.get("degraded") and kind=="none" and relevant is False and not str(imp.get("zh") or "").strip() and not str(imp.get("en") or "").strip(): return True
    if not str(imp.get("zh") or "").strip() or not str(imp.get("en") or "").strip(): return False
    if not isinstance(relevant,bool): return False
    if zone=="taiwan": return kind=="local" and relevant is True
    if kind in ("direct","indirect"): return relevant is True
    if kind=="none":
        # Explicitly hidden is allowed only with a stated no-path reason.
        return relevant is False and bool(re.search(r"無|沒有|不涉及|no direct|no .*path|not affect", f"{imp.get('zh','')} {imp.get('en','')}", re.I))
    return False
def importance(story):
    try: return max(1,min(5,int(story.get("importance") or 3)))
    except Exception: return 3
def taiwan_relation_score(story):
    """與台灣關係分數（0–3）：與 update_news.taiwan_relation_score
    同一套定義的鏡像實作（本模組不 import update_news 以免循環，
    改定義時兩邊要一起改）。taiwanScore 欄位優先；無欄位時由
    impact.kind 推導 none→0、indirect→1、direct→2；欄位不合法
    （非 int 或超出 0–3）回 -1；台灣區（local）回 None。"""
    if story.get("taiwanScore") is not None:
        v=story.get("taiwanScore")
        return v if (isinstance(v,int) and not isinstance(v,bool) and 0<=v<=3) else -1
    kind=str((story.get("impact") or {}).get("kind") or "").strip()
    return {"none":0,"indirect":1,"direct":2}.get(kind)
def impact_score(story):
    imp=story.get("impact") or {}
    kind=str(imp.get("kind") or "")
    base={"direct":3,"indirect":2,"local":3,"none":0}.get(kind,1)
    return base*10+importance(story)
def category_fit(story):
    cat=str((story.get("category") or {}).get("zh") or "")
    title=str((story.get("title") or {}).get("zh") or "")+" "+str((story.get("title") or {}).get("en") or "")
    pat=CATEGORY_KEYWORDS.get(cat)
    return bool(pat and re.search(pat,title,re.I))
def sort_zone(stories, zone):
    items=[s for s in stories if zone_of(s)==zone]
    if zone=="taiwan":
        return sorted(items,key=lambda s:(-importance(s),-int(category_fit(s))))
    return sorted(items,key=lambda s:(-impact_score(s),-int(category_fit(s)),-importance(s)))
def split_zones(stories):
    return sort_zone(stories,"taiwan"), sort_zone(stories,"international")
def pick_hook(stories):
    tw,intl=split_zones(stories)
    lead=(tw or intl or [None])[0]
    if not lead: return "",""
    zh=str(lead["title"]["zh"]).rstrip("。")
    en=str(lead["title"]["en"]).rstrip(".")
    return f"{zh}，「這對台灣有什麼影響？」", f"{en}, \u201cWhat does it mean for Taiwan?\u201d"
def pick_home_big(stories):
    """台灣2+國際1；第二則台灣重要度<3 改台灣1+國際2。"""
    tw,intl=split_zones(stories)
    if len(tw)>=2 and importance(tw[1])>=3:
        return tw[:2]+intl[:1]
    return tw[:1]+intl[:2]
_VAGUE_IMPACT=re.compile(r"將影響全球|可能影響全球|影響全球.{0,6}政策|參與空間|可作為.{0,8}參考|值得.{0,4}關注|有助於提升|may affect global",re.I)
_IMPACT_MECHANISM=re.compile(r"透過|經由|傳導|供應鏈|進口|出口|訂單|價格|油價|電價|匯率|市場|航線|航班|旅客|防疫|疫苗|糧食|飼料|晶片|半導體|能源|關稅|貿易|投資|through|via|supply chain|import|export|price|market|trade|tariff|energy|flight|touris|food|feed|chip|semiconductor",re.I)
def impact_has_concrete_path(story):
    """Direct/indirect impact needs Taiwan + a named transmission channel;
    template inference is hidden instead of displayed.

    這是「影響路徑具體性」的單一共用實作：publish_gate（終驗）與
    update_news 的寫稿後早驗（early_composition_check）共用同一份
    判斷與同一組門檻，早驗不得嚴於終驗。本模組不 import
    update_news 以免循環，故共用函式放這裡；update_news 另有一支
    同名但吃 (zh, en) 字串的 impact_has_concrete_path，屬於
    _impact_is_valid 的結構驗證鏈，簽名與用途不同，不要混用。"""
    imp=story.get("impact") or {}
    if str(imp.get("kind") or "") not in ("direct","indirect"): return True
    text=f"{imp.get('zh') or ''} {imp.get('en') or ''}"
    if _VAGUE_IMPACT.search(text) and not (re.search(r"\d",text) and _IMPACT_MECHANISM.search(text)):
        return False
    return bool(re.search(r"台灣|taiwan",text,re.I) and _IMPACT_MECHANISM.search(text))
def impact_visible(story):
    imp=story.get("impact") or {}
    if imp.get("relevant") is False: return False
    if str(imp.get("kind") or "")=="none": return False
    zh=str(imp.get("zh") or "").strip()
    if not zh or zh.startswith("【無直接關聯】"): return False
    return impact_has_concrete_path(story)
def is_fresh(published_iso, now=None, hours=48):
    try:
        p=datetime.fromisoformat(str(published_iso).replace("Z","+00:00"))
        if p.tzinfo is None: p=p.replace(tzinfo=timezone(timedelta(hours=8)))
    except Exception: return False
    now=now or datetime.now(timezone(timedelta(hours=8)))
    return timedelta(0) <= (now-p) <= timedelta(hours=hours) or (now-p) < timedelta(0)
def dedupe(candidates, previous_urls=()):
    seen={str(u).strip().lower() for u in previous_urls}
    out=[]
    for c in candidates:
        url=str(c.get("url") or (c.get("source") or {}).get("url") or "").strip().lower()
        title=str(c.get("title") if isinstance(c.get("title"),str) else (c.get("title") or {}).get("zh") or "").strip().lower()
        if not url or url in seen or (title and title in seen): continue
        seen.add(url); 
        if title: seen.add(title)
        out.append(c)
    return out
MAX_PER_ZONE_SOURCE = 2    # 每區單一來源上限（2026-12-26 站主規則）
MAX_PER_ZONE_CATEGORY = 2  # 每區單一分類上限（2026-12-26 站主規則）
def _story_source_id(story):
    source = story.get("source")
    return str(story.get("sourceId") or (source.get("id") if isinstance(source, dict) else "") or "").strip()
def _story_category_zh(story):
    cat = story.get("category")
    if isinstance(cat, dict): return str(cat.get("zh") or "").strip()
    return str(cat or "").strip()
def zone_concentration_errors(stories):
    """單一來源／單一分類不得占滿一區（2026-12-26 站主規則）：同一區內
    同一來源最多 2 則、同一分類最多 2 則，每區分別計算。publish_gate、
    validate_editorial_set、check_build 共用這一套邏輯，結果一致。"""
    errors=[]
    grouped={"taiwan":[],"international":[]}
    for s in stories: grouped[zone_of(s)].append(s)
    for zone, label in (("taiwan","台灣區"),("international","國際區")):
        source_counts={}; category_counts={}
        for s in grouped[zone]:
            sid=_story_source_id(s)
            if sid: source_counts[sid]=source_counts.get(sid,0)+1
            cat=_story_category_zh(s)
            if cat: category_counts[cat]=category_counts.get(cat,0)+1
        for sid,count in source_counts.items():
            if count>MAX_PER_ZONE_SOURCE:
                errors.append(f"{label}來源集中度過高：{sid} 共 {count} 則，每區單一來源最多 {MAX_PER_ZONE_SOURCE} 則")
        for cat,count in category_counts.items():
            if count>MAX_PER_ZONE_CATEGORY:
                errors.append(f"{label}分類集中度過高：{cat} 共 {count} 則，每區單一分類最多 {MAX_PER_ZONE_CATEGORY} 則")
    return errors
def zh_title_latin_run(text):
    """中文標題裡第一段 ≥2 字母的拉丁字串（無則回傳 None）。

    publish_gate「中文標題混英文未翻譯/縮寫未展開」的唯一判定出處。
    寫稿層攔截（update_news._normalized_model_story）共用本函式，
    兩邊不得各自複製 regex：2026-12-30 第 3 項疑點定版——過去修補
    模組借用同一門檻卻方向相反、且從不檢查中文標題，單則標題缺陷
    因此無任何修補出口、拖垮整版（run #9）。判定收斂到這裡。
    """
    m=re.search(r"[A-Za-z]{2,}", str(text or ""))
    return m.group(0) if m else None
def publish_gate(stories, strict_impact_path=True):
    errors=[]
    tw,intl=split_zones(stories)
    if not (ZONE_STORY_MIN <= len(tw) <= ZONE_STORY_TARGET): errors.append(f"台灣區必須7則（完整版）或重點版{ZONE_STORY_MIN}–{ZONE_STORY_TARGET}則，目前{len(tw)}")
    if not (ZONE_STORY_MIN <= len(intl) <= ZONE_STORY_TARGET): errors.append(f"國際區必須7則（完整版）或重點版{ZONE_STORY_MIN}–{ZONE_STORY_TARGET}則，目前{len(intl)}")
    urls=[str(s.get("url") or (s.get("source") or {}).get("url") or "") for s in stories]
    if len(set(urls))!=len(urls): errors.append("原文網址重複")
    _red_ids={"bbc_china","bbc_europe","bbc_africa","rnz_oceania","abc_oceania","au_health_oceania","br_planalto","br_mdic","un_news","un_europe","un_africa","voa"}
    _red_hosts=("bbc.com","bbc.co.uk","bbci.co.uk","rnz.co.nz","abc.net.au","health.gov.au","gov.br","news.un.org","un.org","voanews.com")
    for i,s in enumerate(stories,1):
        _zone=zone_of(s)
        if s.get("zone") in ("taiwan","international") and s["zone"]!=_zone:
            errors.append(f"第{i}則 zone 與來源推導不一致：{s['zone']} != {_zone}")
        if not impact_is_valid(s):
            errors.append(f"第{i}則 impact 缺失或與{_zone}區不一致")
        elif strict_impact_path and not impact_has_concrete_path(s):
            errors.append(f"第{i}則台灣影響無具體傳導路徑（模板推論），應改 kind=none 隱藏")
        _sid=str(s.get("sourceId") or (s.get("source") or {}).get("id") or "")
        _host=re.sub(r"^https?://","",urls[i-1]).split("/")[0].lower()
        if _sid in _red_ids or any(_host==h or _host.endswith("."+h) for h in _red_hosts):
            errors.append(f"第{i}則為紅燈授權來源，不得發布：{_sid or _host}")
        cat=str((s.get("category") or {}).get("zh") or "")
        if cat not in CATEGORIES: errors.append(f"第{i}則分類不在七類：{cat}")
        if strict_impact_path and zh_title_latin_run((s.get("title") or {}).get("zh")):
            errors.append(f"第{i}則中文標題混英文未翻譯/縮寫未展開")
        en=str((s.get("content") or {}).get("en") or "")
        if re.search(r"[\u4e00-\u9fff]",en): errors.append(f"第{i}則英文混中文")
        if "\ufffd" in str(s): errors.append(f"第{i}則亂碼")
        if not urls[i-1].startswith("https://"): errors.append(f"第{i}則原文網址無效")
    if strict_impact_path:
        # 「無台灣影響則數」以與台灣關係分數計算（2026-12-28 定案，
        # 與 update_news 的換選修法共用定義）：分數 0 才算無關係；
        # 無分數欄位的舊稿／模板稿由 taiwan_relation_score 以
        # impact.kind 推導。降級稿不計（同舊規則）。
        none_count=sum(1 for s in intl if taiwan_relation_score(s)==0 and not s.get("degraded"))
        if none_count>2:
            errors.append(f"國際區無台灣影響 {none_count} 則超過上限2則，應改選與台灣有關新聞")
    errors.extend(zone_concentration_errors(stories))
    return errors
