#!/usr/bin/env python3
"""最小事實關（2027-01-01 定案版・設計五）：規則＋來源文字比對，
零新增呼叫。三件工具：

1. 譯名表（TERM_TABLE）：人名／機構的確定性對照。來源出現該詞、
   草稿中文欄位出現錯誤譯法（或人名原文未譯）→ 明確衝突、直接擋。
2. 數字／日期比對：草稿的數字正規化（億／萬／百萬／千萬／million／
   billion 換算、百分比、日期）後必須能在來源文字找到對應。大額／
   百分比／日期／帶量級單位的數字對不上 → 明確衝突、直接擋；小數字
   對不上先記錄不擋（換算與推導多、誤判率要靠試跑量測）。
   日期以完整 (年,月,日) 一組獨立比對、不拆散進一般數字池；
   百分比與百分點分池（不同量綱不互配）；未縮放整數精確比對，
   只有縮放換算與百分比保留容差（2027-01-01 三方審查修正 B1/B2/B6）。

   2027-01-02 修法包（站主核准・三級）新增：
   - 解析器補：英文月份名日期、民國年換算、量級詞百萬／千萬、
     來源端年份 token 共存（日期組照留，年份另登記 plain 整數）、
     來源端中文數字解析（只擴充錨點比對池，稿子端不解析）。
   - 三態判定（G1）：FACT_NUMBER 發現分 CONFLICT（錨點有同類
     證據、比對不上＝已確認矛盾，blocking 照舊）與 UNVERIFIABLE
     （錨點無同類證據或格式無法解析＝無法確認，blocking=False、
     重大者標 quarantine 由出生閘門隔離待複核）。判定規則寫死
     在 _date_verdict／_number_verdict，不用啟發式。
3. 完成狀態檢查：來源是未然語氣（will／plans／proposed／計畫
   ／預定…），草稿卻寫成已完成 → 只記錄不擋（2027-01-01 三方
   審查修正 B7：文章級比對會誤傷「同篇不同階段」的合法稿，對齊
   定案版「記錄不擋試跑、只有譯名與數字明確衝突直擋」）。

定位明文：這是「最小」事實關，不是完整事實查核——因果扭曲、
張冠李戴這類語意層錯誤它抓不到，不給假安全感。比對錨點是寫稿
當下手邊的來源標題＋摘要（feed 原文），不是來源全文。

本模組純邏輯、不 import 出刊管線，方便單獨測試與兩版共用。
譯名表的日常增補屬一級維護（只改 TERM_TABLE 資料、不動邏輯）。
"""
from __future__ import annotations

import re
from typing import Any

# ── 譯名表（種子：2027-01-01 早版實證錯誤）──
# source_terms：來源文字（英／中）出現任一詞，才啟動本條檢查。
# correct_zh：正確譯法（記錄用，兼供第 3 步程式直修）。
# wrong_zh：草稿中文欄位出現任一 → 擋。
# latin_block：True 時，source_terms 的拉丁原文出現在中文欄位
# （未譯）也擋——限表內詞，不擴及一般英文。
TERM_TABLE: list[dict[str, Any]] = [
    {
        "source_terms": ["Anand"],
        "correct_zh": "阿南德",
        "wrong_zh": ["安南"],
        "latin_block": True,
    },
    {
        "source_terms": ["NASA"],
        "correct_zh": "美國太空總署",
        "wrong_zh": [],
        "latin_block": True,
    },
    {
        "source_terms": ["North Atlantic Treaty Organization", "NATO"],
        "correct_zh": "北約",
        "wrong_zh": [],
        "latin_block": False,
    },
]

_ZH_FIELDS = ("title", "summary", "zhContent")
_EN_FIELDS = ("enTitle", "enSummary", "enContent")

