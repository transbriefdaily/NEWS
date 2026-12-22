"""模板腳本 205-250 字驗證（離線，不呼叫任何外部 API）。

estimated_seconds 僅為以每秒約 4.5 字估算的字數估算值，
不是實際 Edge TTS 音訊時長；實際時長須待第二階段配音後量測。
"""
from datetime import datetime
import re
from urllib.parse import urlparse

MIN_CHARS = 205
MAX_CHARS = 250
ENDING = "更多新聞，請看譯界簡報網站。"
_SENT_END = "。！？；\n"
_CLAUSE = "，、；：。！？"


def _zh(v):
    if isinstance(v, dict):
        zh = v.get("zh", "")
        return zh if isinstance(zh, str) else ""
    return v if isinstance(v, str) else ""


def _norm(s):
    # casefold 統一英文大小寫（AI/ai、SS/ß 等），再去標點空白
    return "".join(ch for ch in str(s).casefold() if ch.isalnum())


_TRAILING_PUNCT = "，、；：。！？!?;:,.…· \t\r\n"


def _clean_trailing_punct(s):
    """去除尾端所有標點/空白，避免裁切後出現「。。」「？！。」「，。」"""
    return str(s).rstrip(_TRAILING_PUNCT)


def _ensure_end(s):
    s = s.strip()
    if not s:
        return s
    if s[-1] in "。！？":
        # 已有句末標點：清理其前重複標點，只保留最後一個句末標點
        end = s[-1]
        return _clean_trailing_punct(s) + end
    # 尾端為逗號/分號等子句標點或無標點：統一改為單一句號
    return _clean_trailing_punct(s) + "。"


def _split_sentences(s):
    out, buf = [], ""
    for ch in str(s).strip():
        buf += ch
        if ch in _SENT_END:
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


_MIN_CONTAIN_LEN = 12  # 部分包含比對的最短長度，避免短詞/常見片語誤刪
_MIN_CONTAIN_RATIO = 0.75  # 較短/較長比例門檻，長句含獨立資訊時不刪


def _is_contained_dup(n, other):
    """逐句部分包含判斷：僅當較短者夠長且覆蓋比例高才視為重複。"""
    if n == other:
        return True
    short, long_ = (n, other) if len(n) <= len(other) else (other, n)
    return (
        len(short) >= _MIN_CONTAIN_LEN
        and len(short) / len(long_) >= _MIN_CONTAIN_RATIO
        and short in long_
    )


def _dedup_body(summary, content):
    """去除內文中與摘要重複的句子（不只 startswith）。

    逐句比較（不使用整篇 summary 串接的 summary_all，避免跨句
    拼接造成誤判）：內文句子與摘要任一句正規化後完全相同，
    或部分包含且較短者 >=12 字、覆蓋比例 >=0.75，才視為重複。
    內文長句僅包含摘要短句/常見片語、其餘為獨立資訊時保留，
    不誤刪。內文自身重複句亦只保留第一次。
    """
    summary_norms = [_norm(s) for s in _split_sentences(summary) if _norm(s)]
    seen, kept = set(), []
    for sent in _split_sentences(content):
        n = _norm(sent)
        if not n or n in seen:
            continue
        if any(_is_contained_dup(n, sn) for sn in summary_norms):
            continue
        seen.add(n)
        kept.append(_ensure_end(sent))
    return kept


def _dedup_summary(summary):
    """摘要內部去重，避免同一句重複播報。

    以正規化（去標點空白）比對：完全相同者只保留第一次；
    部分包含僅在較短者至少 12 個正規化字元、且較短/較長
    比例 >= 0.75 時才視為重複（與 _dedup_body 共用
    _is_contained_dup 門檻），保留資訊較完整的較長句。
    未達門檻的短句即使被長句包含，仍可能具獨立資訊，一律保留，
    不誤刪。內容不同（互不包含）者亦一律保留。
    """
    kept, kept_norms = [], []
    for sent in _split_sentences(summary):
        n = _norm(sent)
        if not n:
            continue
        # 新句不長於既有句且為其重複（含完全相同）：不加入
        if any(len(n) <= len(kn) and _is_contained_dup(n, kn)
               for kn in kept_norms):
            continue
        # 新句較長且包含一或多句既有短句（達門檻）：全部移除，
        # 在第一句位置放入新句，避免多句連續替換後仍留下重複句
        contained = [i for i, kn in enumerate(kept_norms)
                     if len(kn) < len(n) and _is_contained_dup(n, kn)]
        if contained:
            first = contained[0]
            kept[first] = _ensure_end(sent)
            kept_norms[first] = n
            for i in reversed(contained[1:]):
                del kept[i], kept_norms[i]
        else:
            kept.append(_ensure_end(sent))
            kept_norms.append(n)
    return kept


