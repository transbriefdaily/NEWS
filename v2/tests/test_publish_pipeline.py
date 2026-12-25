import copy
import hashlib
import hmac
import unittest

from transbrief_v2.publish_pipeline import (
    CollectingNotifier,
    EditionPublisher,
    idempotency_key,
    verify_trigger_signature,
)


def edition(eid="2026-12-26-0700", status="passed", tw=7, intl=7):
    return {
        "editionId": eid,
        "taiwanStoryIds": [f"tw-{i}" for i in range(tw)],
        "internationalStoryIds": [f"intl-{i}" for i in range(intl)],
        "validation": {"status": status, "checkedAt": "2026-12-26T06:30:00+08:00", "errors": []},
    }


def publisher(deploy_ok=True, check_errors=()):
    notifier = CollectingNotifier()
    calls = {"deploy": 0}

    def deployer(ed, base_sha):
        calls["deploy"] += 1
        if not deploy_ok:
            raise RuntimeError("pages deploy failed")
        return "sha-" + ed["editionId"]

    pub = EditionPublisher(
        deployer=deployer,
        checker=lambda ed, sha: list(check_errors),
        notifier=notifier,
    )
    return pub, notifier, calls


class PublishPipelineTests(unittest.TestCase):
    def publish(self, pub, ed=None, base="base1", remote="base1"):
        return pub.publish(ed or edition(), base_sha=base, remote_sha=remote,
                           now="2026-12-26T07:00:00+08:00")

    def test_publish_success_atomic_switch(self):
        pub, notifier, _ = publisher()
        result = self.publish(pub)
        self.assertEqual(result["status"], "published")
        self.assertEqual(pub.current_edition_id, "2026-12-26-0700")
        self.assertEqual(pub.state("2026-12-26-0700"), "published")
        self.assertEqual([e["type"] for e in notifier.events], ["published"])

    def test_duplicate_trigger_publishes_once(self):
        pub, _, calls = publisher()
        self.publish(pub)
        again = self.publish(pub)
        self.assertEqual(again["status"], "already_published")
        self.assertEqual(calls["deploy"], 1)

    def test_deploy_failure_keeps_previous_and_notifies_once(self):
        pub, notifier, _ = publisher()
        self.publish(pub)
        failing, _, _ = publisher(deploy_ok=False)
        failing._current_edition_id = pub.current_edition_id
        result = self.publish(failing, edition("2026-12-26-1200"))
        self.assertEqual(result["status"], "failed_keep_previous")
        self.assertEqual(result["currentEditionId"], "2026-12-26-0700")
        # 同一錯誤重複通知去重
        failing._notifier.notify({"type": "publish_failed", "dedupeKey": "x"})
        failing._notifier.notify({"type": "publish_failed", "dedupeKey": "x"})
        keys = [e.get("dedupeKey") for e in failing._notifier.events]
        self.assertEqual(keys.count("x"), 1)

    def test_check_failure_does_not_switch(self):
        pub, _, _ = publisher(check_errors=["missing source link"])
        result = self.publish(pub)
        self.assertEqual(result["status"], "failed_keep_previous")
        self.assertIsNone(pub.current_edition_id)

    def test_validation_or_count_failure_not_published(self):
        pub, _, calls = publisher()
        self.assertEqual(self.publish(pub, edition(status="failed"))["status"],
                         "failed_keep_previous")
        pub2, _, calls2 = publisher()
        self.assertEqual(self.publish(pub2, edition(tw=8, intl=6))["status"],
                         "failed_keep_previous")
        self.assertEqual(calls["deploy"] + calls2["deploy"], 0)

    def test_base_sha_race_stops(self):
        pub, _, calls = publisher()
        result = self.publish(pub, base="base1", remote="base2")
        self.assertEqual(result["status"], "failed_keep_previous")
        self.assertIn("remote advanced", result["error"])
        self.assertEqual(calls["deploy"], 0)

    def test_retry_after_failure_can_publish(self):
        state = {"fail": True}
        def deployer(ed, base_sha):
            if state["fail"]:
                raise RuntimeError("temporary")
            return "sha-ok"
        pub = EditionPublisher(deployer=deployer, checker=lambda ed, sha: [])
        self.assertEqual(self.publish(pub)["status"], "failed_keep_previous")
        state["fail"] = False
        self.assertEqual(self.publish(pub)["status"], "published")

    def test_rollback_to_previous_snapshot(self):
        pub, notifier, _ = publisher()
        self.publish(pub)
        self.publish(pub, edition("2026-12-26-1200"))
        result = pub.rollback("2026-12-26-0700", now="2026-12-26T12:30:00+08:00")
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual(pub.current_edition_id, "2026-12-26-0700")
        self.assertIn("rollback", [e["type"] for e in notifier.events])

    def test_rollback_unknown_edition_rejected(self):
        pub, _, _ = publisher()
        self.publish(pub)
        result = pub.rollback("2026-12-26-1800", now="2026-12-26T19:00:00+08:00")
        self.assertEqual(result["status"], "rollback_rejected")
        self.assertEqual(pub.current_edition_id, "2026-12-26-0700")

    def test_trigger_signature_and_idempotency_key(self):
        payload = b'{"edition_id":"2026-12-26-0700"}'
        sig = hmac.new(b"secret", payload, hashlib.sha256).hexdigest()
        self.assertTrue(verify_trigger_signature("secret", payload, sig))
        self.assertFalse(verify_trigger_signature("secret", payload, "0" * 64))
        self.assertFalse(verify_trigger_signature("", payload, sig))
        self.assertEqual(idempotency_key("2026-12-26-0700"),
                         "2026-12-26-0700:website:publish")


if __name__ == "__main__":
    unittest.main()