_SCALE_WORDS = [
    (r"億", 1e8),
    (r"百萬", 1e6),
    (r"千萬", 1e7),
    (r"萬", 1e4),
    (r"(?:billions?|bn)\b", 1e9),
    (r"(?:millions?|mn)\b", 1e6),
    (r"(?:thousands?)\b", 1e3),
]
_NUMBER_RE = re.compile(
    r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(億|百萬|千萬|萬|billions?|bn|millions?|mn|thousands?"
    r"|percentage\s+points?|percent|per\s+cent|%|％)?",
    re.IGNORECASE,
)
# 百分點的中文寫法常隔著「個」（上升 5 個百分點），獨立一支 regex。
_PP_ZH_RE = re.compile(
    r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*個?\s*百分點")
_DATE_RES = [
    re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})"),
    re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日"),
    re.compile(r"(\d{1,2})月(\d{1,2})日"),
]

# ── 英文月份名日期（2027-01-02 修法包・解析器 (a)）──
# 歐美官方來源（state.gov／GOV.UK／CPSC／FDA）慣寫月份名日期，
# 舊解析器抽不出 → 中文稿的完整日期一律對不上被擋（今早事故
# 最大宗）。長名在前（alternation 有序，避免 Sep 先吃 September）。
_MONTH_NAME_TO_NUM = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sept": 9, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_EN_MONTH_ALT = (
    "January|February|March|April|May|June|July|August|September|"
    "October|November|December|Sept|Jan|Feb|Mar|Apr|Jun|Jul|Aug|"
    "Sep|Oct|Nov|Dec")
_EN_DATE_RES = [
    # January 1, 2027 ／ Dec 31, 2026
    re.compile(
        rf"\b(?P<mon>{_EN_MONTH_ALT})\.?\s+(?P<day>\d{{1,2}})"
        rf"(?:st|nd|rd|th)?\s*,?\s*(?P<yr>\d{{4}})\b", re.IGNORECASE),
    # 1 January 2009 ／ 24 December 2026
    re.compile(
        rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+"
        rf"(?P<mon>{_EN_MONTH_ALT})\.?\s*,?\s*(?P<yr>\d{{4}})\b",
        re.IGNORECASE),
    # January 3（無年份）
    re.compile(
        rf"\b(?P<mon>{_EN_MONTH_ALT})\.?\s+(?P<day>\d{{1,2}})"
        rf"(?:st|nd|rd|th)?\b", re.IGNORECASE),
    # 3 January（無年份）
    re.compile(
        rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+"
        rf"(?P<mon>{_EN_MONTH_ALT})\.?\b", re.IGNORECASE),
]

# ── 民國年日期（2027-01-02 修法包・解析器 (b)）──
# 台方政府 feed 慣寫民國年（116年1月1日）。只認「三位數年份
# （100–200）＋年＋月＋日」完整結構（Claude 防誤吃條件）：
# 「3年」這類期間、兩位數、四位數（走既有西元路徑）一律不碰。
_ROC_DATE_RE = re.compile(r"(\d{3})年(\d{1,2})月(\d{1,2})日")
_ROC_YEAR_MIN, _ROC_YEAR_MAX = 100, 200

