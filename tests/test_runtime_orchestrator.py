# SPDX-License-Identifier: MPL-2.0
import unittest
from datetime import datetime, timezone

from core.runtime_orchestrator import RuntimeOrchestrator


class RuntimeOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.orchestrator = RuntimeOrchestrator(history_limit=2, clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.base = dict(runtime_state={"primary_state": "NORMAL"}, resource_budget={"resource_budget_id": "NORMAL"},
                         admission_decision={"decision": "RUN_FULL", "reason": "capacity"},
                         quality_profile={"profile_id": "NORMAL_FULL", "overall_quality_level": "FULL"},
                         modality_decision={"selected_modality": "TEXT_PANEL", "reasons": ["safe"]})

    def test_plan_and_bounded_history(self):
        plans = [self.orchestrator.create_plan(**self.base) for _ in range(3)]
        self.assertEqual(len(self.orchestrator.history()), 2)
        self.assertIs(self.orchestrator.previous_plan, plans[1])
        self.assertIs(self.orchestrator.current_plan, plans[2])

    def test_conflicts_are_resolved(self):
        args = dict(self.base)
        args.update(runtime_state={"primary_state": "CRITICAL"}, admission_decision={"decision": "REJECT_TEMPORARILY", "reason": "pressure"},
                    modality_decision={"selected_modality": "FULL_VOICE", "reasons": ["preference"]}, text_only_mode=True,
                    scheduler_feedback={"decision": "run"}, governor_recommendation={"limits": {"model_tier": "NONE"}},
                    model_lifecycle_recommendation={"action": "LOAD", "selected_model_id": "large"})
        plan = self.orchestrator.create_plan(**args)
        self.assertEqual((plan.quality_profile, plan.communication_mode), ("MINIMAL", "TEXT_PANEL"))
        self.assertEqual(plan.scheduler_feedback["decision"], "DO_NOT_RUN")
        self.assertEqual(plan.model_actions[0]["action"], "NONE")

    def test_shutdown(self):
        self.orchestrator.shutdown()
        with self.assertRaises(RuntimeError): self.orchestrator.create_plan(**self.base)


if __name__ == "__main__": unittest.main()
