# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.workload_profiler import WorkloadProfiler
from schemas.workload_profile_schema import WorkloadProfile


def profiler(**kwargs) -> WorkloadProfiler:
    return WorkloadProfiler(**kwargs)


def peak(result: dict, key: str):
    return result["expected_peak_usage"][key]


class WorkloadProfilerTests(unittest.TestCase):
    def test_known_default_profile_is_loaded_and_used(self):
        result = profiler().profile({"workload_id": "browser_agent"})

        self.assertTrue(result["success"])
        self.assertEqual("browser_agent", result["workload_profile"]["workload_id"])
        self.assertTrue(any("default_workload_profile:browser_agent" == source for source in result["sources_used"]))

    def test_unknown_workload_receives_conservative_valid_fallback(self):
        result = profiler().profile({"task_type": "future_unknown", "target_agent": "FutureAgent"})

        self.assertGreater(peak(result, "ram_mb"), 0)
        self.assertGreaterEqual(peak(result, "cpu_percent"), 35)
        self.assertIn("internal_conservative_fallback", result["sources_used"])
        WorkloadProfile.from_dict(result["workload_profile"])

    def test_feature_heavy_workload_costs_more_than_light_workload(self):
        light = profiler().profile({"workload_id": "manager_agent"})
        heavy = profiler().profile(
            {
                "workload_id": "vision_agent",
                "target_agents": ["vision_agent", "browser_agent", "code_agent"],
                "step_count": 10,
                "requires_model": True,
                "model_size": "LARGE",
                "uses_vision": True,
                "uses_browser": True,
                "expected_browser_tabs": 6,
            }
        )

        self.assertGreater(peak(heavy, "ram_mb"), peak(light, "ram_mb"))
        self.assertGreater(peak(heavy, "vram_mb"), peak(light, "vram_mb"))
        self.assertIn(heavy["risk"], {"HIGH", "VERY_HIGH"})
        self.assertIn(heavy["suggested_execution_mode"], {"SEQUENTIAL", "LIMITED_CONCURRENCY", "DEFERRED_RECOMMENDED"})

    def test_planner_step_count_increases_estimate(self):
        base = profiler().profile({"workload_id": "planner_agent", "step_count": 0})
        stepped = profiler().profile({"workload_id": "planner_agent", "step_count": 12})

        self.assertGreater(peak(stepped, "ram_mb"), peak(base, "ram_mb"))
        self.assertGreater(peak(stepped, "expected_duration_seconds"), peak(base, "expected_duration_seconds"))

    def test_planner_output_steps_are_derived(self):
        result = profiler().profile(
            {"workload_id": "planner_agent", "planner_output": {"steps": [{"id": 1}, {"id": 2}]}}
        )

        self.assertTrue(any("2 step" in reason for reason in result["reasons"]))

    def test_multiple_agents_increase_estimate_safely(self):
        one = profiler().profile({"workload_id": "manager_agent", "target_agents": ["manager_agent"]})
        many = profiler().profile(
            {"workload_id": "manager_agent", "target_agents": ["manager_agent", "router_agent", "planner_agent"]}
        )

        self.assertGreater(peak(many, "ram_mb"), peak(one, "ram_mb"))
        self.assertLessEqual(peak(many, "ram_mb"), 65536)

    def test_browser_tab_estimate_is_clamped(self):
        result = profiler().profile({"workload_id": "browser_agent", "uses_browser": True, "expected_browser_tabs": 999})

        self.assertTrue(any("clamped" in warning for warning in result["warnings"]))
        self.assertLessEqual(peak(result, "ram_mb"), 65536)

    def test_negative_counts_do_not_create_negative_estimates(self):
        result = profiler().profile({"workload_id": "browser_agent", "step_count": -5, "expected_browser_tabs": -3})

        self.assertGreaterEqual(peak(result, "ram_mb"), 0)
        self.assertGreaterEqual(peak(result, "expected_duration_seconds"), 0)

    def test_local_model_size_affects_ram_and_vram_estimates(self):
        small = profiler().profile({"workload_id": "code_agent", "requires_model": True, "model_size": "SMALL"})
        large = profiler().profile({"workload_id": "code_agent", "requires_model": True, "model_size": "LARGE"})

        self.assertGreater(peak(large, "ram_mb"), peak(small, "ram_mb"))
        self.assertGreater(peak(large, "vram_mb"), peak(small, "vram_mb"))

    def test_vision_affects_gpu_and_vram_estimates(self):
        base = profiler().profile({"workload_id": "manager_agent"})
        vision = profiler().profile({"workload_id": "manager_agent", "uses_vision": True})

        self.assertGreaterEqual(peak(vision, "gpu_percent"), peak(base, "gpu_percent"))
        self.assertGreater(peak(vision, "vram_mb"), peak(base, "vram_mb"))

    def test_historical_metrics_are_used_when_valid_samples_exist(self):
        no_history = profiler().profile({"workload_id": "browser_agent"})
        with_history = profiler().profile(
            {
                "workload_id": "browser_agent",
                "historical_metrics": [
                    {"peak_ram_mb": 1200, "duration_seconds": 400},
                    {"peak_ram_mb": 1300, "duration_seconds": 420},
                    {"peak_ram_mb": 1250, "duration_seconds": 410},
                ],
            }
        )

        self.assertIn("historical_metrics:3", with_history["sources_used"])
        self.assertEqual(3, with_history["historical_metrics"]["valid_samples"])
        self.assertGreater(peak(with_history, "ram_mb"), peak(no_history, "ram_mb"))
        self.assertGreaterEqual(with_history["confidence"], no_history["confidence"])

    def test_malformed_historical_samples_are_ignored_safely(self):
        result = profiler().profile(
            {
                "workload_id": "browser_agent",
                "historical_metrics": ["bad", {"peak_ram_mb": "bad"}, {"peak_ram_mb": 900}],
            }
        )

        self.assertEqual(1, result["historical_metrics"]["valid_samples"])
        self.assertEqual(2, result["historical_metrics"]["invalid_samples"])
        self.assertTrue(any("Ignored" in warning for warning in result["warnings"]))

    def test_single_extreme_historical_outlier_does_not_dominate(self):
        result = profiler().profile(
            {
                "workload_id": "manager_agent",
                "historical_metrics": [{"peak_ram_mb": 999999, "duration_seconds": 999999}],
            }
        )

        self.assertLess(peak(result, "ram_mb"), 1000)
        self.assertLess(peak(result, "expected_duration_seconds"), 2000)

    def test_confidence_remains_in_range(self):
        cases = [
            {},
            {"workload_id": "manager_agent"},
            {"task_type": "unknown", "hardware_tier": "mystery", "step_count": "bad"},
        ]

        for case in cases:
            with self.subTest(case=case):
                result = profiler().profile(case)
                self.assertGreaterEqual(result["confidence"], 0.0)
                self.assertLessEqual(result["confidence"], 1.0)

    def test_unknown_workload_confidence_is_lower_than_exact_known_match(self):
        known = profiler().profile({"workload_id": "manager_agent", "hardware_tier": "HIGH"})
        unknown = profiler().profile({"task_type": "unknown_new_work", "hardware_tier": "HIGH"})

        self.assertLess(unknown["confidence"], known["confidence"])

    def test_hardware_tier_changes_risk_or_mode_not_absolute_cost(self):
        request = {"workload_id": "vision_agent", "uses_vision": True, "requires_model": True, "model_size": "LARGE"}
        low = profiler().profile({**request, "hardware_tier": "MINIMUM"})
        high = profiler().profile({**request, "hardware_tier": "WORKSTATION"})

        self.assertEqual(peak(low, "ram_mb"), peak(high, "ram_mb"))
        self.assertEqual(peak(low, "vram_mb"), peak(high, "vram_mb"))
        self.assertNotEqual((low["risk"], low["suggested_execution_mode"]), (high["risk"], high["suggested_execution_mode"]))

    def test_output_validates_against_existing_schema(self):
        result = profiler().profile({"workload_id": "code_agent", "requires_model": True, "model_size": "MEDIUM"})

        WorkloadProfile.from_dict(result["workload_profile"])

    def test_repeated_calls_with_identical_inputs_are_deterministic(self):
        subject = profiler()
        request = {"workload_id": "browser_agent", "uses_browser": True, "expected_browser_tabs": 3}

        self.assertEqual(subject.profile(request), subject.profile(request))

    def test_missing_default_profile_json_fails_gracefully(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            subject = profiler(default_profiles_path=Path(temp_dir) / "missing.json")
            result = subject.profile({"workload_id": "manager_agent"})

        self.assertTrue(result["success"])
        self.assertTrue(result["warnings"])
        self.assertIn("internal_conservative_fallback", result["sources_used"])

    def test_corrupt_default_profile_json_fails_gracefully(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "profiles.json"
            path.write_text("{not json", encoding="utf-8")
            subject = profiler(default_profiles_path=path)
            result = subject.profile({"workload_id": "manager_agent"})

        self.assertTrue(result["success"])
        self.assertTrue(result["warnings"])
        self.assertIn("internal_conservative_fallback", result["sources_used"])


if __name__ == "__main__":
    unittest.main()
