"""階段6：社群、電子報與數據（只產生草稿與紀錄，不正式發布）。

硬規則：
- 網站出刊成功（publicationRecord channel=website, status=succeeded,
  editionId 與版次一致）才可分發；失敗或舊版一律拒絕，不重貼舊版。
- 降級版不自動發社群（初手版 PR #30 明文規定，B7）：版次任一則
  generationMode=template_fallback 即整版視為降級版，社群與電子報
  草稿一律擋下，不靠流程未接充數。
- 同一版次同一頻道只產生一次（冪等鍵查重），重跑回傳既有紀錄。
- FB 網站連結放內文；IG 連結在簡介（內文不放裸連結）。
- GA4 只做報表格式與通知介面，不寄信、不讀真實數據。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

SITE_URL = "https://transbriefdaily.github.io/NEWS/"
BRAND = "譯界簡報 TransBrief"
GA4_PROPERTY_ID = "571155574"
GA4_ACCOUNT = "transbriefdaily@gmail.com"
CHANNELS = ("facebook", "instagram", "substack")
_SLOT_LABEL = {"0700": "早間", "1200": "午間", "1800": "晚間"}


class DistributionBlocked(Exception):
    """網站未成功出刊或版次不符時阻擋分發。"""


def _stories_by_id(bundle: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {s["storyId"]: s for s in bundle.get("stories", [])}


def _ordered(bundle: Mapping[str, Any], zone: str) -> list[Mapping[str, Any]]:
    by_id = _stories_by_id(bundle)
    key = "taiwanStoryIds" if zone == "taiwan" else "internationalStoryIds"
    return [by_id[sid] for sid in bundle["edition"].get(key, []) if sid in by_id]


def edition_is_degraded(bundle: Mapping[str, Any]) -> bool:
    """降級版判定（初手版 PR #30，B7）：任一則故事的 generationMode 為
    template_fallback，整版即降級版。只認 template_fallback；
    stockpile 補版（generationMode=stockpile）不在此禁令內。"""
    return any(s.get("generationMode") == "template_fallback"
               for s in bundle.get("stories", []))


def assert_website_published(bundle: Mapping[str, Any]) -> None:
    edition = bundle.get("edition") or {}
    record = bundle.get("publicationRecord") or {}
    if record.get("channel") != "website" or record.get("status") != "succeeded":
        raise DistributionBlocked("網站尚未成功出刊，不分發、不重貼舊版")
    if record.get("editionId") != edition.get("editionId"):
        raise DistributionBlocked("發布紀錄版次與內容版次不一致（疑似舊版），不分發")
    if (edition.get("validation") or {}).get("status") != "passed":
        raise DistributionBlocked("版次驗證未通過，不分發")
    if edition_is_degraded(bundle):
        raise DistributionBlocked(
            "降級版不自動發社群（初手版 PR #30 明文規定）：本版含降級模板故事，不產生社群/電子報草稿")
    tw, intl = _ordered(bundle, "taiwan"), _ordered(bundle, "international")
    if len(tw) != 7 or len(intl) != 7:
        raise DistributionBlocked(f"版次不完整（台灣{len(tw)}+國際{len(intl)}），不分發")


def _top3(bundle: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    by_id = _stories_by_id(bundle)
    featured = [by_id[sid] for sid in bundle["edition"]["homepage"].get("featuredStoryIds", []) if sid in by_id]
    return featured[:3]


def _date_label(edition: Mapping[str, Any]) -> str:
    date = str(edition.get("editionId", ""))[:10]
    parts = date.split("-")
    label = f"{int(parts[1])}/{int(parts[2])}" if len(parts) == 3 else date
    return f"{label} {_SLOT_LABEL.get(str(edition.get('slot')), '')}重點".strip()


def generate_facebook_post(bundle: Mapping[str, Any]) -> str:
    assert_website_published(bundle)
    lines = [f"【{BRAND}｜{_date_label(bundle['edition'])}】", ""]
    for i, story in enumerate(_top3(bundle), 1):
        impact = (story.get("impact") or {}).get("zh", "").strip()
        lines.append(f"{i}. {story['title']['zh']}" + (f"——{impact}" if impact else ""))
    lines += ["", "每天一分鐘，看懂國際新聞對台灣的影響。完整十四則（台灣區＋國際區）看網站：",
              SITE_URL, "", "你最關心哪一則？留言告訴我們。", "#TransBrief #台灣新聞 #國際新聞"]
    return "\n".join(lines)


def generate_instagram_post(bundle: Mapping[str, Any]) -> str:
    assert_website_published(bundle)
    hook = (bundle["edition"].get("hook") or {}).get("zh", "").strip()
    lines = [hook, "", "本版重點："] + [f"・{s['title']['zh']}" for s in _top3(bundle)]
    lines += ["", "完整內容在網站，連結在簡介。",
              "One minute a day — how international news affects Taiwan.",
              "#TransBrief #台灣 #國際新聞 #每日新聞"]
    return "\n".join(lines)


def generate_substack_post(bundle: Mapping[str, Any]) -> dict[str, str]:
    assert_website_published(bundle)
    edition = bundle["edition"]
    title = f"{BRAND}｜{_date_label(edition)}（台灣7＋國際7）"
    lines = [f"# {title}", "", (edition.get("hook") or {}).get("zh", ""), ""]
    for zone, heading in (("taiwan", "## 台灣區"), ("international", "## 國際區")):
        lines.append(heading)
        for story in _ordered(bundle, zone):
            lines += [f"### {story['title']['zh']}", story["summary"]["zh"]]
            impact = (story.get("impact") or {}).get("zh", "").strip()
            if impact:
                label = "在地影響" if zone == "taiwan" else "台灣影響"
                lines.append(f"**{label}**：{impact}")
            lines.append(f"來源：[{story['source']['name']['zh']}]"
                         f"({story['source']['url']})")
            lines.append("")
    lines += [f"完整內容與語音播放：{SITE_URL}", "",
              "One minute a day — how international news affects Taiwan."]
    return {"title": title, "body": "\n".join(lines)}


_GENERATORS = {"facebook": generate_facebook_post,
               "instagram": generate_instagram_post}


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check_links(text: str, fetcher: Callable[[str], int] | None = None) -> list[str]:
    """連結檢查：格式必為 HTTPS；有 fetcher 時再驗狀態碼（離線測試注入）。"""
    errors = []
    for url in re.findall(r"https?://[^\s)）]+", text):
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            errors.append(f"連結不合法：{url}")
        elif fetcher is not None and fetcher(url) >= 400:
            errors.append(f"連結無法開啟：{url}")
    return errors


class DistributionLedger:
    """發布紀錄與查重：同一版次+頻道只產生一次草稿。"""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}

    def prepare(self, bundle: Mapping[str, Any], channel: str,
                fetcher: Callable[[str], int] | None = None) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise ValueError(f"未知頻道：{channel}")
        assert_website_published(bundle)
        edition_id = bundle["edition"]["editionId"]
        key = f"{edition_id}-{channel}"
        if key in self.records:
            return {**self.records[key], "duplicate": True}
        if channel == "substack":
            draft = generate_substack_post(bundle)
            text = draft["title"] + "\n" + draft["body"]
        else:
            draft = {"body": _GENERATORS[channel](bundle)}
            text = draft["body"]
        link_errors = check_links(text, fetcher)
        record = {"actionId": key, "idempotencyKey": key, "editionId": edition_id,
                  "channel": channel, "status": "draft" if not link_errors else "blocked",
                  "contentHash": content_hash(text), "draft": draft,
                  "linkErrors": link_errors, "duplicate": False}
        self.records[key] = record
        return record


def format_ga4_daily_report(metrics: Mapping[str, Any]) -> str:
    """GA4 日報格式（08:00）。metrics 由外部注入，本模組不讀真實數據。"""
    return "\n".join([
        f"{BRAND} GA4 日報（Property {GA4_PROPERTY_ID}，帳戶 {GA4_ACCOUNT}）",
        f"日期：{metrics.get('date', '—')}",
        f"活躍使用者：{metrics.get('activeUsers', '—')}；新使用者：{metrics.get('newUsers', '—')}",
        f"瀏覽：{metrics.get('views', '—')}；平均參與：{metrics.get('avgEngagement', '—')}",
        f"停留超過5秒：{metrics.get('engagedOver5s', '—')}",
        "熱門頁面：" + "、".join(f"{p['page']} {p['views']}" for p in metrics.get("topPages", [])),
    ])


def format_ga4_weekly_report(metrics: Mapping[str, Any]) -> str:
    """週六週報：GA4 + YouTube/FB/IG（不含抖音）。"""
    lines = [f"{BRAND} 週報（GA4 Property {GA4_PROPERTY_ID}）",
             f"期間：{metrics.get('period', '—')}",
             f"網站瀏覽：{metrics.get('views', '—')}；活躍使用者：{metrics.get('activeUsers', '—')}"]
    for platform in ("youtube", "facebook", "instagram"):
        data = metrics.get(platform) or {}
        lines.append(f"{platform}：訂閱/追蹤 {data.get('followers', '—')}，"
                     f"觀看 {data.get('views', '—')}")
    return "\n".join(lines)


def build_report_or_notify(kind: str, metrics: Mapping[str, Any] | None,
                           notifier: Callable[[str], None]) -> str | None:
    """報表產生失敗時通知，不寄出錯誤報表。"""
    try:
        if not metrics:
            raise ValueError("GA4 數據為空（先確認帳戶 transbriefdaily@gmail.com，再重試）")
        return format_ga4_daily_report(metrics) if kind == "daily" \
            else format_ga4_weekly_report(metrics)
    except Exception as exc:  # noqa: BLE001 - 失敗必須通知
        notifier(f"TransBrief {kind} 報表產生失敗：{exc}")
        return None
