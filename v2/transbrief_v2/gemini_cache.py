"""Gemini 主動快取（explicit context caching）接線：純優化、永遠有退路。

背景（2026-12-27，驗證版先行試作；新手版未動）：
- ai_content.build_prompt ＝ PROMPT_INSTRUCTIONS（固定編輯規則，跨呼叫
  不變）＋單則候選 payload（每則不同）。固定部分理論上可存進 Gemini
  cachedContents，呼叫時只送 payload，固定部分吃快取折扣價。
- 官方門檻（先量測再實作的結論）：主動快取有最低 token 數、依模型
  不同。官方文件（ai.google.dev/gemini-api/docs/caching，2026-12-27 查）
  只寫「minimum input token count varies by model」；gemini-2.5-flash-lite
  的實際強制值是 2,048 tokens——出自 API 400 回應原文
  「min_total_token_count=2048」，Google 官方開發者論壇 2026-08 貼文引述
  （discuss.ai.google.dev/t/context-caching-docs-list-wrong-minimum-token-
  count-for-gemini-2-5-flash-flash-lite-missing-entirely/178942）。
  本模組保守採 2,048，未知模型預設 4,096（官方 implicit 表中
  Gemini 3 Flash 家族的下限）。
- 實測：PROMPT_INSTRUCTIONS 共 493 字，estimate_tokens 估算約 299
  tokens（估算方式見該函式）；就算用最寬鬆上界（每字元 1 token）
  也只有 493，離 2,048 門檻有四倍差距，估算誤差不影響結論 → 目前
  「未達門檻不啟用」，管線走現行完整 prompt 路徑，快取功能備好待命。
  未來固定指令變長超過門檻、或官方下修門檻，prepare_cache 會自動
  改為嘗試建立快取，不必再改程式。
- 退路（任何一項成立都退回現行完整 prompt、照常出刊，只記原因）：
  未達門檻／模型不支援主動快取／建立失敗或回應無 name／呼叫時快取
  被拒（400/403/404：過期、不存在、模型不符）→ 該次呼叫立即改送
  完整 prompt，且本次 run 後續呼叫不再嘗試快取。
- 生命週期：每版 run 開始才建立，TTL 3,600 秒（官方：TTL 無上下限、
  預設 1 小時；docs/caching 同頁），涵蓋一版兩區呼叫與重試即足夠；
  run 結束不刪除、不續期，讓它自然過期，不跨版長存、不累積保管費。
- 費用（官方價目 ai.google.dev/gemini-api/docs/pricing，2026-12-27 查，
  gemini-2.5-flash-lite Standard 付費層）：輸入 $0.10／百萬 tokens；
  快取輸入 $0.01／百萬 tokens（原價一折）；保管費 $1.00／百萬 tokens／
  小時。實際數字以正式帳單為準，本模組不做任何預設網路呼叫。
- 金鑰不經本模組：HTTP 由呼叫端（real_trial）注入 post 函式，金鑰只
  在 real_trial 以環境變數讀取；log 只記遮罩後的快取 id。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .ai_content import PROMPT_INSTRUCTIONS

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"  # 須與 real_trial.GEMINI_BASE 一致

CACHE_TTL_SECONDS = 3600
CACHE_DISPLAY_NAME = "transbrief-v2-fixed-instructions"

# 主動快取最低 token 數（出處見模組 docstring）。未知模型採最保守的
# 4,096：寧可不啟用，也不冒被 API 以 too small 拒絕後還誤以為有省到。
MIN_CACHE_TOKENS: dict[str, int] = {
    "gemini-2.5-flash-lite": 2048,
    "gemini-2.5-flash": 2048,
    "gemini-2.5-pro": 4096,
}
DEFAULT_MIN_CACHE_TOKENS = 4096

# 官方文件：主動快取支援 Gemini 3 與 2.5 系列，Gemini 4 不支援
# （Gemini 4 只有 implicit）。清單外（含 latest 別名）一律不啟用——
# 快取建立必須綁定確切模型名，別名無法可靠綁定。
_SUPPORTED_MODEL = re.compile(r"^gemini-(2\.5|3)(\.|-|$)")

# 快取引用被拒的 HTTP 狀態：400 格式/太小、403 權限、404 過期/不存在。
CACHE_REJECT_STATUSES = (400, 403, 404)

# 與 real_trial.CountingTransport 現行請求一致的 generationConfig。
GENERATION_CONFIG = {"responseMimeType": "application/json", "temperature": 0.2}

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def estimate_tokens(text: str) -> int:
    """粗估 token 數（估算方式：CJK 字元 ×1.0，其餘字元 ÷4，進位）。

    依據：Gemini tokenizer 對中文字約 1 token/字；英數與標點約
    4 字元/token。這是離線估算、不是 API 的 countTokens 結果；
    用途只有門檻判定，且目前實測值離門檻有數倍差距，估算誤差
    不影響結論。空字串回 0。
    """
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    rest = len(text) - cjk
    return math.ceil(cjk + rest / 4)


def fixed_prompt_tokens() -> int:
    """固定指令（PROMPT_INSTRUCTIONS）的估算 token 數。"""
    return estimate_tokens(PROMPT_INSTRUCTIONS)


def min_cache_tokens(model: str) -> int:
    return MIN_CACHE_TOKENS.get(model, DEFAULT_MIN_CACHE_TOKENS)


def cache_eligibility(model: str) -> dict[str, Any]:
    """是否可嘗試為此模型建立主動快取。回傳 dict 含判定與原因（白話、
    可直接進 log／summary），不做任何網路呼叫。"""
    fixed = fixed_prompt_tokens()
    minimum = min_cache_tokens(model)
    base = {"model": model, "fixedTokens": fixed, "minTokens": minimum}
    if not _SUPPORTED_MODEL.match(model or ""):
        return {**base, "eligible": False,
                "reason": f"模型 {model} 不在主動快取支援清單（僅 Gemini 2.5／3 系列確切型號），不啟用"}
    if fixed < minimum:
        return {**base, "eligible": False,
                "reason": f"固定指令估算 {fixed} tokens，未達 {model} 主動快取最低門檻 {minimum} tokens，不啟用（走完整 prompt）"}
    return {**base, "eligible": True,
            "reason": f"固定指令估算 {fixed} tokens，已達 {model} 主動快取門檻 {minimum} tokens，嘗試建立快取"}


def mask_cache_name(name: str) -> str:
    """快取 id 遮罩：只留尾 4 碼供追蹤，不印完整 id（金鑰更不會出現）。"""
    if not name:
        return ""
    tail = name.rsplit("/", 1)[-1]
    return f"cachedContents/…{tail[-4:]}" if len(tail) > 4 else "cachedContents/…"


@dataclass
class CacheSetup:
    """一次 run 的快取建立結果。name 為 None＝本次 run 不用快取。"""

    name: str | None
    model: str
    reason: str
    fixed_tokens: int
    min_tokens: int
    masked: str = ""
    fallback_reasons: list[str] = field(default_factory=list)


# post(url, body) -> (status, payload)：由 real_trial 注入（urllib 實作），
# 測試注入 mock。回傳 HTTP 狀態與解析後 JSON；連線層錯誤可直接 raise，
# create_cache 會接住並轉成退路原因。
PostFn = Callable[[str, dict], tuple[int, dict]]


def create_cache(post: PostFn, *, model: str, ttl_seconds: int = CACHE_TTL_SECONDS) -> tuple[str | None, str]:
    """建立快取。成功回 (name, "")；任何失敗回 (None, 原因)，永不 raise。"""
    body = {
        "model": f"models/{model}",
        "displayName": CACHE_DISPLAY_NAME,
        "contents": [{"role": "user", "parts": [{"text": PROMPT_INSTRUCTIONS}]}],
        "ttl": f"{ttl_seconds}s",
    }
    try:
        status, payload = post(f"{GEMINI_BASE}/cachedContents", body)
    except Exception as exc:  # 連線/逾時等：退回完整 prompt，不擋出刊
        return None, f"快取建立連線失敗（{type(exc).__name__}），退回完整 prompt"
    if status != 200:
        return None, f"快取建立被拒（HTTP {status}），退回完整 prompt"
    name = str((payload or {}).get("name") or "")
    if not name:
        return None, "快取建立回應缺少 name，退回完整 prompt"
    return name, ""


def prepare_cache(post: PostFn, model: str) -> CacheSetup:
    """run 開始時的快取準備：先判門檻（未達不發任何請求），再嘗試建立。

    任何情況都不 raise；name 為 None 時呼叫端照現行完整 prompt 路徑走。
    """
    check = cache_eligibility(model)
    if not check["eligible"]:
        return CacheSetup(None, model, check["reason"],
                          check["fixedTokens"], check["minTokens"])
    name, error = create_cache(post, model=model)
    if name is None:
        return CacheSetup(None, model, error,
                          check["fixedTokens"], check["minTokens"])
    return CacheSetup(name, model,
                      f"快取建立成功（{mask_cache_name(name)}，TTL {CACHE_TTL_SECONDS}s）",
                      check["fixedTokens"], check["minTokens"],
                      masked=mask_cache_name(name))


def build_generate_body(prompt: str, *, cache_name: str | None = None,
                        model: str = "", cache_model: str = "") -> tuple[dict, bool]:
    """組 generateContent 請求 body。回 (body, 是否用了快取)。

    用快取的條件全中才用：有快取、呼叫模型與快取綁定模型相同、
    prompt 確實以固定指令開頭（切分正確）。任一不符 → 現行完整
    prompt body（與未改版前逐欄相同），這是內建的第一道退路。
    用快取時 contents 只送 payload（固定指令由 cachedContent 帶入，
    它在模型眼中就是 prompt 前綴，語意與完整 prompt 等價）。
    """
    if (cache_name and model and model == cache_model
            and prompt.startswith(PROMPT_INSTRUCTIONS)):
        body = {
            "cachedContent": cache_name,
            "contents": [{"parts": [{"text": prompt[len(PROMPT_INSTRUCTIONS):]}]}],
            "generationConfig": dict(GENERATION_CONFIG),
        }
        return body, True
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": dict(GENERATION_CONFIG),
    }
    return body, False
