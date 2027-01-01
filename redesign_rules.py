#!/usr/bin/env python3
"""redesign-v2 純邏輯：分區、排序、鉤子、2+1、影響隱藏、發布門檻。"""
from __future__ import annotations
import hashlib
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from types import MappingProxyType
from urllib.parse import urlsplit, urlunsplit

CATEGORIES = ["安全與外交","能源與物價","金融與貿易","科技與供應鏈","氣候與災害","健康與社會","文化與生活"]

# ── 出刊硬限制・單一設定來源（2027-01-01 定案版第 1 步・地基）──
# 所有硬限制只留這一份：選稿、組版、發布驗證共讀同一份設定、同一個
# 計數函式，任何模組不得自寫第二套數值或計數。歷史教訓：無影響上限
# 曾經 validate 用 3、publish_gate 用 2 雙制並存（2027-01-01 早版
# 因此整版被殺），定案統一為 2，並把數值收進這裡單一出處。
PUBLICATION_RULES = MappingProxyType({
    "zone_story_target": 7,      # 每區目標則數（完整版）
    "zone_story_min": 4,         # 彈性門檻（2026-12-26 站主批准）：每區最低則數，低於此不出刊、不拿舊稿湊數
    "max_no_relation": 2,        # 國際區「未證明與台灣有關」上限：無明確影響＋證據不足兩態都計入（計數走 count_unproven_international）
    "max_per_zone_source": 2,    # 每區單一來源上限（2026-12-26 站主規則）
    "max_per_zone_category": 2,  # 每區單一分類上限（2026-12-26 站主規則）
    "min_categories": 5,         # 整版至少涵蓋的分類數
    "min_continents": 3,         # 整版至少來自的洲數
    "max_nasa_per_edition": 1,   # NASA 每版最多一則（站主規則；原散在 update_news 組版／最終檢查多處寫死 >1，三方審查後收斂至此，update_news 以 MAX_NASA_PER_EDITION 讀取）
})
# MappingProxyType 防誤改（2027-01-01 三方審查修正 A5）：執行期任何
# 對 PUBLICATION_RULES 的賦值都會 TypeError；要改數值只能改這裡的
# 定義（＝改版需經審查），不得在其他模組 monkeypatch。
ZONE_STORY_TARGET = PUBLICATION_RULES["zone_story_target"]
ZONE_STORY_MIN = PUBLICATION_RULES["zone_story_min"]

# ── 隔離稽核區・存放位置定案（2027-01-01 定案版設計三・7）──
# 捏造／事實錯誤被擋的稿只進這裡：repo 是公開的，任何進 git 的位置
# 都等於公開，所以稽核區必須在 repo 外。
# ⚠️ 未決項（2027-01-01 三方審查修正 A4）：原註解稱 GitHub Actions
# artifact「私有、只有協作者可下載」是錯誤前提——公開 repo 的
# artifact 並非私有儲存（任何能看到該 run 的人皆可下載）。因此在
# 第 5 步實際寫入之前，必須先定案加密或私有儲存方案（例如加密後
# 上傳、或改用私有儲存），此點留待第 5 步＋站主最終核准時裁決；
# 在定案前不得把 artifact 當私有儲存直接寫入敏感草稿內容。
# 本機／自架 runner 用環境變數 TRANSBRIEF_AUDIT_DIR 指到 repo 外
# 的目錄。本步只記錄位置候選與未決項，實際寫入在第 5 步施工。
AUDIT_QUARANTINE = {
    "kind": "github_actions_artifact",
    "artifact_name": "edition-audit-quarantine",
    "retention_days": 90,
    "local_dir_env": "TRANSBRIEF_AUDIT_DIR",
}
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
    """與台灣關係分數（0–3）——全系統唯一出處（2027-01-01 地基步收斂：
    原與 update_news 各有一份鏡像實作，現以本函式為準，update_news
    改為委託呼叫，禁止再複製第二份）。taiwanScore 欄位優先；無欄位
    時由 impact.kind 推導 none→0、indirect→1、direct→2；欄位不合法
    （非 int 或超出 0–3）回 -1；台灣區（local）回 None。"""
    if isinstance(story, dict) and story.get("taiwanScore") is not None:
        v=story.get("taiwanScore")
        return v if (isinstance(v,int) and not isinstance(v,bool) and 0<=v<=3) else -1
    impact = story.get("impact") if isinstance(story, dict) else None
    kind = str((impact or {}).get("kind") or "").strip() if isinstance(impact, dict) else ""
    return {"none":0,"indirect":1,"direct":2}.get(kind)
