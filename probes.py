# SPDX-License-Identifier: MPL-2.0
"""Open contract questions. Run separately. Failures are intentional evidence."""
import unittest
from demo import scenario

class OpenQuestions(unittest.TestCase):
    def test_queue_conflict(self):
        p = scenario("GAMING")
        self.assertEqual(p.admission, "QUEUE")
        self.assertNotEqual(p.scheduler_feedback["decision"], "RUN")

    def test_critical_precedence(self):
        p = scenario("CRITICAL", model_size="LARGE")
        self.assertEqual(p.admission, "REJECT_TEMPORARILY")

if __name__ == "__main__":
    unittest.main()

