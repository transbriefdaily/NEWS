import unittest
from datetime import datetime, timezone, timedelta
from transbrief_v2.ai_content import generate_zone, ModelPolicy, AIError
from transbrief_v2.real_trial import normalize_edition_id
from tests.test_template_fallback import cand, SRC

TAIPEI = timezone(timedelta(hours=8))

class DeadProvider:
    def generate(self, *, model, prompt, timeout):
        raise AIError("503", status=503)

class NormalizeEditionIdTests(unittest.TestCase):
    def test_valid_unchanged(self):
        self.assertEqual(normalize_edition_id("2026-12-25-1800"), "2026-12-25-1800")

    def test_trial_word_uses_taipei_today_and_slot(self):
        now = datetime(2026, 12, 25, 21, 2, tzinfo=TAIPEI)
        self.assertEqual(normalize_edition_id("trial", now=now), "2026-12-25-1800")

    def test_date_only_keeps_date(self):
        now = datetime(2026, 12, 25, 13, 0, tzinfo=TAIPEI)
        self.assertEqual(normalize_edition_id("2026-12-24", now=now), "2026-12-24-1200")

    def test_bad_slot_fixed(self):
        now = datetime(2026, 12, 25, 8, 0, tzinfo=TAIPEI)
        self.assertEqual(normalize_edition_id("2026-12-25-2100", now=now), "2026-12-25-0700")

    def test_run9_regression_dead_gemini_still_publishes_7(self):
        # run#9: edition_id 不合格式 -> 模板全被 validate_story 擋下 -> 0 則
        now = datetime(2026, 12, 25, 13, 0, tzinfo=timezone.utc)
        eid = normalize_edition_id("trial", now=now)
        pol = ModelPolicy(models=["m1"], max_attempts_per_story=2,
                          backoff_seconds=(0,), sleep=lambda s: None)
        r = generate_zone([cand(i, "taiwan") for i in range(7)], SRC,
                          DeadProvider(), pol, edition_id=eid, zone="taiwan", now=now)
        self.assertTrue(r.publishable)
        self.assertEqual(len(r.stories), 7)
        self.assertTrue(all(s.get("generationMode") == "template_fallback" for s in r.stories))

if __name__ == "__main__":
    unittest.main()