def _validate_date(date):
    if not date or not isinstance(date, str) or "T" not in date:
        raise ValueError("發布日期缺失或非 ISO 8601 日期時間，拒絕產生腳本")
    try:
        parsed = datetime.fromisoformat(date.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("發布日期非有效的 ISO 8601 日期時間，拒絕產生腳本") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("發布日期必須帶時區，拒絕產生腳本")
    if parsed.year < 2000 or parsed.year > 2100:
        raise ValueError("發布日期不合理，拒絕產生腳本")
    return date


def _truncate_clause(sentence, budget):
    """將句子裁切至 budget 字內，優先在子句標點處斷句，保留句號。

    非空結果必以單一句號結尾且不超過 budget；預算不足以同時
    保留內容與句號（budget < 2，或裁切後只剩標點）時回傳空字串。
    先預留 1 字給句號再裁切內容，絕不以切片截掉補上的句號。
    """
    if budget < 2:
        return ""
    # 原句在 budget 內亦統一句號：清理尾端標點（。！？，；等）
    # 再補單一句號，預留 1 字給句號，確保不超過 budget；
    # 純空白/純標點清理後無有效內容，回傳空字串
    source = str(sentence).strip()
    whole = _clean_trailing_punct(source)
    if not whole:
        return ""
    if len(whole) + 1 <= budget:
        return whole + "。"
    # 預留句號的 1 字，內容最多 budget - 1 字；裁切用已 strip 的
    # source，避免前置空白佔用預算或被保留在結果開頭
    prefix = source[: budget - 1]
    cut = max(prefix.rfind(c) for c in _CLAUSE)
    # 子句斷點太靠前會浪費字數導致不足 205 字時，改以字元邊界裁切
    if cut >= max(10, budget // 2):
        prefix = prefix[: cut + 1]
    # 統一清理尾端標點（。！？，、；：等）再補單一句號，
    # 避免「。。」「？！。」「，。」「；。」等重複/錯誤結尾標點
    cleaned = _clean_trailing_punct(prefix)
    if not cleaned:
        return ""
    result = cleaned + "。"
    # cleaned <= budget - 1，故 result <= budget，句號不會被截掉
    assert len(result) <= budget
    return result


def _fit_lines(hook, summary_sents, body_sents, impact):
    """組裝 lines，總長控制在 205-250 字，保留固定結尾。

    超過 250 字時依序加入完整句子，放不下的句子以子句裁切加入，
    lines 與 text 永遠同步（text 即 lines 的串接）。
    """
    tail = ([impact] if impact else []) + [ENDING]
    tail_len = sum(len(x) for x in tail)
    lines = [hook]
    used = len(hook)
    for sent in summary_sents + body_sents:
        room = MAX_CHARS - tail_len - used
        if room <= 0:
            break
        if len(sent) <= room:
            lines.append(sent)
            used += len(sent)
        else:
            piece = _truncate_clause(sent, room)
            if piece:
                lines.append(piece)
                used += len(piece)
            break
    lines.extend(tail)
    return lines


def _validate_url(url):
    if not isinstance(url, str) or not url or url != url.strip() or any(c.isspace() for c in url):
        raise ValueError("URL格式無效")
    try:
        u = urlparse(url)
        port = u.port  # 超出範圍時拋 ValueError
    except ValueError:
        raise ValueError("URL格式無效") from None
    host = u.hostname or ""
    labels = host.split(".")
    # 空白 userinfo（https://@example.com/）username 為空字串，
    # 既有真值判斷抓不到，須直接檢查 netloc 是否含 @；
    # 空白 port（https://example.com:）u.port 為 None，
    # 須檢查 host:port 段冒號後是否為非空數字
    hostport = u.netloc.rsplit("@", 1)[-1]
    blank_port = ":" in hostport and not hostport.rsplit(":", 1)[1].isdigit()
    if (u.scheme not in ("http", "https") or not host or u.username or u.password
            or "@" in u.netloc or blank_port
            or (port is not None and not 1 <= port <= 65535)
            or len(labels) < 2
            or len(host) > 253
            or any(len(x) > 63 for x in labels)
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", x) for x in labels)
            or not re.fullmatch(r"[a-z]{2,}", labels[-1])):
        raise ValueError("URL格式無效")
    return url


def _impact_supported(raw_impact, fields):
    """逐欄位、逐句完整比對：impact 須與單一欄位中某一完整句
    正規化後完全相同，才算有完整事實依據；跨欄位串接或僅部分
    片語包含一律不通過，避免推論冒充原文。"""
    target = _norm(raw_impact)
    if not target:
        return False
    for field in fields:
        for sent in _split_sentences(field):
            if _norm(sent) == target:
                return True
    return False


def make_script(story, taiwan_impact=""):
    if not isinstance(story, dict):
        raise ValueError("來源或事實不足，拒絕產生腳本")
    title = _zh(story.get("title")).strip()
    summary = _zh(story.get("summary")).strip()
    content = _zh(story.get("content")).strip()
    source = story.get("source")
    if not isinstance(source, dict):
        raise ValueError("來源格式無效，拒絕產生腳本")
    for key in ("zh", "name", "url"):
        if key in source and source[key] is not None and not isinstance(source[key], str):
            raise ValueError("來源格式無效，拒絕產生腳本")
    # zh 去除空白後為空才 fallback 至 name，兩者皆 strip
    sname = (source.get("zh") or "").strip() or (source.get("name") or "").strip()
    url = story["url"] if "url" in story else source.get("url", "")
    date = story["publishedAt"] if "publishedAt" in story else story.get("published_at", "")
    story_id = story.get("id")
    if not isinstance(story_id, str) or not story_id.strip():
        raise ValueError("新聞 ID 必須是非空字串，拒絕產生腳本")
    # 純標點/純空白標題 _norm 後無有效文字或數字，一律拒絕；
    # 正常中英文、數字及含標點標題 _norm 後非空，不誤拒
    if not _norm(title) or not summary or not content or not sname:
        raise ValueError("來源或事實不足，拒絕產生腳本")
    _validate_date(date)
    _validate_url(url)

    hook = _ensure_end(title)
    summary_sents = _dedup_summary(summary)
    body_sents = _dedup_body(summary, content)

    # 台灣影響必須能在原文（標題/摘要/內文）找到依據，否則省略不推論
    impact = ""
    raw_impact = taiwan_impact.strip() if isinstance(taiwan_impact, str) else ""
    if raw_impact:
        if _impact_supported(raw_impact, (title, summary, content)):
            candidate = _ensure_end(raw_impact)
            already = _norm(candidate) in _norm(hook + "".join(summary_sents + body_sents))
            if not already:
                impact = candidate

    lines = _fit_lines(hook, summary_sents, body_sents, impact)
    text = "".join(lines)
    if len(text) > MAX_CHARS:
        raise ValueError(f"腳本超過{MAX_CHARS}字({len(text)})且無法合理裁切，拒絕產生")
    if len(text) < MIN_CHARS:
        raise ValueError(f"內容不足{MIN_CHARS}字({len(text)})，拒絕湊字產生")
    return {
        "news_id": story["id"],
        "source_name": sname,
        "source_url": url,
        "published_at": date,
        "lines": lines,
        "text": text,
        "char_count": len(text),
        # 估算值，非實際 TTS 時長
        "estimated_seconds": round(len(text) / 4.5, 1),
        "estimated_seconds_is_estimate": True,
        "estimated_seconds_note": "估算值（字數/4.5字每秒），非實際 Edge TTS 時長",
    }