# ── 中文數字（2027-01-02 修法包・錨點端先行）──
# 只在來源端（source_side=True）解析，擴充錨點比對池；稿子端
# 不解析（稿子端解析＋影子模式是下一階段另案）。安全條件寫死：
# 候選字串必須含至少一個實數字字元（零一二三四五六七八九兩），
# 純單位起頭（十萬、百萬）與詞彙化用法（千萬不要、十分、第一、
# 三大）不解析，避免把詞當數。redesign_rules.normalize_zh_numbers
# 是顯示正規化器（刻意保留自然中文數字），用途不同、不重用。
_ZH_DIGITS = {"零": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_SMALL = {"十": 10, "百": 100, "千": 1000}
_ZH_BIG = {"萬": 10 ** 4, "億": 10 ** 8}
_ZH_NUM_CHARS = "零一二三四五六七八九兩十百千萬億點"
_ZH_PCT_RE = re.compile(rf"百分之([{_ZH_NUM_CHARS}]+)")
_ZH_PP_RE = re.compile(rf"([{_ZH_NUM_CHARS}]+)個?百分點")
_ZH_PLAIN_PCT_RE = re.compile(rf"([{_ZH_NUM_CHARS}]+)[%％]")
_ZH_SCALED_RE = re.compile(rf"([{_ZH_NUM_CHARS}]+[萬億])")


def _zh_int_value(s: str) -> float | None:
    """中文整數（段演算法：十百千為段內單位、萬億為段單位）。
    含非法字元或空字串回 None。"""
    total = 0.0
    section = 0.0
    digit: int | None = None
    seen = False
    for ch in s:
        if ch in _ZH_DIGITS:
            digit = _ZH_DIGITS[ch]
            seen = True
        elif ch in _ZH_SMALL:
            if digit is None:
                digit = 1
            section += digit * _ZH_SMALL[ch]
            digit = None
            seen = True
        elif ch in _ZH_BIG:
            if digit is not None:
                section += digit
                digit = None
            if section == 0:
                section = 1
            total += section * _ZH_BIG[ch]
            section = 0.0
            seen = True
        else:
            return None
    if digit is not None:
        section += digit
    total += section
    return total if seen else None


def _zh_numeral_value(s: str) -> float | None:
    """中文數字字串 → float（含「點」小數與尾端段單位，如
    三點五億）；無法解析回 None。"""
    mult = 1.0
    if "點" in s and s[-1:] in _ZH_BIG:
        mult = float(_ZH_BIG[s[-1]])
        s = s[:-1]
    if "點" in s:
        head, _, tail = s.partition("點")
        if not tail or any(c not in _ZH_DIGITS for c in tail):
            return None
        base = _zh_int_value(head) if head else 0.0
        if base is None:
            return None
        frac = 0.0
        pos = 0.1
        for c in tail:
            frac += _ZH_DIGITS[c] * pos
            pos /= 10.0
        return (base + frac) * mult
    value = _zh_int_value(s)
    return None if value is None else value * mult


def _zh_candidate_ok(s: str) -> bool:
    """中文數字候選的安全條件：至少含一個實數字字元。"""
    return any(c in _ZH_DIGITS for c in s)

_UNREALIZED_MARKERS = [
    r"\bwill\b", r"\bplans?\s+to\b", r"\bplanned\b", r"\bplanning\b",
    r"\bpropos(?:e|ed|es|al|als)\b", r"\bexpected\s+to\b",
    r"\baims?\s+to\b", r"\bseeks?\s+to\b", r"\bscheduled\s+to\b",
    r"\bto\s+be\s+(?:held|launched|built|completed|released)\b",
    r"\bset\s+to\b", r"\bslated\s+to\b",
    r"計畫", r"預定", r"預計", r"擬", r"將於",
]
_COMPLETION_MARKERS_ZH = [
    "已完成", "完成了", "已組裝", "組裝完成", "已啟用", "正式啟用",
    "已發射", "已上路", "已開始營運", "已通車", "已完工", "完工啟用",
    "已移至", "已運抵", "已上線",
]
_COMPLETION_MARKERS_EN = [
    r"\bhas\s+completed\b", r"\bhave\s+completed\b",
    r"\bwas\s+completed\b", r"\bhas\s+been\s+assembled\b",
    r"\bwas\s+launched\b", r"\bhas\s+launched\b",
    r"\bis\s+now\s+operational\b",
]


def _scale_of(unit: str | None) -> float:
    if not unit:
        return 1.0
    u = unit.lower()
    for pattern, scale in _SCALE_WORDS:
        if re.fullmatch(pattern, u, re.IGNORECASE):
            return scale
    return 1.0


def _unit_kind(unit: str | None) -> str:
    """單位分類：percent（%／％／percent／per cent）／pp（百分點、
    percentage points）／scaled（億／萬／million…）／plain（無單位）。"""
    if not unit:
        return "plain"
    u = re.sub(r"\s+", " ", unit.strip().lower())
    if u in ("%", "％", "percent", "per cent"):
        return "percent"
    if u.startswith("percentage point"):
        return "pp"
    return "scaled"


def extract_numbers(text: str, *,
                    source_side: bool = False) -> list[dict[str, Any]]:
    """抽出文字中的數字並正規化：回傳 [{value, percent, scaled,
    kind, raw}]，kind ∈ date／percent／pp／scaled／plain。

    日期（B1 修正）：以完整 (年,月,日) tuple 為一筆 kind="date"
    獨立比對、**不拆散進一般數字池**（舊法拆年／月／日混池，
    2027-01-02 與 2027-02-01 會誤判相符）；無年份的月日記為
    (None, 月, 日)。percent 相容欄位：percent=True 只給百分比，
    百分點 percent=False、kind="pp"，兩者分池不互配（B2）。

    source_side=True（只用於來源錨點，2027-01-02 修法包）：
    - 年份 token 共存：完整日期的年份另以 plain 整數登記一份
      （精確比對專用，修法包解析器 (d)），稿子單獨提年份能對上；
      月／日不登記（B1 不拆散原則不變）。
    - 中文數字解析（百分之X／X個百分點／X%／尾接萬億）擴充錨點
      比對池；稿子端刻意不解析（下一階段另案）。
    """
    text = str(text or "")
    found: list[dict[str, Any]] = []
    taken_spans: list[tuple[int, int]] = []

    def _taken(m: re.Match) -> bool:
        return any(start <= m.start() < end
                   for start, end in taken_spans)

    def _add_date(date_tuple, raw: str) -> None:
        found.append({"value": None, "percent": False, "scaled": True,
                      "kind": "date", "date": date_tuple, "raw": raw})
        if source_side and date_tuple[0] is not None:
            found.append({"value": float(date_tuple[0]),
                          "percent": False, "scaled": False,
                          "kind": "plain", "raw": str(date_tuple[0]),
                          "via": "date_year"})

    # 英文月份名日期（帶年份的型式先抽，避免無年份型式先吃）
    for pattern in _EN_DATE_RES:
        for m in pattern.finditer(text):
            if _taken(m):
                continue
            month = _MONTH_NAME_TO_NUM.get(
                m.group("mon").lower().rstrip("."))
            day = int(m.group("day"))
            if month is None or not (1 <= day <= 31):
                continue
            taken_spans.append(m.span())
            year_group = m.groupdict().get("yr")
            _add_date((int(year_group) if year_group else None,
                       month, day), m.group(0))

    # 民國年日期（先於一般日期：「1月1日」不被無年份型式先吃、
    # 「116」不落進一般數字池）
    for m in _ROC_DATE_RE.finditer(text):
        if _taken(m):
            continue
        roc_year = int(m.group(1))
        month, day = int(m.group(2)), int(m.group(3))
        if not (_ROC_YEAR_MIN <= roc_year <= _ROC_YEAR_MAX
                and 1 <= month <= 12 and 1 <= day <= 31):
            continue
        taken_spans.append(m.span())
        _add_date((roc_year + 1911, month, day), m.group(0))

    for pattern in _DATE_RES:
        for m in pattern.finditer(text):
            if _taken(m):
                continue
            taken_spans.append(m.span())
            groups = [g for g in m.groups() if g is not None]
            if len(groups) == 3:
                date_tuple = (int(groups[0]), int(groups[1]), int(groups[2]))
            else:
                date_tuple = (None, int(groups[0]), int(groups[1]))
            _add_date(date_tuple, m.group(0))
    for m in _PP_ZH_RE.finditer(text):
        if _taken(m):
            continue
        taken_spans.append(m.span())
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        found.append({"value": value, "percent": False, "scaled": True,
                      "kind": "pp", "raw": m.group(0)})
    for m in _NUMBER_RE.finditer(text):
        if _taken(m):
            continue
        raw_num, unit = m.group(1), m.group(2)
        kind = _unit_kind(unit)
        if kind == "pp":
            taken_spans.append(m.span())
            try:
                value = float(raw_num.replace(",", ""))
            except ValueError:
                continue
            found.append({"value": value, "percent": False, "scaled": True,
                          "kind": "pp", "raw": m.group(0)})
            continue
        try:
            value = float(raw_num.replace(",", "")) * _scale_of(unit)
        except ValueError:
            continue
        is_percent = (kind == "percent")
        scaled = kind == "scaled"
        found.append({"value": value, "percent": is_percent,
                      "scaled": scaled or is_percent, "kind": kind,
                      "raw": m.group(0)})
    if source_side:
        _extract_zh_numbers(text, found, taken_spans)
    return found


def _extract_zh_numbers(text: str, found: list[dict[str, Any]],
                        taken_spans: list[tuple[int, int]]) -> None:
    """來源端中文數字解析（修法包・錨點端先行）。尊重既有
    taken_spans（阿拉伯數字／日期已佔用的區間起點不重複抽）。"""
    passes = [
        (_ZH_PP_RE, "pp"),
        (_ZH_PCT_RE, "percent"),
        (_ZH_PLAIN_PCT_RE, "percent"),
        (_ZH_SCALED_RE, "scaled"),
    ]
    for pattern, kind in passes:
        for m in pattern.finditer(text):
            if any(start <= m.start() < end
                   for start, end in taken_spans):
                continue
            candidate = m.group(1)
            if not _zh_candidate_ok(candidate):
                continue
            value = _zh_numeral_value(candidate)
            if value is None:
                continue
            taken_spans.append(m.span())
            found.append({"value": value, "percent": kind == "percent",
                          "scaled": True, "kind": kind,
                          "raw": m.group(0), "via": "zh"})


def _tolerant_match(draft_value: float, source_values: list[float]) -> bool:
    for sv in source_values:
        if sv == 0:
            if draft_value == 0:
                return True
            continue
        if abs(draft_value - sv) <= max(1e-9, abs(sv) * 0.005):
            return True
    return False


def _number_matches(draft_num: dict[str, Any],
                    source_numbers: list[dict[str, Any]]) -> bool:
    """一筆草稿數字是否能在來源找到對應（B2／B6）：
    百分比只配百分比池、百分點只配百分點池；一般數字池＝來源的
    scaled＋plain（換算後同值可互配）。未縮放整數（年份、件數、
    金額原值）精確比對——0.5% 容差曾讓 2035 誤配 2027；縮放換算
    與百分比／百分點保留 0.5% 容差（換算誤差）。"""
    kind = draft_num.get("kind") or ("percent" if draft_num.get("percent")
                                     else "scaled" if draft_num.get("scaled")
                                     else "plain")
    if kind == "percent":
        pool = [n["value"] for n in source_numbers
                if n.get("kind") == "percent" and n.get("value") is not None]
        return _tolerant_match(draft_num["value"], pool)
    if kind == "pp":
        pool = [n["value"] for n in source_numbers
                if n.get("kind") == "pp" and n.get("value") is not None]
        return _tolerant_match(draft_num["value"], pool)
    pool = [n["value"] for n in source_numbers
            if n.get("kind") in ("scaled", "plain")
            and n.get("value") is not None]
    if kind == "plain" and float(draft_num["value"]).is_integer():
        return any(draft_num["value"] == sv for sv in pool)
    return _tolerant_match(draft_num["value"], pool)


def _date_matches(draft_date, source_dates: list) -> bool:
    """日期比對：完整元組相同，或草稿是無年份月日而來源有任一
    同月日的完整日期（草稿主張少於錨點證據，不算錯）。"""
    if draft_date in source_dates:
        return True
    if draft_date[0] is None:
        return any(sd[1:] == draft_date[1:] for sd in source_dates)
    return False


def _date_verdict(draft_date, source_dates: list) -> str:
    """日期三態判定（2027-01-02 修法包 G1，規則寫死、不用
    啟發式）：比對不符時，判 CONFLICT 還是 UNVERIFIABLE。
    - 錨點完全沒有日期條目 → UNVERIFIABLE（無證據可比對）。
    - 草稿 (y,m,d)：錨點有同 (m,d) 的完整日期（年份必然不同，
      否則比對階段已相符）→ CONFLICT（日期明確寫錯）；
      錨點只有同 (m,d) 的無年份條目 → UNVERIFIABLE（年份無從
      確認）；其餘（有日期但無同月日）→ CONFLICT。
    - 草稿 (None,m,d)：有日期但無同月日（同月日已在比對階段
      相符）→ CONFLICT。"""
    if not source_dates:
        return "unverifiable"
    year, month, day = draft_date
    if year is not None:
        if any(sd[0] is not None and sd[1:] == (month, day)
               for sd in source_dates):
            return "conflict"
        if (None, month, day) in source_dates:
            return "unverifiable"
        return "conflict"
    return "conflict"


def _number_verdict(draft_num: dict[str, Any],
                    source_numbers: list[dict[str, Any]]) -> str:
    """數字三態判定（2027-01-02 修法包 G1）：比對不符時，
    該數字所屬的錨點池（percent／pp／一般池，與 _number_matches
    同分池規則）為空 → UNVERIFIABLE（錨點根本沒有可比對的
    證據）；池非空但無一相符 → CONFLICT（有證據、對不上）。"""
    kind = draft_num.get("kind") or (
        "percent" if draft_num.get("percent")
        else "scaled" if draft_num.get("scaled") else "plain")
    if kind == "percent":
        pool = [n for n in source_numbers if n.get("kind") == "percent"]
    elif kind == "pp":
        pool = [n for n in source_numbers if n.get("kind") == "pp"]
    else:
        pool = [n for n in source_numbers
                if n.get("kind") in ("scaled", "plain")]
    return "unverifiable" if not pool else "conflict"


def _impact_field(draft: dict[str, Any], key: str) -> str:
    """安全萃取 impact 欄位（B3 修正）：impact 非 dict（例如模型
    回了字串）視為 {}，不得 AttributeError 當機。"""
    impact = draft.get("impact")
    if isinstance(impact, dict):
        return str(impact.get(key) or "")
    return ""


def _draft_texts(draft: dict[str, Any]) -> tuple[str, str]:
    zh_parts, en_parts = [], []
    for field in _ZH_FIELDS:
        zh_parts.append(str(draft.get(field) or ""))
    for field in _EN_FIELDS:
        en_parts.append(str(draft.get(field) or ""))
    zh_parts.append(_impact_field(draft, "zh"))
    en_parts.append(_impact_field(draft, "en"))
    return "\n".join(zh_parts), "\n".join(en_parts)


def _term_in_text(term: str, text: str) -> bool:
    """術語出現判定（B5）：拉丁詞用不分大小寫＋拉丁字母邊界
    （前後不得是拉丁字母：避免 senator 誤中 NATO、也避免 nasa
    小寫漏擋）。不用 \\b——中文字符在 Unicode 裡算 \\w，
    「NASA公布」裡 A 與公之間沒有 \\b，\\b 會漏擋；以
    (?<![A-Za-z])／(?![A-Za-z]) 表達「拉丁詞邊界」才正確。"""
    if re.search(r"[A-Za-z]", term):
        return bool(re.search(
            rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])",
            text, re.IGNORECASE))
    return term in text


