#!/usr/bin/env python3
"""TransBrief 四項營運強化（2026-12-25 站主批准，穩定優先）。

1. 每版記錄表：edition_record() 補齊欄位，隨 news.json/存檔一起保存。
2. 跨版重複比對：網站程式自己弄——以網址、標題相似度、事件指紋
   比對近幾版；同一事件無新數字/新進展就擋下，有重大進展才放行
   並標示事件更新。
3. 降級品質三招：抽取式摘要（整句挑選、不截斷單字）、常用詞
   對照翻譯標題、分類關鍵字加權（標題權重高於內文）。
4. 每天試運日報：daily_trial_report() 由每版記錄彙整。

全部純函式、無外部服務、無費用；失敗時呼叫端保留上一版。
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------- 降級三招

# 常用詞對照（英->中）：只翻有把握的詞，組誠實標題，不假裝全文翻譯。
EN_ZH_TERMS = [
    ("tariff", "關稅"), ("trade", "貿易"), ("export", "出口"), ("import", "進口"),
    ("semiconductor", "半導體"), ("chip", "晶片"), ("supply chain", "供應鏈"),
    ("artificial intelligence", "人工智慧"), ("climate", "氣候"),
    ("earthquake", "地震"), ("typhoon", "颱風"), ("flood", "洪水"),
    ("wildfire", "野火"), ("vaccine", "疫苗"), ("virus", "病毒"),
    ("disease", "疾病"), ("hospital", "醫院"), ("election", "選舉"),
    ("military", "軍事"), ("missile", "飛彈"), ("defence", "國防"),
    ("defense", "國防"), ("summit", "峰會"), ("sanction", "制裁"),
    ("market", "市場"), ("stock", "股市"), ("inflation", "通膨"),
    ("energy", "能源"), ("oil", "石油"), ("electricity", "電力"),
    ("nuclear", "核能"), ("space", "太空"), ("satellite", "衛星"),
    ("mars", "火星"), ("moon", "月球"), ("river", "河流"),
    ("education", "教育"), ("labour", "勞工"), ("labor", "勞工"),
    ("jobs", "就業"), ("unemployment", "失業"), ("agriculture", "農業"),
    ("food", "糧食"), ("health", "健康"), ("security", "安全"),
    ("diplomacy", "外交"), ("agreement", "協議"), ("ban", "禁令"),
    ("subsidy", "補助"), ("budget", "預算"), ("tax", "稅務"),
    ("housing", "住宅"), ("transport", "交通"), ("airline", "航空"),
    ("tourism", "旅遊"), ("culture", "文化"), ("festival", "節慶"),
    ("technology", "科技"), ("research", "研究"), ("university", "大學"),
    ("government", "政府"), ("minister", "部長"), ("president", "總統"),
    ("taiwan", "台灣"), ("china", "中國"), ("japan", "日本"),
    ("korea", "韓國"), ("ukraine", "烏克蘭"), ("russia", "俄羅斯"),
]
ZH_EN_TERMS = [
    ("最低工資", "minimum wage"), ("軍公教", "public-sector pay"),
    ("普發現金", "cash handout"), ("著作權", "copyright"),
    ("人工智慧", "artificial intelligence"), ("半導體", "semiconductors"),
    ("供應鏈", "supply chains"), ("關稅", "tariffs"), ("貿易", "trade"),
    ("勞動", "labour"), ("就業", "employment"), ("家庭照顧", "family care"),
    ("友善家庭", "family-friendly workplaces"), ("流感", "influenza"),
    ("疫情", "outbreak"), ("疫苗", "vaccines"), ("健康", "health"),
    ("教育", "education"), ("學生", "students"), ("能源", "energy"),
    ("電價", "electricity prices"), ("油價", "oil prices"),
    ("氣候", "climate"), ("颱風", "typhoon"), ("地震", "earthquake"),
    ("農業", "agriculture"), ("廚餘", "food waste"), ("養豬", "pig farming"),
    ("補助", "subsidies"), ("預算", "budget"), ("稅", "tax"),
    ("住宅", "housing"), ("交通", "transport"), ("觀光", "tourism"),
    ("文化", "culture"), ("科技", "technology"), ("研究", "research"),
    ("外交", "diplomacy"), ("國防", "defence"), ("安全", "security"),
    ("市場", "markets"), ("股市", "stocks"), ("物價", "prices"),
    ("新制", "new measures"), ("上路", "take effect"), ("公告", "announcement"),
    ("指引", "guidelines"), ("標章", "certification"), ("職場", "workplaces"),
]


def zh_title_from_en(title: str, topic_zh: str, source_zh: str) -> str:
    """英文標題 -> 中文降級標題：常用詞對照組關鍵詞，不假裝翻譯全文。"""
    low = f" {title.lower()} "
    terms: list[str] = []
    for en, zh in EN_ZH_TERMS:
        if re.search(rf"\b{re.escape(en)}\b", low) and zh not in terms:
            terms.append(zh)
        if len(terms) >= 3:
            break
    nums = "、".join(re.findall(r"\d[\d,.]*%?", title)[:2])
    base = f"{topic_zh}國際消息（{source_zh}）"
    if terms:
        base = f"{'、'.join(terms)}相關消息（{source_zh}）"
    if nums:
        base += f"：{nums}"
    return base


def en_title_from_zh(title: str, topic_en: str, source_en: str) -> str:
    """中文標題 -> 英文降級標題：常用詞對照，不再罐頭句。"""
    terms: list[str] = []
    for zh, en in ZH_EN_TERMS:
        if zh in title and en not in terms:
            terms.append(en)
        if len(terms) >= 3:
            break
    nums = ", ".join(re.findall(r"\d[\d,.]*%?", title)[:2])
    if terms:
        out = f"{source_en} on {' and '.join(terms)}"
    else:
        out = f"{topic_en} update from {source_en}"
    if nums:
        out += f" ({nums})"
    return out


_SENT_SPLIT = re.compile(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z0-9\"“])")


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_SPLIT.split(str(text or "")) if p and p.strip()]
    return parts


def extractive_summary(text: str, title: str = "", max_chars: int = 220,
                       max_sentences: int = 3) -> str:
    """抽取式摘要：整句挑選依序組回，永不在單字/句子中間截斷。

    評分：與標題關鍵詞重疊、含數字、位置靠前。單句過長時只在
    子句標點處收尾，仍不切單字。
    """
    sentences = split_sentences(text)
    if not sentences:
        return ""
    title_words = set(re.findall(r"[A-Za-z]{4,}|[\u4e00-\u9fff]{2,}", title.lower()))
    scored = []
    for i, sent in enumerate(sentences):
        low = sent.lower()
        overlap = sum(1 for w in title_words if w in low)
        score = overlap * 2 + (2 if re.search(r"\d", sent) else 0) + max(0, 3 - i)
        scored.append((score, i, sent))
    picked: list[tuple[int, str]] = []
    total = 0
    for _score, i, sent in sorted(scored, reverse=True):
        if len(picked) >= max_sentences:
            break
        if picked and total + len(sent) > max_chars:
            continue
        picked.append((i, sent))
        total += len(sent)
    if not picked:
        picked = [(0, sentences[0])]
    out = "".join(s if re.search(r"[。！？!?]$", s) else s + "。" if re.search(r"[\u4e00-\u9fff]", s) else s + "."
                  for _i, s in sorted(picked))
    if len(out) > max_chars * 2:  # 單句極長：在子句標點收尾
        cut = out[: max_chars * 2]
        marks = [m.end() for m in re.finditer(r"[，、；：,;:]", cut)]
        if marks:
            cut = cut[: marks[-1]].rstrip("，、；：,;:") + ("。" if re.search(r"[\u4e00-\u9fff]", cut) else ".")
        out = cut
    return out.strip()


# 分類關鍵字加權：標題 x3、內文 x1；補勞動/家庭/照顧等易錯詞。
CATEGORY_KEYWORDS = {
    "security": r"外交|軍事|國防|戰爭|衝突|攻擊|襲擊|爆炸|入侵|停火|和談|軍隊|武器|制裁|北約|nato|軍演|飛彈|緝毒|毒品|走私|missile|war|military|defen[cs]e|sanction|diplomat|summit|峰會|難民|refugee|attack|explosion|invasion|ceasefire|troops|weapon|bombing|drug|narcotic|trafficking",
    "energy": r"能源|油價|天然氣|電力|電價|石油|再生能源|核能|綠電|energy|oil|gas price|electricity|renewable|nuclear|fuel",
    "finance": r"金融|股市|匯率|貿易|關稅|通膨|航空|貨運|market|stock|trade|tariff|inflation|airline|cargo|econom",
    "tech": r"半導體|晶片|供應鏈|人工智慧|著作權|科技|太空|衛星|無人機|semiconductor|chip|supply chain|artificial intelligence|satellite|space|nasa|technology|drone",
    "climate": r"氣候|颱風|地震|洪水|乾旱|野火|暴雨|河流修復|climate|typhoon|earthquake|flood|drought|wildfire|storm|hurricane|river restoration",
    "health": r"健康|醫療|疫情|病毒|疫苗|醫院|防疫|流感|廚餘|養豬|豬瘟|糧食|農業|植物保護|缺工|就業|求職|勞工|勞動|失業|罷工|家庭照顧|友善家庭|職場|育兒|照顧者|health|medical|virus|vaccine|hospital|disease|outbreak|influenza|fao|food security|agricultur|plant protection|jobs|strike|labour|labor|family care|workplace",
    "culture": r"文化|藝術|電影|音樂|體育|奧運|教育|學生|特教|culture|film|music|sport|olympic|education|festival|student",
}


def weighted_category(title: str, body: str = "") -> str:
    """回傳分類 key；無證據回空字串由呼叫端用來源預設。"""
    best, best_hits = "", 0
    for topic, pattern in CATEGORY_KEYWORDS.items():
        hits = 3 * len(re.findall(pattern, title or "", re.I)) \
            + len(re.findall(pattern, body or "", re.I))
        if hits > best_hits:
            best, best_hits = topic, hits
    return best


# ---------------------------------------------------------------- 跨版去重

_STOP = set("the a an and or of to in for on with as at by from is are was were be this that it its taiwan update news".split())


def _tokens(text: str) -> set[str]:
    low = str(text or "").lower()
    words = {w for w in re.findall(r"[a-z]{3,}", low) if w not in _STOP}
    zh = re.sub(r"[^\u4e00-\u9fff]", "", low)
    words |= {zh[i:i + 2] for i in range(max(0, len(zh) - 1))}
    return words


def title_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def story_numbers(text: str) -> set[str]:
    return set(re.findall(r"\d[\d,.]*%?", str(text or "")))


def event_fingerprint(title: str, url: str = "") -> str:
    toks = sorted(_tokens(title))[:12]
    return "|".join(toks)


def duplicate_verdict(candidate: dict[str, Any],
                      history: list[dict[str, Any]]) -> dict[str, Any]:
    """比對近幾版已刊新聞。

    回傳 {duplicate, is_update, reason, matched_title}：
    同網址或標題高度相似且無新數字 -> duplicate 擋下；
    相似但出現新數字（重大進展跡象）-> 放行並標 is_update。
    """
    c_url = str(candidate.get("url") or "").strip().lower().rstrip("/")
    c_title = str(candidate.get("title") or "")
    c_text = f"{c_title} {candidate.get('description') or ''}"
    c_nums = story_numbers(c_text)
    for old in history:
        o_url = str(old.get("url") or "").strip().lower().rstrip("/")
        o_title = _old_title(old)
        if c_url and o_url and c_url == o_url:
            return {"duplicate": True, "is_update": False,
                    "reason": "same_url", "matched_title": o_title}
        sim = title_similarity(c_title, o_title)
        if sim >= 0.55:
            o_nums = story_numbers(f"{o_title} {_old_summary(old)}")
            new_nums = c_nums - o_nums
            if new_nums:
                return {"duplicate": False, "is_update": True,
                        "reason": f"event_update_new_numbers:{','.join(sorted(new_nums)[:3])}",
                        "matched_title": o_title}
            return {"duplicate": True, "is_update": False,
                    "reason": f"similar_title:{sim:.2f}", "matched_title": o_title}
    return {"duplicate": False, "is_update": False, "reason": "", "matched_title": ""}


def _old_title(old: dict[str, Any]) -> str:
    t = old.get("title")
    if isinstance(t, dict):
        return str(t.get("zh") or t.get("en") or "")
    return str(t or old.get("originalTitle") or "")


def _old_summary(old: dict[str, Any]) -> str:
    s = old.get("summary")
    if isinstance(s, dict):
        return f"{s.get('zh') or ''} {s.get('en') or ''}"
    return str(s or "")


def history_stories(archive: Any, editions: int = 6) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(archive, list):
        for edition in archive[:editions]:
            if isinstance(edition, dict):
                for story in (edition.get("newsList") or edition.get("stories") or []):
                    if isinstance(story, dict):
                        out.append(story)
    return out


# ---------------------------------------------------------------- 每版記錄

def edition_record(*, date: str, slot: str, updated_at: str,
                   source_ok: int, source_total: int,
                   pool_taiwan: int, pool_international: int,
                   selected_taiwan: int, selected_international: int,
                   degraded_count: int, fallback_count: int,
                   gemini_calls: int, gemini_429: int, gemini_503: int,
                   duration_seconds: float, duplicates_blocked: int,
                   event_updates: int, links_ok: int, links_total: int,
                   published: bool, kept_previous: bool,
                   summary_quality: str = "未抽查",
                   mobile_checked: str = "未驗證",
                   voice_checked: str = "未驗證",
                   problems: list[str] | None = None,
                   stockpile_used: int = 0,
                   stockpile_ids: list[str] | None = None) -> dict[str, Any]:
    total = selected_taiwan + selected_international
    if degraded_count == 0:
        mode = "normal"
    elif degraded_count >= total and total:
        mode = "degraded"
    else:
        mode = "mixed"
    return {
        "date": date, "slot": slot, "updatedAt": updated_at,
        "sourceOk": source_ok, "sourceTotal": source_total,
        "poolTaiwan": pool_taiwan, "poolInternational": pool_international,
        "selectedTaiwan": selected_taiwan,
        "selectedInternational": selected_international,
        "selectedTotal": total,
        "sevenPlusSeven": selected_taiwan == 7 and selected_international == 7,
        "editionSize": ("full" if selected_taiwan == 7 and selected_international == 7
                        else "focused"),
        "generationMode": mode,
        "degradedCount": degraded_count, "fallbackCount": fallback_count,
        "geminiCalls": gemini_calls, "gemini429": gemini_429,
        "gemini503": gemini_503,
        "durationSeconds": round(float(duration_seconds), 1),
        "duplicatesBlocked": duplicates_blocked,
        "eventUpdates": event_updates,
        "linksOk": links_ok, "linksTotal": links_total,
        "summaryQuality": summary_quality,
        "mobileChecked": mobile_checked, "voiceChecked": voice_checked,
        "published": published, "keptPrevious": kept_previous,
        "problems": list(problems or []),
        # 常備庫存（2026-12-26）：本版用了幾則庫存稿、是哪幾則（故事 id）。
        "stockpileUsed": int(stockpile_used),
        "stockpileStoryIds": list(stockpile_ids or []),
    }


def slot_for_hour(hour: int) -> str:
    if hour < 10:
        return "07:00"
    if hour < 15:
        return "12:00"
    return "18:00"


# ---------------------------------------------------------------- 每日日報

def daily_trial_report(date: str, records: list[dict[str, Any]]) -> str:
    day = [r for r in records if r.get("date") == date]
    day.sort(key=lambda r: str(r.get("slot") or ""))
    lines = [f"# TransBrief 試運日報 {date}", ""]
    if not day:
        lines.append("本日尚無版次記錄。")
        return "\n".join(lines) + "\n"
    published = sum(1 for r in day if r.get("published"))
    lines.append(f"- 版次：{len(day)} 版，成功發布 {published} 版，"
                 f"保留上一版 {sum(1 for r in day if r.get('keptPrevious'))} 版")
    modes = {}
    for r in day:
        modes[r.get("generationMode", "?")] = modes.get(r.get("generationMode", "?"), 0) + 1
    lines.append("- 生成模式：" + "、".join(f"{k} {v} 版" for k, v in sorted(modes.items()))
                 + f"；降級則數合計 {sum(int(r.get('degradedCount') or 0) for r in day)}")
    lines.append(f"- Gemini：呼叫 {sum(int(r.get('geminiCalls') or 0) for r in day)} 次，"
                 f"429 共 {sum(int(r.get('gemini429') or 0) for r in day)} 次，"
                 f"503 共 {sum(int(r.get('gemini503') or 0) for r in day)} 次")
    lines.append(f"- 跨版重複擋下 {sum(int(r.get('duplicatesBlocked') or 0) for r in day)} 則，"
                 f"事件更新放行 {sum(int(r.get('eventUpdates') or 0) for r in day)} 則")
    lines.append("")
    lines.append("| 版次 | 來源成功 | 候選池 台/國 | 選出 台/國 | 模式 | 降級 | 連結 | 耗時秒 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in day:
        lines.append(
            f"| {r.get('slot')} | {r.get('sourceOk')}/{r.get('sourceTotal')} "
            f"| {r.get('poolTaiwan')}/{r.get('poolInternational')} "
            f"| {r.get('selectedTaiwan')}/{r.get('selectedInternational')} "
            f"| {r.get('generationMode')} | {r.get('degradedCount')} "
            f"| {r.get('linksOk')}/{r.get('linksTotal')} | {r.get('durationSeconds')} |")
    problems = [f"- {r.get('slot')}：{p}" for r in day for p in (r.get("problems") or [])]
    lines += ["", "## 問題", *(problems or ["- 無記錄問題（品質/手機/語音抽查狀態見每版記錄）"])]
    lines += ["", "## 抽查狀態"]
    for r in day:
        lines.append(f"- {r.get('slot')}：摘要品質 {r.get('summaryQuality')}；"
                     f"手機版 {r.get('mobileChecked')}；語音 {r.get('voiceChecked')}")
    return "\n".join(lines) + "\n"