def impact_state(story):
    """影響三態（2027-01-01 定案版・資料模型）：回傳
    "proven"（有影響證據）／"none"（無明確影響）／"insufficient"
    （證據不足）／None（台灣區不適用）。三態分開存、不共用布林值。

    判定：與台灣關係分數 ≥1（有 impact 主張且分數成立）→ proven；
    分數 0 且非降級稿（模型已評估、明確無影響）→ none；降級模板稿
    （未經模型評估，impact 是誠實空白）、分數欄位不合法、或無從
    判定 → insufficient。上限計數口徑（定案）：none 與 insufficient
    都算「未證明與台灣有關」，只有 proven 不計入。"""
    if not isinstance(story, dict): return "insufficient"
    if zone_of(story)=="taiwan": return None
    if story.get("_degraded") or story.get("degraded"): return "insufficient"
    score=taiwan_relation_score(story)
    if score is not None and score>=1: return "proven"
    if score==0: return "none"
    return "insufficient"
def _known_zone(story):
    """分區判定（計數專用嚴格版）：有明確出處證據才下判定，無證據
    回 None（未知），不像 zone_of 那樣預設國際區。判定順序與
    zone_of 一致：台灣來源／region=TW → taiwan；region 非空 →
    international；zone 欄位合法值 → 該值；其餘 → None。"""
    if not isinstance(story, dict): return None
    _src=story.get("source")
    source_id=str(story.get("sourceId") or (_src.get("id") if isinstance(_src, dict) else "") or "").strip()
    region=str(story.get("region") or "").strip().upper()
    if source_id in TAIWAN_SOURCE_IDS or region=="TW": return "taiwan"
    if region: return "international"
    if story.get("zone") in ("taiwan","international"): return story["zone"]
    return None
def is_unproven_international(story):
    """單稿「國際區未證明與台灣有關」判定——全系統唯一出處
    （2027-01-01 第 3 步三方審查修正 S6）：能嚴格判定為國際區
    （_known_zone）且 impact_state 屬 none／insufficient 兩態。
    count_unproven_international 與 update_news 的受約束重新選稿
    （嫌疑稿／無解原因分析）共用本函式，禁止再自寫
    「zone==international and impact_state in (...)」的第二套判定。
    分區無證據（未知）的稿回 False——與計數函式 A1 口徑一致，
    不默默當國際區未證明稿處理。"""
    return (_known_zone(story)=="international"
            and impact_state(story) in ("none","insufficient"))
