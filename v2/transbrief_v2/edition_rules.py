"""版次層級純邏輯：對齊初手版 redesign_rules.py／edition_ops.py（2026-12-27 B 批）。

本模組只放無副作用的純函式，供產生端（ai_content）與驗證端
（contracts）共用同一套邏輯，與初手版 publish_gate／validate／
check_build 共用 redesign_rules 的作法一致：

- normalize_zh_numbers：阿拉伯數字正規化（初手版 PR #29）。
- pick_hook／pick_home_big：首頁鉤子與大卡配比（初手版 PR #22）。
- duplicate_verdict／history_stories：跨版去重回看近 6 版（初手版 PR #28）。

v2 資料形狀與初手版不同（story.title/summary 為 {zh,en}、原文連結在
story.source.url、候選為 originalTitle/originalUrl/originalSummary），
介面層在此適配，判定邏輯與門檻數字與初手版相同。
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- 數字正規化
# 逐字對照初手版 redesign_rules.normalize_zh_numbers（PR #29）：
# 年份/版本/小數/百分比保留阿拉伯數字：一萬元等自然中文不動。
_ZH_DIGITS = {"零": "0", "○": "0", "〇": "0", "一": "1", "二": "2", "三": "3",
              "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
_ZH_DIGIT_CLASS = "零○〇一二三四五六七八九"


def _zh_digit_seq(seq: str) -> str:
    return "".join(_ZH_DIGITS.get(ch, ch) for ch in seq)


def _cn_small_number(text: str):
    if "點" in text:
        whole, frac = text.split("點", 1)
        w = _cn_small_number(whole)
        if w is None or not frac or any(ch not in _ZH_DIGITS for ch in frac):
            return None
        return f"{w}.{_zh_digit_seq(frac)}"
    total = 0
    current = 0
    seen = False
    for ch in text:
        if ch in _ZH_DIGITS and ch not in "零○〇":
            current = int(_ZH_DIGITS[ch])
            seen = True
        elif ch in "零○〇":
            current = 0
            seen = True
        elif ch == "十":
            total += (current or 1) * 10
            current = 0
            seen = True
        elif ch == "百":
            total += (current or 1) * 100
            current = 0
            seen = True
        else:
            return None
    return str(total + current) if seen else None


def normalize_zh_numbers(text: Any) -> str:
    """年份/版本/小數/百分比保留阿拉伯數字：二○二七年->2027年、一一六年->116年、
    一。零版/一點零版/1。0版->1.0版、百分之四十七->47%。一萬元等自然中文不動。"""
    text = str(text or "")
    text = text.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    text = re.sub(
        rf"([0-9{_ZH_DIGIT_CLASS}])\s*(?:點|。|．|\.)\s*([0-9{_ZH_DIGIT_CLASS}]{{1,3}})(?=\s*(?:版|倍|％|%))",
        lambda m: f"{_zh_digit_seq(m.group(1))}.{_zh_digit_seq(m.group(2))}", text)

    def _pct(m: re.Match) -> str:
        val = _cn_small_number(m.group(1))
        return f"{val}%" if val is not None else m.group(0)

    text = re.sub(rf"百分之([{_ZH_DIGIT_CLASS}十百點]+)", _pct, text)
    text = re.sub(rf"([{_ZH_DIGIT_CLASS}])(?=個百分點)", lambda m: _zh_digit_seq(m.group(1)), text)
    text = re.sub(r"([一二三四五六七八九])0(?=[週周年歲])", lambda m: f"{_ZH_DIGITS[m.group(1)]}0", text)
    text = re.sub(rf"([{_ZH_DIGIT_CLASS}]{{3,4}})(?=年)", lambda m: _zh_digit_seq(m.group(1)), text)
    text = re.sub(rf"[{_ZH_DIGIT_CLASS}]{{3,}}",
                  lambda m: _zh_digit_seq(m.group(0)) if any(c in m.group(0) for c in "零○〇") else m.group(0),
                  text)
    return text


# ---------------------------------------------------------------- 分區排序
# 對照初手版 redesign_rules：importance／impact_score／category_fit／sort_zone。
CATEGORY_KEYWORDS = {
    "安全與外交": r"外交|國防|軍事|戰|安全|聯合國|使館|台海|飛彈|演習|緝毒|毒品|summit|diplomat|military|security|war|drug|narcotic",
    "能源與物價": r"油價|電價|能源|物價|通膨|汽油|天然氣|oil|energy|price|inflation|gas",
    "金融與貿易": r"股|匯率|關稅|貿易|金融|銀行|貸款|出口|進口|tariff|trade|bank|stock|market",
    "科技與供應鏈": r"晶片|半導體|科技|人工智慧|供應鏈|台積電|chip|semiconductor|technology|supply",
    "氣候與災害": r"颱風|地震|洪水|氣候|災害|豪雨|寒流|storm|flood|climate|earthquake|weather",
    "健康與社會": r"健康|醫療|疾病|疫情|社會|教育|勞工|防疫|廚餘|養豬|糧食|農業|缺工|求職|health|disease|hospital|social|fao|food|agricultur",
    "文化與生活": r"文化|影展|生活|旅遊|節慶|運動|culture|film|travel|festival|sport",
}


def importance(story: Mapping[str, Any]) -> int:
    try:
        return max(1, min(5, int(story.get("importance") or 3)))
    except Exception:
        return 3


def impact_score(story: Mapping[str, Any]) -> int:
    imp = story.get("impact") or {}
    kind = str(imp.get("kind") or "")
    base = {"direct": 3, "indirect": 2, "local": 3, "none": 0}.get(kind, 1)
    return base * 10 + importance(story)


def category_fit(story: Mapping[str, Any]) -> bool:
    cat = str((story.get("category") or {}).get("zh") or "")
    title = (str((story.get("title") or {}).get("zh") or "") + " "
             + str((story.get("title") or {}).get("en") or ""))
    pat = CATEGORY_KEYWORDS.get(cat)
    return bool(pat and re.search(pat, title, re.I))


def sort_zone(stories: Sequence[Mapping[str, Any]], zone: str) -> list[Mapping[str, Any]]:
    items = [s for s in stories if s.get("zone") == zone]
    if zone == "taiwan":
        return sorted(items, key=lambda s: (-importance(s), -int(category_fit(s))))
    return sorted(items, key=lambda s: (-impact_score(s), -int(category_fit(s)), -importance(s)))


def split_zones(stories: Sequence[Mapping[str, Any]]):
    return sort_zone(stories, "taiwan"), sort_zone(stories, "international")


# ---------------------------------------------------------------- 首頁鉤子與大卡
def pick_hook(stories: Sequence[Mapping[str, Any]]):
    """對照初手版 pick_hook：台灣優先（台灣區排序第一則），其次國際區；
    鉤子＝主打標題＋問句「這對台灣有什麼影響？」（「」不用破折號）。
    回傳 (hook_dict, lead_story)；無故事回傳 (None, None)。"""
    tw, intl = split_zones(stories)
    lead = (tw or intl or [None])[0]
    if not lead:
        return None, None
    zh = str(lead["title"]["zh"]).rstrip("。")
    en = str(lead["title"]["en"]).rstrip(".")
    hook = {"zh": f"{zh}，「這對台灣有什麼影響？」",
            "en": f"{en}, \u201cWhat does it mean for Taiwan?\u201d"}
    return hook, lead


def pick_home_big(stories: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """對照初手版 pick_home_big：台灣2+國際1；第二則台灣重要度<3 改台灣1+國際2。"""
    tw, intl = split_zones(stories)
    if len(tw) >= 2 and importance(tw[1]) >= 3:
        return list(tw[:2]) + list(intl[:1])
    return list(tw[:1]) + list(intl[:2])


def build_homepage(taiwan_stories: Sequence[Mapping[str, Any]],
                   international_stories: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """組版首頁欄位：hook／hookStoryId／featuredStoryIds，全部由
    pick_hook／pick_home_big 依初手版規則產生，不由 AI 或人工填寫。"""
    stories = list(taiwan_stories) + list(international_stories)
    hook, lead = pick_hook(stories)
    featured = pick_home_big(stories)
    return {
        "hook": hook or {"zh": "", "en": ""},
        "hookStoryId": str(lead.get("storyId") or "") if lead else "",
        "featuredStoryIds": [str(s.get("storyId") or "") for s in featured],
    }


# ---------------------------------------------------------------- 跨版去重
# 對照初手版 edition_ops：_tokens／title_similarity／story_numbers／
# duplicate_verdict／history_stories（回看近 6 版）。
HISTORY_EDITIONS = 6
_STOP = set("the a an and or of to in for on with as at by from is are was were be this that it its taiwan update news".split())


def _tokens(text: Any) -> set[str]:
    low = str(text or "").lower()
    words = {w for w in re.findall(r"[a-z]{3,}", low) if w not in _STOP}
    zh = re.sub(r"[^一-鿿]", "", low)
    words |= {zh[i:i + 2] for i in range(max(0, len(zh) - 1))}
    return words


def title_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def story_numbers(text: Any) -> set[str]:
    return set(re.findall(r"\d[\d,.]*%?", str(text or "")))


def _old_title(old: Mapping[str, Any]) -> str:
    t = old.get("title")
    if isinstance(t, dict):
        return str(t.get("zh") or t.get("en") or "")
    return str(t or old.get("originalTitle") or "")


def _old_summary(old: Mapping[str, Any]) -> str:
    s = old.get("summary")
    if isinstance(s, dict):
        return str(s.get("zh") or s.get("en") or "")
    return str(s or old.get("originalSummary") or "")


def _old_url(old: Mapping[str, Any]) -> str:
    url = old.get("url") or old.get("originalUrl")
    if not url and isinstance(old.get("source"), Mapping):
        url = old["source"].get("url")
    return str(url or "").strip().lower().rstrip("/")


def duplicate_verdict(candidate: Mapping[str, Any],
                      history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """比對近 6 版已刊新聞（對照初手版 edition_ops.duplicate_verdict）。

    回傳 {duplicate, is_update, reason, matched_title}：
    同網址或同 candidateId -> duplicate 擋下；
    標題高度相似（>= 0.55）且無新數字 -> duplicate 擋下；
    相似但出現新數字（重大進展跡象）-> 放行並標 is_update。
    candidate 用 v2 候選欄位（originalUrl/originalTitle/originalSummary），
    history 用 v2 已刊故事（source.url、title/summary {zh,en}）。"""
    c_url = str(candidate.get("originalUrl") or candidate.get("url") or "").strip().lower().rstrip("/")
    c_title = str(candidate.get("originalTitle") or candidate.get("title") or "")
    c_text = f"{c_title} {candidate.get('originalSummary') or candidate.get('description') or ''}"
    c_nums = story_numbers(c_text)
    c_id = str(candidate.get("candidateId") or "")
    for old in history:
        o_url = _old_url(old)
        o_title = _old_title(old)
        if c_id and str(old.get("candidateId") or "") == c_id:
            return {"duplicate": True, "is_update": False,
                    "reason": "same_candidate", "matched_title": o_title}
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


def flatten_history(editions: Sequence[Any], editions_count: int = HISTORY_EDITIONS) -> list[dict[str, Any]]:
    """把近 editions_count 版的版次資料攤平成已刊故事清單（對照初手版
    history_stories(archive, editions=6)）。每版可為 dict，故事放在
    newsList／stories，或 v2 試跑 edition.json 的 taiwan／international
    兩個分區清單裡。"""
    out: list[dict[str, Any]] = []
    for edition in list(editions)[:editions_count]:
        if not isinstance(edition, Mapping):
            continue
        stories: list[Any] = []
        for key in ("newsList", "stories"):
            if isinstance(edition.get(key), list):
                stories = edition[key]
                break
        else:
            for key in ("taiwan", "international"):
                if isinstance(edition.get(key), list):
                    stories.extend(edition[key])
        for story in stories:
            if isinstance(story, dict):
                out.append(story)
    return out