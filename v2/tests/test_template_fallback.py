import unittest
from transbrief_v2.ai_content import template_fill, generate_zone, ModelPolicy, AIError

class DeadProvider:
    def generate(self, *, model, prompt, timeout): raise AIError("503", status=503)

# 遷移註記（2026-12-26 降級選稿分散修復）：原 fixture 的候選全部來自同一
# 來源 s1 且同標題；分散修復後產生端選稿即遵守每區單一來源 ≤2，
# 該 fixture 只能組出 2 則。改為 7 個來源、7 種分類的分散 fixture，
# 保留「Gemini 全滅仍以降低模板出滿 7 則」的測試本意，斷言強度不變。
_TW_TITLES = [
    "晶片新廠擴產計畫公布",
    "關稅調整影響貿易成本",
    "油價連續調降公告",
    "流感疫情趨緩就醫人數下降",
    "颱風外圍環流帶來降雨",
    "國防部公布安全演習時程",
    "文化節慶活動週末登場",
]
_TW_SUMMARIES = [
    "晶片新廠擴產計畫公布，將帶動供應鏈訂單與就業機會成長。",
    "關稅調整影響貿易成本，出口業者正評估因應方式與時程。",
    "油價連續調降公告，民眾加油成本可望再省一筆支出。",
    "流感疫情趨緩，就醫人數下降，醫療量能逐漸恢復穩定。",
    "颱風外圍環流帶來降雨，山區民眾應留意土石鬆動情形。",
    "國防部公布安全演習時程，呼籲民眾配合相關交通管制。",
    "文化節慶活動週末登場，多場表演與市集同步舉行慶祝。",
]
_EN_TITLES = [
    "New chip plant announced",
    "Tariff talks resume in Geneva",
    "Oil prices fall for third week",
    "Health officials report flu decline",
    "Storm approaches coastal towns",
    "Defence review published today",
    "Culture festival opens downtown",
]
_EN_SUMMARIES = [
    "A new chip plant was announced with more jobs expected.",
    "Tariff talks resumed as trade officials met again.",
    "Oil prices fell again this week, the report said.",
    "Health officials reported a decline in flu cases.",
    "A storm is approaching and residents were told to prepare.",
    "The defence review was published with new details.",
    "A culture festival opened with music and food stalls.",
]

def cand(i, zone):
    if zone == "taiwan":
        title = _TW_TITLES[i % len(_TW_TITLES)]
        summary = _TW_SUMMARIES[i % len(_TW_SUMMARIES)]
    else:
        title = _EN_TITLES[i % len(_EN_TITLES)]
        summary = _EN_SUMMARIES[i % len(_EN_SUMMARIES)]
    return {"candidateId": f"c{i}", "sourceId": f"s{i % 7 + 1}", "sourceIndex": i, "zone": zone,
            "originalTitle": title,
            "originalSummary": summary,
            "originalUrl": f"https://example.gov.tw/news/{i}", "licenseLevel": "green",
            "publishedAt": "2026-12-25T00:00:00+00:00"}

def _src(n):
    return {"schemaVersion": "2.0", "zone": "taiwan", "enabled": True,
            "feedUrl": "https://example.gov.tw/rss", "sourceId": f"s{n}",
            "name": {"zh": f"測試來源{n}", "en": f"Test Source {n}"},
            "license": {"level": "green", "usage": "summary",
                        "verifiedAt": "2026-12-25T00:00:00+08:00", "expiresAt": None,
                        "url": "https://example.gov.tw/license",
                        "attribution": f"測試來源{n}"},
            "allowedHosts": ["example.gov.tw"]}

SRC = {f"s{n}": _src(n) for n in range(1, 8)}

class TemplateFallbackTests(unittest.TestCase):
    def test_fill_standard_format(self):
        ai=template_fill(cand(1,"taiwan"))
        self.assertEqual(ai["impact"]["kind"],"local")
        self.assertTrue(ai["title"]["zh"]); self.assertTrue(ai["summary"]["en"])
    def test_gemini_dead_still_publishes_7(self):
        from datetime import datetime, timezone
        now=datetime(2026,12,25,1,0,tzinfo=timezone.utc)
        pol=ModelPolicy(models=["m1"],max_attempts_per_story=1,backoff_seconds=(0,),sleep=lambda s:None)
        r=generate_zone([cand(i,"taiwan") for i in range(7)],SRC,DeadProvider(),pol,
                        edition_id="2026-12-25-0700",zone="taiwan",now=now)
        self.assertTrue(r.publishable); self.assertEqual(len(r.stories),7)
        self.assertTrue(all(s.get("generationMode")=="template_fallback" for s in r.stories))
if __name__=="__main__": unittest.main()