def count_unproven_international(stories):
    """國際區「未證明與台灣有關」則數——全系統唯一計數函式
    （2027-01-01 地基步）：validate_editorial_set 與 publish_gate
    共用本函式與 PUBLICATION_RULES["max_no_relation"]，禁止任何
    模組自寫第二套計數。計入 impact_state 的 none＋insufficient
    兩態（降級模板稿計入——模板稿一律未證明，補再多也突破不了
    上限，見定案版設計一・2 可行性公式）。

    輸入契約（2027-01-01 三方審查修正 A1）：呼叫端傳入的集合不一
    （validate 傳全集、publish_gate 傳國際區子集），本函式自己
    以 _known_zone 明確過濾——只有能判定為國際區的稿才計；台灣區
    稿不計；分區無證據（未知）的稿不默默計入。單稿判定走
    is_unproven_international（S6 共用化，行為不變）。"""
    return sum(1 for s in stories if is_unproven_international(s))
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
MAX_PER_ZONE_SOURCE = PUBLICATION_RULES["max_per_zone_source"]
MAX_PER_ZONE_CATEGORY = PUBLICATION_RULES["max_per_zone_category"]
def story_key(story):
    """故事鍵 (sourceId, url)——全系統唯一出處（2027-01-01 地基步
    收斂：原 update_news._story_key 與 save_records.story_key 各有
    一份鏡像，現以本函式為準，兩邊改為委託呼叫）。"""
    if not isinstance(story, dict): return ("","")
    return (
        str(story.get("sourceId") or "").strip(),
        str(story.get("url") or "").strip(),
    )
def _normalize_story_url(raw_url):
    """story_id 用的 URL 正規化（2027-01-01 三方審查修正 A2）：
    只把 scheme 與 host 轉小寫（這兩段本來就不分大小寫）；path 與
    query 保留原大小寫（伺服器可能分大小寫，整串 lower 會讓不同
    文章撞成同一 ID）；移除 fragment（#… 是同頁錨點、不是另一篇）；
    path 尾斜線去除（/a/ 與 /a 視為同一篇，沿用舊行為）。"""
    url=str(raw_url or "").strip()
    if not url: return ""
    try:
        parts=urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme and not parts.netloc:
        return url.rstrip("/")
    path=parts.path
    if len(path)>1: path=path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(),
                       path, parts.query, ""))
def story_id(story):
    """故事的穩定字串身分（2027-01-01 定案版・story_id 識別）：
    有原文網址 → 以正規化網址（見 _normalize_story_url：只正規化
    scheme／host、保留 path／query 大小寫、去 fragment）算 sha1
    短碼，前綴 u:；無網址才退回標題（中→英→來源標題；strip＋
    Unicode NFC 正規化），前綴 t:；兩者皆無回傳空字串。同一來源
    稿件跨版、跨草稿重寫都得到同一 ID，供出刊紀錄與第 5 步的
    重寫計次當鍵。

    界線講明：跨來源的「同一事件」合併是相似度判定（走
    edition_ops.duplicate_verdict 的成對比對），不是任何 ID 能
    單獨斷定的——本函式只定「實例身分」，事件層合併在第 5 步
    以本 ID 為基礎疊加判定，不在本步假裝已解決。"""
    if not isinstance(story, dict): return ""
    _src=story.get("source")
    url=_normalize_story_url(
        story.get("url") or (_src.get("url") if isinstance(_src, dict) else "") or "")
    if url:
        return "u:"+hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    title_obj=story.get("title")
    if isinstance(title_obj, dict):
        title=str(title_obj.get("zh") or title_obj.get("en") or "")
    else:
        title=str(title_obj or "")
    title=unicodedata.normalize("NFC", title).strip()
    if title:
        return "t:"+hashlib.sha1(title.encode("utf-8")).hexdigest()[:16]
    return ""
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
        # 「未證明與台灣有關」則數走單一計數函式（2027-01-01 地基
        # 步收斂，定案版設計一・4）：count_unproven_international
        # 計 impact_state 的 none＋insufficient 兩態（含降級模板
        # 稿——舊寫法另排 degraded 且與 validate 口徑不一致，是
        # 2027-01-01 早版計數對不上的原因之一），上限讀
        # PUBLICATION_RULES["max_no_relation"]，與 validate 共用。
        none_count=count_unproven_international(intl)
        if none_count>PUBLICATION_RULES["max_no_relation"]:
            errors.append(f"國際區未證明與台灣有關 {none_count} 則超過上限{PUBLICATION_RULES['max_no_relation']}則，應改選與台灣有關新聞")
    errors.extend(zone_concentration_errors(stories))
    return errors
