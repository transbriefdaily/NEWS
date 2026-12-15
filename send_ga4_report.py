#!/usr/bin/env python3
"""Fetch yesterday's GA4 metrics and send a Traditional Chinese email report."""
from __future__ import annotations

import json
import os
import smtplib
import sys
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange,
    Filter,
    FilterExpression,
    Metric,
    RunReportRequest,
)
from google.oauth2 import service_account

TAIPEI = ZoneInfo("Asia/Taipei")
GA_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"GitHub Secret 或變數未設定：{name}")
    return value


def get_credentials():
    raw = required_env("GA4_SERVICE_ACCOUNT_JSON")
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GA4_SERVICE_ACCOUNT_JSON 不是有效的 JSON") from exc
    return service_account.Credentials.from_service_account_info(info, scopes=[GA_SCOPE])


def metric_value(row, index: int) -> int:
    try:
        return int(row.metric_values[index].value or 0)
    except (AttributeError, IndexError, TypeError, ValueError):
        return 0


def run_report(client: BetaAnalyticsDataClient, property_name: str, yesterday: str):
    response = client.run_report(
        RunReportRequest(
            property=property_name,
            date_ranges=[DateRange(start_date=yesterday, end_date=yesterday)],
            metrics=[
                Metric(name="activeUsers"),
                Metric(name="sessions"),
                Metric(name="screenPageViews"),
            ],
        )
    )
    row = response.rows[0] if response.rows else None
    return {
        "active_users": metric_value(row, 0) if row else 0,
        "sessions": metric_value(row, 1) if row else 0,
        "page_views": metric_value(row, 2) if row else 0,
    }


def run_stay_report(client: BetaAnalyticsDataClient, property_name: str, yesterday: str):
    event_filter = FilterExpression(
        filter=Filter(
            field_name="eventName",
            string_filter=Filter.StringFilter(
                match_type=Filter.StringFilter.MatchType.EXACT,
                value="stay_5_seconds",
            ),
        )
    )
    response = client.run_report(
        RunReportRequest(
            property=property_name,
            date_ranges=[DateRange(start_date=yesterday, end_date=yesterday)],
            dimensions=[],
            metrics=[Metric(name="activeUsers"), Metric(name="eventCount")],
            dimension_filter=event_filter,
        )
    )
    row = response.rows[0] if response.rows else None
    return {
        "stay_users": metric_value(row, 0) if row else 0,
        "stay_events": metric_value(row, 1) if row else 0,
    }


def send_email(report_date: str, metrics: dict[str, int]) -> None:
    sender = required_env("SMTP_USERNAME")
    password = required_env("SMTP_APP_PASSWORD")
    recipients = [item.strip() for item in required_env("REPORT_EMAIL_TO").split(",") if item.strip()]
    if not recipients:
        raise RuntimeError("REPORT_EMAIL_TO 沒有有效的收件人")

    subject = f"TransBrief GA4 每日瀏覽報表｜{report_date}"
    body = f"""您好，這是 TransBrief 的 GA4 每日瀏覽報表。

統計日期：{report_date}（台灣時間）

昨日統計：
- 使用者人數：{metrics['active_users']:,}
- 工作階段：{metrics['sessions']:,}
- 瀏覽量：{metrics['page_views']:,}
- 停留超過 5 秒的使用者：{metrics['stay_users']:,}
- stay_5_seconds 事件次數：{metrics['stay_events']:,}

提醒：GA4 報表可能有資料處理延遲；這封信是依照目前 API 可取得的昨日資料產生。

查看完整報表：https://analytics.google.com/
"""
    message = EmailMessage()
    message["From"] = formataddr(("TransBrief GA4", sender))
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.set_content(body)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(sender, password)
        smtp.send_message(message)


def main() -> int:
    try:
        property_id = required_env("GA4_PROPERTY_ID")
        if not property_id.isdigit():
            raise RuntimeError("GA4_PROPERTY_ID 必須是純數字 Property ID，不是 G- Measurement ID")
        # Do not rely on the runner's local timezone; calculate the report date in Taiwan time.
        taipei_today = datetime.now(TAIPEI).date()
        yesterday_date = taipei_today - timedelta(days=1)
        yesterday = yesterday_date.isoformat()
        credentials = get_credentials()
        client = BetaAnalyticsDataClient(credentials=credentials)
        property_name = f"properties/{property_id}"
        metrics = run_report(client, property_name, yesterday)
        metrics.update(run_stay_report(client, property_name, yesterday))
        send_email(yesterday, metrics)
        print(f"PASS: 已寄出 {yesterday} 的GA4報表")
        return 0
    except Exception as exc:  # GitHub Actions should show a safe, actionable error.
        print(f"FAIL: GA4報表寄送失敗：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