# ── 程式降級的來源錨點門檻（2027-01-01 定案版第 7 步・部分收緊）──
# 第 5 步的 impact 程式降級是「程式代替模型判定來源沒有可驗證的
# 影響傳導路徑」——手邊的來源錨點（標題＋摘要）太薄時，這個判定
# 不成立：只有標題＋一行短描述的登陸頁，程式其實「沒料可判」，
# 誠實歸類應是證據不足（進待延續區），不是降級放行。2026-12-31
# 早版 UKHSA 冷健康警報正是薄錨點（標題＋摘要僅 77 字）被降級
# 放行、內文未錨定主張（「首波」）跟著進版（驗收落差 #2）。
# 數字依據（2027-01-01 實測 9 份 pool 快照、n=1467 候補，長度
# ＝標題＋摘要字元數）：UKHSA 型 77 字；state_dept media note
# 531–681 字（Mens 任命 612）；全體中位數 221。門檻 200 約當
# 中位數、UKHSA 的 2.6 倍、state_dept 最薄者的 0.38 倍：至少要
# 有一段成段的來源文字，程式判定才有依據。可調常數（調整屬
# 一級維護，但調整時須重跑第 7 步邊界測試）。
MIN_DOWNGRADE_ANCHOR_CHARS = 200


def source_anchor_sufficient(source_text: str) -> bool:
    """來源錨點（標題＋摘要）是否厚到足以支撐程式降級判定。
    只供 impact 程式降級的前置把關；事實關本身的比對不設此限
    （薄錨點的事實關發現照常記錄、blocking 照常擋）。
    長度以 strip 後計（第 7 步三方審查修正 W5：前後空白不算
    厚度）；None／非字串以 str() 歸一後再量，不拋例外。"""
    return len(str(source_text or "").strip()) >= MIN_DOWNGRADE_ANCHOR_CHARS


