# SPDX-License-Identifier: MPL-2.0
"""Two proposed scheduler contracts. Keep separate from the passing suites."""
import unittest

from lab_support import Settings, authorized_test_runtime


def step(key, *dependencies, status="pending"):
    return {"step_id": key, "status": status, "dependencies": list(dependencies)}


def preview(**state):
    with authorized_test_runtime(Settings()) as runtime:
        return runtime.scheduler.schedule(state)


class SchedulerQuestions(unittest.TestCase):
    def test_plan_scope(self):
        first = {"plan_id": "one", "steps": [
            step("draft", status="failed"), step("review", "draft")
        ]}
        second = {"plan_id": "two", "steps": [step("draft", status="completed")]}
        self.assertIsNone(preview(plans=[first])["next_step"])
        self.assertIsNone(preview(plans=[second, first])["next_step"])
        selected = preview(plans=[first, second])["next_step"]
        self.assertIsNone(selected and (selected["plan_id"], selected["step_id"]))

    def test_cycle(self):
        result = preview(steps=[step("a", "b"), step("b", "a")])
        self.assertIsNone(result["next_step"])
        self.assertEqual({s["step_id"] for s in result["blocked_steps"]}, {"a", "b"})


if __name__ == "__main__":
    unittest.main()
