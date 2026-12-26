# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import unittest

from core.resource_budgeter import ResourceBudgeter
from schemas.runtime_state_schema import RuntimeStateId


def profile(tier: str = "HIGH", **overrides):
    data = {
        "profile_version": "test",
        "generated_at": "2026-07-11T00:00:00+00:00",
        "operating_system": "Windows",
        "operating_system_version": "test",
        "architecture": "x86_64",
        "platform_details": "test",
        "total_ram_gb": 32.0,
        "dedicated_gpu_present": True,
        "dedicated_vram_gb": 8.0,
        "capability_tier": tier,
    }
    data.update(overrides)
    return data


def runtime_state(primary: str, active: list[str] | None = None):
    return {
        "primary_state": primary,
        "active_states": active or [primary],
        "confidence": 0.9,
        "reasons": [f"test {primary}"],
        "timestamp": "2026-07-11T00:00:00+00:00",
    }


def foreground(category: str):
    return {
        "timestamp": "2026-07-11T00:00:00+00:00",
        "process_name": "test.exe",
        "pid": 1,
        "window_title": "Test Window",
        "category": category,
        "confidence": 0.95,
    }


class ResourceBudgeterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.budgeter = ResourceBudgeter()

    def budget(self, tier="HIGH", state=RuntimeStateId.NORMAL.value, **kwargs):
        return self.budgeter.calculate(
            profile(tier),
            runtime_state(state),
            timestamp="2026-07-11T00:00:00+00:00",
            **kwargs,
        )

    def test_budget_changes_by_hardware_tier(self):
        low = self.budget(tier="LOW")
        high = self.budget(tier="HIGH")

        self.assertLess(low.cpu.assistant_max_percent, high.cpu.assistant_max_percent)
        self.assertLess(low.ram.assistant_max_mb, high.ram.assistant_max_mb)
        self.assertLess(low.workers.max_concurrent, high.workers.max_concurrent)
        self.assertLess(low.browser.max_tabs, high.browser.max_tabs)

    def test_budget_changes_by_runtime_state(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        busy = self.budget(state=RuntimeStateId.BUSY.value)

        self.assertLess(busy.cpu.assistant_max_percent, normal.cpu.assistant_max_percent)
        self.assertLessEqual(busy.heavy_tasks.max_heavy_tasks, normal.heavy_tasks.max_heavy_tasks)
        self.assertLessEqual(busy.reevaluate_after_seconds, normal.reevaluate_after_seconds)

    def test_gaming_produces_stricter_limits(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        gaming = self.budgeter.calculate(
            profile("HIGH"),
            runtime_state(RuntimeStateId.NORMAL.value),
            foreground_activity=foreground("GAME"),
            timestamp="2026-07-11T00:00:00+00:00",
        )

        self.assertLess(gaming.browser.max_tabs, normal.browser.max_tabs)
        self.assertEqual(1, gaming.heavy_tasks.max_heavy_tasks)
        self.assertEqual("LOW", gaming.vision.quality_limit.value)
        self.assertEqual("SMALL", gaming.models.maximum_model_tier.value)
        self.assertFalse(gaming.background.allow_background_tasks)

    def test_memory_pressure_reserves_more_ram(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        pressure = self.budget(
            state=RuntimeStateId.MEMORY_PRESSURE.value,
            user_application_usage={"ram_mb": 12000},
        )

        self.assertLess(pressure.ram.assistant_max_mb, normal.ram.assistant_max_mb)
        self.assertGreater(pressure.ram.required_free_mb, normal.ram.required_free_mb)

    def test_critical_mode_is_highly_conservative(self):
        critical = self.budget(tier="WORKSTATION", state=RuntimeStateId.CRITICAL.value)

        self.assertLessEqual(critical.cpu.assistant_max_percent, 10)
        self.assertEqual(1, critical.workers.max_concurrent)
        self.assertEqual(1, critical.heavy_tasks.max_heavy_tasks)
        self.assertEqual(1, critical.browser.max_tabs)
        self.assertEqual("MINIMAL", critical.vision.quality_limit.value)
        self.assertFalse(critical.background.allow_background_tasks)

    def test_safety_reserves_are_always_present_and_finite(self):
        for tier in ("MINIMUM", "LOW", "BALANCED", "HIGH", "WORKSTATION"):
            with self.subTest(tier=tier):
                budget = self.budget(tier=tier)

                self.assertGreater(budget.safety.cpu_margin, 0)
                self.assertGreater(budget.safety.ram_margin, 0)
                self.assertGreater(budget.safety.vram_margin, 0)
                self.assertGreater(budget.ram.required_free_mb, 0)
                self.assertGreater(budget.vram.required_free_mb, 0)
                self.assertGreater(budget.cpu.assistant_max_percent, 0)
                self.assertLessEqual(budget.cpu.assistant_max_percent, 100)

    def test_user_policy_only_tightens_budget(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        policy = self.budget(
            state=RuntimeStateId.NORMAL.value,
            user_policy={
                "max_cpu_percent": 20,
                "max_workers": 2,
                "maximum_model_tier": "SMALL",
                "allow_background_tasks": False,
            },
        )

        self.assertLess(policy.cpu.assistant_max_percent, normal.cpu.assistant_max_percent)
        self.assertEqual(2, policy.workers.max_concurrent)
        self.assertEqual("SMALL", policy.models.maximum_model_tier.value)
        self.assertFalse(policy.background.allow_background_tasks)

    def test_current_assistant_usage_tightens_budget(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        pressured = self.budget(
            state=RuntimeStateId.NORMAL.value,
            assistant_usage={
                "cpu_percent": 40.0,
                "ram_mb": 5200,
                "vram_mb": 2600,
                "worker_count": 4,
                "heavy_task_count": 2,
                "browser_tabs": 7,
            },
        )

        self.assertLess(pressured.cpu.assistant_max_percent, normal.cpu.assistant_max_percent)
        self.assertLess(pressured.ram.assistant_max_mb, normal.ram.assistant_max_mb)
        self.assertLess(pressured.vram.assistant_max_mb, normal.vram.assistant_max_mb)
        self.assertLess(pressured.workers.max_concurrent, normal.workers.max_concurrent)
        self.assertTrue(any("assistant CPU usage" in reason for reason in pressured.reasons))

    def test_active_pressure_states_compose_conservatively(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        pressure = self.budgeter.calculate(
            profile("HIGH"),
            runtime_state(
                RuntimeStateId.GAMING.value,
                [
                    RuntimeStateId.GAMING.value,
                    RuntimeStateId.MEMORY_PRESSURE.value,
                    RuntimeStateId.GPU_PRESSURE.value,
                ],
            ),
            timestamp="2026-07-11T00:00:00+00:00",
        )

        self.assertLess(pressure.ram.assistant_max_mb, normal.ram.assistant_max_mb)
        self.assertLess(pressure.vram.assistant_max_mb, normal.vram.assistant_max_mb)
        self.assertGreater(pressure.ram.required_free_mb, normal.ram.required_free_mb)
        self.assertGreater(pressure.vram.required_free_mb, normal.vram.required_free_mb)
        self.assertEqual("LOW", pressure.vision.quality_limit.value)
        self.assertEqual("SMALL", pressure.models.maximum_model_tier.value)

    def test_no_dedicated_gpu_caps_vram_and_vision(self):
        budget = self.budgeter.calculate(
            profile(
                "HIGH",
                dedicated_gpu_present=False,
                dedicated_vram_gb=None,
            ),
            runtime_state(RuntimeStateId.NORMAL.value),
            timestamp="2026-07-11T00:00:00+00:00",
        )

        self.assertLessEqual(budget.vram.assistant_max_mb, 128)
        self.assertEqual("LOW", budget.vision.quality_limit.value)
        self.assertTrue(any("No dedicated GPU" in reason for reason in budget.reasons))

    def test_user_application_pressure_tightens_cpu_gpu_and_browser_limits(self):
        normal = self.budget(state=RuntimeStateId.NORMAL.value)
        pressured = self.budget(
            state=RuntimeStateId.NORMAL.value,
            user_application_usage={
                "cpu_percent": 80.0,
                "gpu_percent": 85.0,
                "vram_mb": 5000,
                "browser_tab_count": 25,
            },
        )

        self.assertLess(pressured.cpu.assistant_max_percent, normal.cpu.assistant_max_percent)
        self.assertLess(pressured.vram.assistant_max_mb, normal.vram.assistant_max_mb)
        self.assertGreater(pressured.vram.required_free_mb, normal.vram.required_free_mb)
        self.assertLess(pressured.browser.max_tabs, normal.browser.max_tabs)
        self.assertEqual("LOW", pressured.vision.quality_limit.value)

    def test_fixed_inputs_produce_deterministic_budget_id(self):
        first = self.budget(state=RuntimeStateId.NORMAL.value)
        second = self.budget(state=RuntimeStateId.NORMAL.value)

        self.assertEqual(first.resource_budget_id, second.resource_budget_id)
        self.assertEqual(first.to_dict(), second.to_dict())


if __name__ == "__main__":
    unittest.main()
