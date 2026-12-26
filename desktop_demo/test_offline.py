# SPDX-License-Identifier: MPL-2.0
"""Regression checks for the historical input and policy code. No display required."""
import unittest

if __package__:
    from .offline_session import OfflineSession, MAX_INTERACTION_TEXT
else:
    from offline_session import OfflineSession, MAX_INTERACTION_TEXT


class OfflineChecks(unittest.TestCase):
    def setUp(self):
        self.session = OfflineSession()

    @property
    def message(self):
        return self.session.experience["interaction"]

    @property
    def limits(self):
        return self.session.experience["resource_ceiling"]

    def test_edit_commit_and_cancel(self):
        sample = "Summarize the quarterly brief."
        self.session.update_interaction_partial(sample)
        self.assertEqual(self.message["phase"], "PARTIAL_UNSTABLE")
        self.assertEqual(self.message["unstable_text"], sample)
        self.assertFalse(self.message["semantic_commit"])
        self.assertFalse(self.message["external_effect_committed"])
        self.session.commit_interaction_text(sample)
        self.assertEqual(self.message["phase"], "WAITING_FOR_USER")
        self.assertEqual(self.message["unstable_text"], "")
        self.assertEqual(self.message["stable_text"], sample)
        self.assertTrue(self.message["semantic_commit"])
        self.assertFalse(self.message["external_effect_committed"])
        self.session.cancel_interaction()
        self.assertEqual(self.message["phase"], "CANCELLED_INTERRUPTED")
        self.assertEqual(self.message["stable_text"], "")
        self.assertFalse(self.message["external_effect_committed"])

    def test_invalid_submission_keeps_the_draft(self):
        self.session.update_interaction_partial("draft")
        for bad in ("", "   ", "a" * (MAX_INTERACTION_TEXT + 1)):
            self.assertEqual(self.session.commit_interaction_text(bad), "INTERACTION_TEXT_INVALID")
            self.assertEqual(self.message["unstable_text"], "draft")
            self.assertFalse(self.message["semantic_commit"])

    def test_limit_bounds_and_reset(self):
        self.assertEqual(self.limits["effective_limit_percent"], 65)
        for value in (10, 65, 50):
            self.session.set_user_resource_ceiling(value)
            self.assertEqual(self.limits["effective_limit_percent"], value)
        for bad in (9, 80, float("inf"), float("nan"), True):
            self.session.set_user_resource_ceiling(bad)
            self.assertEqual(self.limits["effective_limit_percent"], 50)
        self.session.set_user_resource_ceiling(None)
        self.assertIsNone(self.limits["configured_limit_percent"])
        self.assertEqual(self.limits["effective_limit_percent"], 65)
        self.assertEqual(self.limits["system_abort_percent"], 70)

    def test_session_does_not_persist(self):
        self.session.commit_interaction_text("demo input")
        self.session.set_user_resource_ceiling(40)
        fresh = OfflineSession().experience
        self.assertEqual(fresh["interaction"]["stable_text"], "")
        self.assertIsNone(fresh["resource_ceiling"]["configured_limit_percent"])


if __name__ == "__main__":
    unittest.main()
