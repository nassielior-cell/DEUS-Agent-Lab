# SPDX-License-Identifier: MPL-2.0
import unittest
from demo import (NOW, DynamicPriorityManager, PriorityClass, TaskPriorityInput,
                  ExecutionStrategyEngine, scenario)

class DecisionTests(unittest.TestCase):
    def test_repeatable(self):
        self.assertEqual(scenario().to_json(), scenario().to_json())

    def test_normal(self):
        self.assertEqual(scenario().admission, "RUN_FULL")

    def test_pressure(self):
        p = scenario("CRITICAL")
        self.assertEqual((p.admission, p.scheduler_feedback["decision"], p.quality_profile),
                         ("REJECT_TEMPORARILY", "DO_NOT_RUN", "MINIMAL"))

    def test_thermal(self):
        self.assertEqual(scenario("THERMAL_PRESSURE").scheduler_feedback["decision"], "DO_NOT_RUN")

    def test_permission(self):
        self.assertTrue(scenario().source_decisions["dynamic_priorities"]["permission_required"])

    def test_priority(self):
        self.assertEqual(scenario("MEMORY_PRESSURE").source_decisions["dynamic_priorities"]["numeric_score"],210)

    def test_class_order(self):
        tasks=[TaskPriorityInput(p.value,p,NOW) for p in [PriorityClass.OPTIONAL,PriorityClass.USER_INTERACTIVE]]
        self.assertEqual(DynamicPriorityManager().rank(tasks,now=NOW)[0].task_id,"USER_INTERACTIVE")

    def test_unsupported(self):
        self.assertEqual(scenario(estimated_vram_mb=1000).admission,"REJECT_UNSUPPORTED")

    def test_reduction(self):
        self.assertEqual(scenario("MEMORY_PRESSURE").admission,"RUN_REDUCED")

    def test_visibility(self):
        p=ExecutionStrategyEngine().decide(user_intent="show progress",task_type="desktop",user_requested_demonstration=True)
        self.assertEqual(p.visibility_mode.value,"SHOW_ALL_STEPS")

