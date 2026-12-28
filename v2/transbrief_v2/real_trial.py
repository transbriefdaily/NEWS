"""真實環境試跑接線：來源驗證、Gemini 一版、切換演練、三天準備。

只寫 trial-output artifact，不部署、不改正式新聞、不發布社群。
Gemini 金鑰只從環境變數 GEMINI_API_KEY 讀（GitHub Secrets 注入），不輸出。
"""
from __future__ import annotations
import argparse, json, os, re, urllib.error, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from .ai_content import AIError, GeminiProvider, ModelPolicy, generate_zone, zone_cap_errors
from .candidate_pool import build_candidate_pool, fetch_feed, load_sources
from .gemini_cache import CACHE_REJECT_STATUSES, build_generate_body, prepare_cache
from .edition_rules import flatten_history
from .parallel_trial import REQUIRED_CHECKS, expected_slots, switch_rollback_drill

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
# 2026-12-28 自新手版同步（PR #47，merge b6278cc）：與新手版
# BUILTIN_GEMINI_MODELS 完全相同的 Lite-only 5 項與順序。先前同步的
# PR #45 名單含高價模型（gemini-4-hydrogen、gemini-3.8-flash、
# gemini-3.6-flash、gemini-3-flash-preview、gemini-flash-latest），
# 2026-12-28 站主決策（帳單核對）全數剃除——試跑與正式站共用同一把
# 付費金鑰，名單不同步就會從試跑這側燒到錢。2.5-flash-lite 在本專案
# generateContent 回 404（Google 限制 2.5 系列僅供舊用戶），保留在
# 名單最後作休眠後備；第一優先為實測 HTTP 200 的 gemini-3.5-flash-lite。
PREFERRED = ("gemini-3.5-flash-lite","gemini-flash-lite-latest",
 "gemini-3.1-flash-lite-preview","gemini-3.1-flash-lite",
 "gemini-2.5-flash-lite")

_EDITION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-(0700|1200|1800)$")
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")

def normalize_edition_id(raw: str, *, now: datetime | None = None) -> str:
    """版次編號正規化：契約要求 YYYY-MM-DD-0700/1200/1800。

    run#9 教訓：觸發時填了不合格式的 edition_id（如 trial／只有日期），
    validate_story 把每一則（含降級模板）全擋下，58 候選×2 次呼叫全白跑、0 則。
    不合格式時保留輸入中的日期（無日期用台北今天），時段取台北現在時刻
    之前最近的出刊時段（未到 07:00 用 0700），確保模板一定能出刊。
    """
    raw = (raw or "").strip()
    if _EDITION_RE.fullmatch(raw):
        return raw
    taipei = (now or datetime.now(timezone(timedelta(hours=8)))).astimezone(
        timezone(timedelta(hours=8)))
    m = _DATE_RE.search(raw)
    day = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else taipei.date().isoformat()
    slot = "1800" if taipei.hour >= 18 else "1200" if taipei.hour >= 12 else "0700"
    return f"{day}-{slot}"

def _write(out: Path, name: str, data) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def run_sources(out: Path, sources_path: str) -> dict:
    sources = load_sources(sources_path)
    pool = build_candidate_pool(sources, lambda s: fetch_feed(s, timeout=25))
    health = pool["health"]
    summary = {
        "step": "real_sources", "generatedAt": pool["generatedAt"],
        "sourceTotal": len(health),
        "sourceOk": sum(1 for h in health if h["status"]=="ok"),
        "sourceFailed": [ {"sourceId":h["sourceId"],"zone":h["zone"],"error":h.get("error","")} for h in health if h["status"]!="ok"],
        "counts": pool["counts"],
        "passed": pool["counts"]["taiwan"]>=4 and pool["counts"]["international"]>=4,
        "note": "GitHub 環境真實抓取；合格候選台灣與國際各至少4則可出重點版（7則為完整版目標）",
    }
    _write(out, "candidates.json", pool)
    _write(out, "source-health.json", {"summary": summary, "health": health})
    return summary

