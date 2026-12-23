"""TransBrief 台灣/國際分頁 demo：錯開抓取設計（不呼叫 Gemini，僅規劃與預算）。

設計重點（2026-12-24 與使用者討論）：
- 六頁：首頁 / 今日重點 / 台灣 / 國際 / 昨日短片 / 支持；「台灣影響」併入每則下方。
- 台灣 7 則 + 國際 7 則，錯開抓取、同一時間公布，降低同時請求的 503/限流風險。
- 模型 Flash-Lite 優先（免費層每日請求數遠高於 Flash），Flash 只作備援。
"""
from dataclasses import dataclass

EDITIONS = ["07:00", "12:00", "18:00"]  # 台北時間公布
STORIES_PER_SCOPE = 7
SCOPES = ["taiwan", "international"]
# 錯開：公布前 50 分鐘抓台灣、25 分鐘抓國際，整點一起公布
FETCH_OFFSET_MIN = {"taiwan": -50, "international": -25}
# Flash-Lite 優先，Flash 備援（免費層：Lite 約 500 次/天、Flash 約 20 次/天，依帳號而異）
MODEL_PRIORITY = ["gemini-flash-lite", "gemini-flash"]
FREE_DAILY_REQUESTS = {"gemini-flash-lite": 500, "gemini-flash": 20}
REQUESTS_PER_BATCH = 2  # 每批（一個 scope 一版）估計：選題 1 + 寫稿 1


@dataclass
class FetchJob:
    edition: str
    scope: str
    offset_min: int
    stories: int
    model: str


def plan_day() -> list[FetchJob]:
    jobs = []
    for edition in EDITIONS:
        for scope in SCOPES:
            jobs.append(FetchJob(edition, scope, FETCH_OFFSET_MIN[scope],
                                 STORIES_PER_SCOPE, MODEL_PRIORITY[0]))
    return sorted(jobs, key=lambda j: (j.edition, j.offset_min))


def daily_request_estimate(retries: int = 1) -> int:
    """每天請求估計（含每批重試上限）。"""
    batches = len(EDITIONS) * len(SCOPES)
    return batches * REQUESTS_PER_BATCH * (1 + retries)


def fits_free_tier(model: str = MODEL_PRIORITY[0], retries: int = 1) -> bool:
    return daily_request_estimate(retries) <= FREE_DAILY_REQUESTS[model]


if __name__ == "__main__":
    for j in plan_day():
        print(j.edition, j.scope, f"{j.offset_min}min", j.stories, "則", j.model)
    print("每日請求估計（含1次重試）:", daily_request_estimate())
    print("Flash-Lite 免費額度可支撐:", fits_free_tier())
