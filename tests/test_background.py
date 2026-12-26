# SPDX-License-Identifier: MPL-2.0
"""Regression checks for the reproducible document-review replay."""
import unittest

from background import OUTPUT, STEPS, replay, script


class BackgroundReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = replay()
        cls.cases = cls.result["cases"]

    def test_checked_in_browser_data(self):
        self.assertEqual(OUTPUT.read_text(encoding="utf-8"), script())

    def test_all_six_decisions(self):
        expected = {
            "normal": ("NORMAL", 5, "RUN_FULL"),
            "gaming": ("GAMING", 2, "QUEUE"),
            "memory": ("MEMORY_PRESSURE", 2, "RUN_REDUCED"),
            "thermal": ("THERMAL_PRESSURE", 2, "REJECT_TEMPORARILY"),
            "critical": ("CRITICAL", 1, "REJECT_TEMPORARILY"),
            "recovery": ("NORMAL", 5, "RUN_FULL"),
        }
        self.assertEqual(expected, {
            key: (row["state"], row["workers"], row["admission"])
            for key, row in self.cases.items()
        })

    def test_scheduler_preview_has_no_steps_during_hold(self):
        for key, sample in self.cases.items():
            with self.subTest(key=key):
                self.assertEqual(sample["priority"], "BACKGROUND_TASK")
                admitted = key in ("normal", "memory", "recovery")
                self.assertEqual(sample["order"], list(STEPS) if admitted else [])

    def test_two_stable_samples_before_recovery(self):
        recovery = self.cases["recovery"]
        self.assertEqual(recovery["guard"], "RECOVERY")
        self.assertEqual(recovery["second_guard"], "NORMAL")
        self.assertEqual(recovery["preference"], "SMALL")

    def test_checkpoint_is_reused(self):
        self.assertEqual(self.result["checkpoint"], {
            "steps": 1, "paused": "PAUSED", "resumed": "RUNNING", "same_checkpoint": True,
        })