def discover_models(api_key: str) -> list[str]:
    req = urllib.request.Request(f"{GEMINI_BASE}/models?pageSize=1000",
                                 headers={"x-goog-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = json.loads(r.read().decode("utf-8"))
    except Exception:
        return list(PREFERRED)
    supported=[]
    for item in payload.get("models",[]):
        if "generateContent" not in item.get("supportedGenerationMethods",[]):
            continue
        name=str(item.get("name","")).removeprefix("models/").strip()
        low=name.lower()
        if name and not any(t in low for t in ("embedding","imagen","veo","tts","audio","image","omni","2.5")):
            supported.append(name)
    ordered=[m for m in PREFERRED if m in supported]
    # 後備只加 Lite（2026-12-28 同步 PR #47）：高價 Flash 不得經此路徑回輪替。
    ordered += [m for m in supported if m not in ordered and "flash-lite" in m.lower()]
    return ordered or list(PREFERRED)

def _probe_list_models(api_key: str, version: str) -> list[str]:
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/{version}/models?pageSize=1000",
        headers={"x-goog-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = json.loads(r.read().decode("utf-8"))
    except Exception:
        return []
    names = []
    for item in payload.get("models", []):
        if "generateContent" not in item.get("supportedGenerationMethods", []):
            continue
        name = str(item.get("name", "")).removeprefix("models/").strip()
        if name:
            names.append(name)
    return names

def _probe_call(api_key: str, version: str, model: str) -> int:
    """最小 generateContent 實測：回 HTTP 狀態碼，網路層失敗回 0。"""
    url = (f"https://generativelanguage.googleapis.com/{version}"
           f"/models/{model}:generateContent")
    body = {"contents": [{"parts": [{"text": "OK"}]}],
            "generationConfig": {"maxOutputTokens": 8}}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"x-goog-api-key": api_key,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0

def run_probe(out: Path) -> dict:
    """模型可用狀態探針（2026-12-28 站主批准）：ListModels 列得到 ≠ 呼叫得到
    （Google 官方論壇證實目錄不顯示專案層級資格），且可用狀態會隨 Google 的
    退役／改版／資格調整變動——2026-12-27 晚間探針與 2026-12-28 中午實跑的
    結果正好相反即為實例。逐支以最小呼叫實測 v1beta 與 v1 兩條路徑；
    候選 = PREFERRED ＋ 兩版目錄裡額外的 flash-lite 模型。"""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        summary = {"step": "probe", "passed": False, "error": "未設定 GEMINI_API_KEY"}
        _write(out, "probe.json", summary)
        return summary
    listed: dict[str, list[str]] = {}
    candidates = list(PREFERRED)
    for version in ("v1beta", "v1"):
        names = _probe_list_models(api_key, version)
        listed[version] = names
        for name in names:
            if "flash-lite" in name.lower() and name not in candidates:
                candidates.append(name)
    results = []
    for model in candidates:
        row = {"model": model,
               "v1beta": _probe_call(api_key, "v1beta", model),
               "v1": _probe_call(api_key, "v1", model),
               "listed_v1beta": model in listed.get("v1beta", []),
               "listed_v1": model in listed.get("v1", [])}
        results.append(row)
        print(f"PROBE {model} v1beta={row['v1beta']} v1={row['v1']} "
              f"listed_v1beta={row['listed_v1beta']} listed_v1={row['listed_v1']}")
    working = [r["model"] for r in results if r["v1beta"] == 200 or r["v1"] == 200]
    summary = {"step": "probe", "passed": bool(working),
               "results": results, "working": working}
    _write(out, "probe.json", summary)
    return summary

def _cache_post(api_key: str):
    """主動快取建立用的 post 注入函式：回 (status, payload)，不 raise
    HTTP 狀態（建立失敗要轉成退路原因，不是例外）。金鑰只在這裡以
    header 帶入，不進 body、不進 log。"""
    def post(url: str, body: dict):
        data=json.dumps(body).encode()
        req=urllib.request.Request(url, data=data,
            headers={"Content-Type":"application/json; charset=utf-8","x-goog-api-key":api_key})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8"))
            except Exception:
                return e.code, {}
    return post

class CountingTransport:
    """Gemini 真實 transport。post_json 可注入（離線測試用 mock）。

    主動快取（gemini_cache）：cache_name 有值且呼叫模型與快取綁定模型
    相同時，改送快取引用＋payload；快取被拒（400/403/404）→ 記退路、
    本次 run 停用快取、同一呼叫立即改送完整 prompt。無快取時請求
    body 與未改版前逐欄相同。
    """
    def __init__(self, api_key: str, *, cache_name: str | None = None,
                 cache_model: str = "", post_json=None):
        self.api_key=api_key; self.calls=0; self.status_counts={}
        self.cache_name=cache_name; self.cache_model=cache_model
        self.cache_hits=0; self.cache_fallbacks=0; self.cache_fallback_reasons=[]
        self._post_json=post_json or self._post_json_urllib
    def _post_json_urllib(self, url: str, body: dict, timeout: float) -> dict:
        data=json.dumps(body).encode()
        req=urllib.request.Request(url, data=data,
            headers={"Content-Type":"application/json; charset=utf-8","x-goog-api-key":self.api_key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            self.status_counts[str(e.code)]=self.status_counts.get(str(e.code),0)+1
            raise AIError(f"Gemini HTTP {e.code}", status=e.code) from e
        except Exception as e:
            raise AIError(f"Gemini 連線失敗：{e}", status=None) from e
    def __call__(self, *, model: str, prompt: str, timeout: float) -> str:
        self.calls+=1
        url=f"{GEMINI_BASE}/models/{model}:generateContent"
        body, used_cache=build_generate_body(prompt, cache_name=self.cache_name,
                                             model=model, cache_model=self.cache_model)
        try:
            payload=self._post_json(url, body, timeout)
        except AIError as e:
            if not (used_cache and e.status in CACHE_REJECT_STATUSES):
                raise
            # 快取被拒（過期/不存在/模型不符）：退回完整 prompt，本次
            # run 後續呼叫不再嘗試快取；這次呼叫本身照常完成。
            self.cache_fallbacks+=1
            self.cache_fallback_reasons.append(
                f"快取引用被拒（HTTP {e.status}），退回完整 prompt")
            self.cache_name=None
            body, _=build_generate_body(prompt)
            payload=self._post_json(url, body, timeout)
            used_cache=False  # 這次是靠完整 prompt 成功的，不記 cache hit
        if used_cache:
            self.cache_hits+=1
        try:
            text=payload["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            raise AIError("Gemini 回應格式異常", status=None) from e
        return re.sub(r"^```(?:json)?\s*|\s*```$","",text.strip(),flags=re.I|re.M)

def load_history(history_path: str) -> list:
    """讀近 6 版已刊故事供跨版去重（B6）：history 檔可為版次清單
    （每版含 newsList／stories，或 taiwan＋international 分區清單，
    如前幾次試跑寫出的 edition.json 單版 dict）。檔案不存在或格式
    不符回空清單（無歷史可比對，不擋出刊）。"""
    if not history_path:
        return []
    path = Path(history_path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    return flatten_history(data)


def run_gemini(out: Path, sources_path: str, edition_id: str,
               history_path: str = "") -> dict:
    requested_edition_id = edition_id
    edition_id = normalize_edition_id(edition_id)
    api_key=os.environ.get("GEMINI_API_KEY","").strip()
    if not api_key:
        summary={"step":"real_gemini","passed":False,"error":"GEMINI_API_KEY 未設定（需 GitHub Secrets 注入 workflow）"}
        _write(out,"gemini-validation.json",summary); return summary
    src_summary=run_sources(out, sources_path)
    pool=json.loads((out/"candidates.json").read_text(encoding="utf-8"))
    sources=load_sources(sources_path)
    candidates=[p["candidate"] for p in pool["candidates"]]
    models=discover_models(api_key)
    # 主動快取：run 開始嘗試建立（未達門檻/建立失敗自動不啟用，走現行
    # 完整 prompt；見 gemini_cache 模組 docstring）。prepare_cache 不
    # raise，setup.name 為 None 時 transport 行為與未改版前完全相同。
    cache_setup=prepare_cache(_cache_post(api_key), models[0] if models else "")
    transport=CountingTransport(api_key, cache_name=cache_setup.name,
                                cache_model=cache_setup.model if cache_setup.name else "")
    provider=GeminiProvider(transport)
    history=load_history(history_path)
    results={}
    for zone in ("taiwan","international"):
        policy=ModelPolicy(models=models, max_attempts_per_story=2, backoff_seconds=(2.0,))
        zr=generate_zone(candidates, sources, provider, policy,
                         edition_id=edition_id, zone=zone, target=7, time_budget_seconds=240,
                         published_history=history)
        results[zone]={"stories":zr.stories,"failures":zr.failures,"publishable":zr.publishable}
    cap_errors=(zone_cap_errors(results["taiwan"]["stories"])
                + zone_cap_errors(results["international"]["stories"]))
    summary={"step":"real_gemini","editionId":edition_id,
        "requestedEditionId":requested_edition_id,"models":models[:8],
        "calls":transport.calls,"httpStatusCounts":transport.status_counts,
        "cache":{"established":cache_setup.name is not None,
                 "model":cache_setup.model,"reason":cache_setup.reason,
                 "fixedTokens":cache_setup.fixed_tokens,"minTokens":cache_setup.min_tokens,
                 "hits":transport.cache_hits,"fallbacks":transport.cache_fallbacks,
                 "fallbackReasons":transport.cache_fallback_reasons},
        "sourceCounts":src_summary["counts"],
        "historyStories":len(history),
        "taiwanStories":len(results["taiwan"]["stories"]),
        "internationalStories":len(results["international"]["stories"]),
        "degradedStories":sum(1 for z in results.values() for st in z["stories"] if st.get("generationMode")=="template_fallback"),
        "editionSize":("full" if len(results["taiwan"]["stories"])==7 and len(results["international"]["stories"])==7 else "focused"),
        # passed 判定同步站主規則（2026-12-26）：每區每來源 ≤2、每區每
        # 分類 ≤2，任一區超標即不算通過，原因記在 capErrors。
        "capErrors":cap_errors,
        "passed":results["taiwan"]["publishable"] and results["international"]["publishable"]
                 and not cap_errors,
        "note":"真實 Gemini 一版驗證，只產 artifact，不上正式站；Gemini未回應以標準格式模板降級填欄，格式不變"}
    _write(out,"edition.json",{"editionId":edition_id,"taiwan":results["taiwan"]["stories"],
                               "international":results["international"]["stories"]})
    _write(out,"gemini-validation.json",{**summary,
        "taiwanFailures":results["taiwan"]["failures"],
        "internationalFailures":results["international"]["failures"]})
    return summary

def run_drill(out: Path) -> dict:
    drill=switch_rollback_drill()
    summary={"step":"switch_rollback_drill","passed":bool(drill.get("rollbackOk")),
             "formalSwitch":False,"drill":drill,
             "note":"離線演練：切換後檢查失敗能回退舊系統；未正式切換"}
    _write(out,"switch-rollback-drill.json",summary); return summary

def run_prep(out: Path, start: date) -> dict:
    slots=expected_slots(start)
    summary={"step":"three_day_trial_prep","startDate":start.isoformat(),"slots":slots,
        "requiredChecks":list(REQUIRED_CHECKS),"editions":len(slots),
        "rules":["連續三天每天07:00/12:00/18:00共九版","九版九項全過才申請切換批准",
                  "任一失敗修正後重計三天","模擬不計入","切換前等使用者批准"],
        "passed":len(slots)==9}
    _write(out,"three-day-trial-prep.json",summary); return summary

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument("--mode",choices=("sources","gemini","drill","prep","all","probe"),required=True)
    p.add_argument("--edition-id",default="trial")
    p.add_argument("--out",default="trial-output")
    p.add_argument("--sources",default="v2/data/sources.json")
    p.add_argument("--start-date",default="")
    p.add_argument("--history",default="")
    a=p.parse_args(argv); out=Path(a.out)
    start=date.fromisoformat(a.start_date) if a.start_date else datetime.now(timezone(timedelta(hours=8))).date()+timedelta(days=1)
    results=[]
    if a.mode in ("sources","all"): results.append(run_sources(out,a.sources))
    if a.mode in ("gemini","all"): results.append(run_gemini(out,a.sources,a.edition_id,a.history))
    if a.mode in ("drill","all"): results.append(run_drill(out))
    if a.mode in ("prep","all"): results.append(run_prep(out,start))
    if a.mode == "probe": results.append(run_probe(out))
    print(json.dumps(results,ensure_ascii=False,indent=2))
    return 0
if __name__=="__main__":
    raise SystemExit(main())
