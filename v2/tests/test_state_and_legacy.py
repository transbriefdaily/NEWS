import copy
import unittest

from transbrief_v2.legacy import convert_legacy_story
from transbrief_v2.state_machine import InvalidTransition, PublicationLedger, transition
from tests.test_contracts import SOURCES, NOW
from transbrief_v2.contracts import validate_story


class StateMachineTests(unittest.TestCase):
    def test_happy_path_and_retry(self):
        state = "scheduled"
        for target in ["collecting", "selecting", "generating", "validating", "ready", "deploying", "published", "distributing", "completed"]:
            state = transition(state, target)
        self.assertEqual(state, "completed")
        self.assertEqual(transition("generating", "retryable_failed"), "retryable_failed")
        self.assertEqual(transition("retryable_failed", "generating"), "generating")

    def test_illegal_transition_rejected(self):
        with self.assertRaises(InvalidTransition):
            transition("scheduled", "published")
        with self.assertRaises(InvalidTransition):
            transition("failed_keep_previous", "collecting")

    def test_publication_idempotency(self):
        ledger = PublicationLedger()
        record = {"schemaVersion": "2.0", "actionId": "a1", "idempotencyKey": "2026-12-25-0700-facebook",
                  "editionId": "2026-12-25-0700", "channel": "facebook", "status": "pending", "attempt": 1,
                  "startedAt": "2026-12-25T07:20:00+08:00", "completedAt": None, "externalUrl": None, "error": None}
        self.assertEqual(ledger.claim(record)[0], "claimed")
        self.assertEqual(ledger.claim(record)[0], "already_running")
        ledger.complete(record["idempotencyKey"], "https://www.facebook.com/example", "2026-12-25T07:21:00+08:00")
        self.assertEqual(ledger.claim(record)[0], "already_succeeded")

    def test_failed_publication_can_retry_once_claimed(self):
        ledger = PublicationLedger()
        record = {"idempotencyKey": "k", "status": "pending", "attempt": 1}
        ledger.claim(record)
        ledger.fail("k", "temporary", "2026-12-25T07:21:00+08:00")
        outcome, retried = ledger.claim(record)
        self.assertEqual(outcome, "retry_claimed")
        self.assertEqual(retried["attempt"], 2)


class LegacyTests(unittest.TestCase):
    def legacy(self):
        return {
            "id": "2026-12-25-1", "sourceIndex": 5, "sourceId": "tw-gov", "zone": "taiwan",
            "importance": 5,
            "impact": {"kind": "local", "relevant": True,
                       "zh": "影響台灣養豬業者與防疫體系，業者需要配合轉型與聯合稽查。",
                       "en": "Affects pig farmers and biosecurity systems in Taiwan, requiring transition and inspections."},
            "publishedAt": "2026-12-24T00:00:00+08:00",
            "category": {"zh": "能源與物價", "en": "Energy & prices"},
            "title": {"zh": "我國即將全面禁止廚餘養豬", "en": "Taiwan to ban food waste for pigs"},
            "summary": {"zh": "政府宣布自二零二七年起全面禁止廚餘養豬並推動產業轉型。",
                        "en": "The government will ban food waste for pigs from 2027 and support industry transition."},
            "content": {"zh": "政府推動養豬產業轉型、合法飼料供應與跨部會聯合稽查，兼顧防疫與環保去化。",
                        "en": "The government is supporting farm transition, safe feed supply, and joint inspections for biosecurity."},
            "url": "https://tw-gov.example.gov/news/legacy-1",
            "source": {"id": "tw-gov", "name": "農業部", "zh": "農業部", "en": "Ministry of Agriculture",
                       "url": "https://tw-gov.example.gov/news/legacy-1",
                       "publishedAt": "2026-12-24T00:00:00+08:00",
                       "licenseUrl": "https://tw-gov.example.gov/license",
                       "attribution": "資料來源：農業部"},
        }

    def test_sample_conversion_valid_and_input_unchanged(self):
        legacy = self.legacy(); original = copy.deepcopy(legacy)
        story, warnings = convert_legacy_story(
            legacy, edition_id="2026-12-25-0700",
            checked_at="2026-12-25T08:30:00+08:00", source_registry=SOURCES)
        self.assertEqual(legacy, original)
        self.assertEqual(warnings, [])
        self.assertEqual(validate_story(story, sources=SOURCES, now=NOW), [])

    def test_unknown_legacy_source_needs_review(self):
        legacy = self.legacy(); legacy["sourceId"] = "unknown-source"
        story, warnings = convert_legacy_story(
            legacy, edition_id="2026-12-25-0700",
            checked_at="2026-12-25T08:30:00+08:00", source_registry=SOURCES)
        self.assertEqual(story["verification"]["status"], "needs_review")
        self.assertTrue(warnings)
        self.assertTrue(validate_story(story, sources=SOURCES, now=NOW))


if __name__ == "__main__":
    unittest.main()