class FactGateError(RuntimeError):
    """事實關機制本身執行失敗（第 7 步三方審查修正 W9）。

    check_draft 拋例外代表「把關機制壞了」，不是「這篇稿不好」：
    呼叫端必須讓它一路中止本版（走 EXCEPTION_ABORT），不得被
    寫稿迴圈的泛用 except 當成模型回應失敗吞掉、更不得在事實
    關失效的狀態下照常出刊——定案三級罰把「事實關機制本身
    失效」列為系統性事實失敗的一種。"""


def check_draft(draft: dict[str, Any], source_text: str) -> list[dict[str, Any]]:
    """對一份草稿跑最小事實關。draft 用寫稿欄位形狀（title／
    summary／zhContent／enTitle／enSummary／enContent／impact）。
    回傳 findings：[{type, field, detail, blocking, verdict?,
    quarantine?}]，空清單＝全過。
    blocking=True 是明確衝突（定案：直接擋）；False 只記錄不擋，
    供試跑量測誤判率。FACT_NUMBER 另帶 verdict（conflict／
    unverifiable，2027-01-02 修法包 G1）；unverifiable 且重大
    （日期／帶量級／百分比／≥1000）者帶 quarantine=True，由
    呼叫端隔離待複核，不擋、不進補稿重寫。"""
    findings: list[dict[str, Any]] = []
    source_text = str(source_text or "")
    # B4：空來源時「找不到對應」不等於「證明草稿錯」——只記一筆
    # FACT_SOURCE_MISSING（不擋）就收工，不逐一誤擋草稿的大數字。
    if not source_text.strip():
        return [{
            "type": "FACT_SOURCE_MISSING", "field": "source",
            "detail": "來源文字為空，事實關無錨點可比對（不擋、僅記錄）",
            "blocking": False,
        }]
    zh_text, en_text = _draft_texts(draft)

    # 1) 譯名表
    for entry in TERM_TABLE:
        hit_term = next(
            (t for t in entry["source_terms"]
             if _term_in_text(t, source_text)),
            None)
        if not hit_term:
            continue
        for wrong in entry.get("wrong_zh") or []:
            if wrong in zh_text:
                findings.append({
                    "type": "FACT_TERM", "field": "zh",
                    "detail": f"譯名錯誤：來源 {hit_term} 應譯「{entry['correct_zh']}」，草稿寫「{wrong}」",
                    "blocking": True, "verdict": "conflict",
                })
        if entry.get("latin_block"):
            for field in _ZH_FIELDS + ("impact.zh",):
                value = (_impact_field(draft, "zh")
                         if field == "impact.zh"
                         else str(draft.get(field) or ""))
                if not _term_in_text(hit_term, value):
                    continue
                # B5：「正確譯名（原文）」是合法寫法——同一欄位已
                # 出現 correct_zh 時，括號內的原文不擋、不產 finding
                # （二選一取「不產 finding」，避免紀錄噪音）。
                if entry.get("correct_zh") and entry["correct_zh"] in value:
                    continue
                findings.append({
                    "type": "FACT_TERM", "field": field,
                    "detail": f"譯名未譯：中文欄位出現原文 {hit_term}，應改「{entry['correct_zh']}」",
                    "blocking": True, "verdict": "conflict",
                })

    # 2) 數字／日期比對（三態判定見 _date_verdict／_number_verdict）
    source_numbers = extract_numbers(source_text, source_side=True)
    source_dates = [n["date"] for n in source_numbers
                    if n.get("kind") == "date"]
    for scope, text in (("zh", zh_text), ("en", en_text)):
        for num in extract_numbers(text):
            if num.get("kind") == "date":
                if _date_matches(num["date"], source_dates):
                    continue
                verdict = _date_verdict(num["date"], source_dates)
                if verdict == "conflict":
                    findings.append({
                        "type": "FACT_NUMBER", "field": scope,
                        "detail": f"日期對不上：草稿「{num['raw']}」在來源找不到相同日期",
                        "blocking": True, "verdict": "conflict",
                    })
                else:
                    findings.append({
                        "type": "FACT_NUMBER", "field": scope,
                        "detail": f"日期無法確認：草稿「{num['raw']}」在來源無可比對的日期證據（隔離待複核）",
                        "blocking": False, "verdict": "unverifiable",
                        "quarantine": True,
                    })
                continue
            if _number_matches(num, source_numbers):
                continue
            verdict = _number_verdict(num, source_numbers)
            material = bool(num["scaled"] or num["value"] >= 1000)
            if verdict == "conflict":
                findings.append({
                    "type": "FACT_NUMBER", "field": scope,
                    "detail": f"數字對不上：草稿「{num['raw']}」（正規化 {num['value']:g}）在來源找不到對應",
                    "blocking": material, "verdict": "conflict",
                })
            else:
                finding = {
                    "type": "FACT_NUMBER", "field": scope,
                    "detail": f"數字無法確認：草稿「{num['raw']}」（正規化 {num['value']:g}）在來源找不到可比對證據（隔離待複核）",
                    "blocking": False, "verdict": "unverifiable",
                }
                if material:
                    finding["quarantine"] = True
                findings.append(finding)

    # 3) 完成狀態（B7：只記錄不擋——文章級 will＋已完成會誤傷
    # 同篇不同階段的合法稿；明確衝突直擋只保留給譯名與數字）
    source_unrealized = any(
        re.search(p, source_text, re.IGNORECASE)
        for p in _UNREALIZED_MARKERS)
    if source_unrealized:
        zh_hit = next((m for m in _COMPLETION_MARKERS_ZH if m in zh_text),
                      None)
        if zh_hit:
            findings.append({
                "type": "FACT_STATE", "field": "zh",
                "detail": f"完成狀態疑慮（僅記錄）：來源是未然語氣（計畫／預定／will…），草稿寫成「{zh_hit}」",
                "blocking": False,
            })
        en_hit = next(
            (p for p in _COMPLETION_MARKERS_EN
             if re.search(p, en_text, re.IGNORECASE)),
            None)
        if en_hit:
            findings.append({
                "type": "FACT_STATE", "field": "en",
                "detail": "完成狀態疑慮（僅記錄）：來源是未然語氣，英文草稿寫成已完成",
                "blocking": False,
            })
    return findings
