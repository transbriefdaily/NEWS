import unittest
from transbrief_v2.ai_content import template_fill, generate_zone, ModelPolicy, AIError

class DeadProvider:
    def generate(self, *, model, prompt, timeout): raise AIError("503", status=503)

def cand(i, zone):
    return {"candidateId": f"c{i}", "sourceId": "s1", "sourceIndex": i, "zone": zone,
            "originalTitle": "行政院公布新措施" if zone=="taiwan" else "UK announces new plan",
            "originalSummary": "行政院公布新措施，民眾可查詢原文了解細節與時程。" if zone=="taiwan" else "The government announced a new plan with details in the report.",
            "originalUrl": "https://example.gov.tw/news/1", "licenseLevel":"green", "publishedAt": "2026-12-25T00:00:00+00:00"}

SRC={"s1":{"schemaVersion":"2.0","zone":"taiwan","enabled":True,"feedUrl":"https://example.gov.tw/rss","sourceId":"s1","name":{"zh":"測試來源","en":"Test Source"},
 "license":{"level":"green","usage":"summary","verifiedAt":"2026-12-25T00:00:00+08:00","expiresAt":None,"url":"https://example.gov.tw/license","attribution":"測試來源"},
 "allowedHosts":["example.gov.tw"]}}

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
