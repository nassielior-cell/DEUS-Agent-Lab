# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.runtime_state_analyzer import RuntimeStateAnalyzer, RuntimeStateThresholds
from schemas.runtime_state_schema import RuntimeStateId


MB = 1024 * 1024


def profile(**overrides):
    data = {
        "profile_version": "test",
        "generated_at": "2026-07-11T00:00:00+00:00",
        "operating_system": "Windows",
        "operating_system_version": "test",
        "architecture": "x86_64",
        "platform_details": "test",
        "total_ram_bytes": 32 * 1024 * MB,
        "total_ram_gb": 32.0,
        "available_ram_bytes": 16 * 1024 * MB,
        "available_ram_gb": 16.0,
        "dedicated_gpu_present": True,
        "dedicated_vram_bytes": 8 * 1024 * MB,
        "dedicated_vram_gb": 8.0,
        "thermal_sensor_available": False,
        "gpu_metrics_available": True,
        "vram_metrics_available": True,
        "battery_present": False,
    }
    data.update(overrides)
    return data


def telemetry(
    *,
    cpu=25.0,
    ram_percent=55.0,
    available_ram_mb=8192.0,
    gpu=None,
    vram_percent=None,
    workers=0,
    timestamp="2026-07-11T00:00:00+00:00",
):
    total_vram = 8 * 1024 * MB
    used_vram = None
    free_vram = None
    if vram_percent is not None:
        used_vram = int(total_vram * (float(vram_percent) / 100.0))
        free_vram = total_vram - used_vram
    return {
        "timestamp": timestamp,
        "polling_mode": "NORMAL",
        "polling_interval_seconds": 1.0,
        "running": False,
        "cpu": {"total_percent": cpu, "status": "OK"},
        "ram": {
            "total_bytes": 32 * 1024 * MB,
            "available_bytes": int(available_ram_mb * MB)
            if available_ram_mb is not None
            else None,
            "percent": ram_percent,
            "status": "OK",
        },
        "gpu": {
            "utilization_percent": gpu,
            "memory_total_bytes": total_vram if vram_percent is not None else None,
            "memory_used_bytes": used_vram,
            "memory_free_bytes": free_vram,
            "status": "OK",
        },
        "battery": {"present": False, "status": "UNAVAILABLE"},
        "assistant_runtime": {"worker_count": workers, "status": "OK"},
    }


def foreground(category="SYSTEM", confidence=0.85):
    return {
        "timestamp": "2026-07-11T00:00:00+00:00",
        "process_name": "test.exe",
        "pid": 1,
        "window_title": "Test Window",
        "category": category,
        "fullscreen": category == "GAME",
        "gpu_heavy_hint": category == "GAME",
        "protected_application": False,
        "confidence": confidence,
        "hwnd": "unknown",
        "executable_path": "test.exe",
        "classification_reasons": [f"test {category}"],
    }


def analyzer(**threshold_overrides):
    thresholds = RuntimeStateThresholds(
        state_persistence_seconds=0.0,
        pressure_persistence_seconds=0.0,
        **threshold_overrides,
    )
    return RuntimeStateAnalyzer(thresholds=thresholds)


class RuntimeStateAnalyzerTests(unittest.TestCase):
    def test_idle_telemetry_produces_idle(self):
        state = analyzer().analyze(
            profile(),
            telemetry(cpu=4.0, ram_percent=40.0, available_ram_mb=18000.0, workers=0),
            foreground("SYSTEM"),
        )

        self.assertEqual(RuntimeStateId.IDLE, state.primary_state)
        self.assertIn(RuntimeStateId.IDLE, state.active_states)

    def test_game_with_gpu_pressure_has_visible_reasons(self):
        state = analyzer().analyze(
            profile(),
            telemetry(
                cpu=55.0,
                ram_percent=70.0,
                available_ram_mb=6000.0,
                gpu=91.0,
                vram_percent=92.0,
            ),
            foreground("GAME", confidence=0.96),
        )

        self.assertIn(state.primary_state, {RuntimeStateId.GAMING, RuntimeStateId.CRITICAL})
        if state.primary_state is not RuntimeStateId.CRITICAL:
            self.assertIn(RuntimeStateId.GPU_PRESSURE, state.active_states)
        self.assertTrue(state.reasons)
        self.assertTrue(any("GPU" in reason or "VRAM" in reason for reason in state.reasons))

    def test_low_available_ram_produces_memory_pressure(self):
        state = analyzer().analyze(
            profile(),
            telemetry(cpu=20.0, ram_percent=72.0, available_ram_mb=900.0),
            foreground("BROWSER"),
        )

        self.assertEqual(RuntimeStateId.MEMORY_PRESSURE, state.primary_state)
        self.assertIn(RuntimeStateId.MEMORY_PRESSURE, state.active_states)

    def test_strict_configurable_thresholds_trigger_critical(self):
        thresholds = {
            "critical_cpu_percent": 80.0,
            "critical_ram_percent": 85.0,
            "critical_gpu_percent": 90.0,
            "critical_vram_percent": 90.0,
            "critical_available_ram_mb": 256.0,
            "state_persistence_seconds": 0.0,
            "pressure_persistence_seconds": 0.0,
            "critical_persistence_seconds": 0.0,
        }
        cases = [
            telemetry(cpu=80.0, ram_percent=40.0, available_ram_mb=12000.0),
            telemetry(cpu=20.0, ram_percent=85.0, available_ram_mb=12000.0),
            telemetry(cpu=20.0, ram_percent=40.0, available_ram_mb=12000.0, gpu=90.0),
            telemetry(cpu=20.0, ram_percent=40.0, available_ram_mb=12000.0, vram_percent=90.0),
        ]

        for snapshot in cases:
            with self.subTest(snapshot=snapshot):
                state = RuntimeStateAnalyzer(thresholds=thresholds).analyze(
                    profile(),
                    snapshot,
                    foreground("SYSTEM"),
                )
                self.assertEqual(RuntimeStateId.CRITICAL, state.primary_state)

    def test_development_and_busy_can_coexist(self):
        state = analyzer().analyze(
            profile(),
            telemetry(cpu=82.0, ram_percent=65.0, available_ram_mb=7000.0, workers=4),
            foreground("DEVELOPMENT"),
        )

        self.assertEqual(RuntimeStateId.DEVELOPMENT, state.primary_state)
        self.assertIn(RuntimeStateId.BUSY, state.active_states)

    def test_multiple_pressure_states_can_coexist(self):
        state = analyzer().analyze(
            profile(),
            telemetry(
                cpu=75.0,
                ram_percent=92.0,
                available_ram_mb=700.0,
                gpu=91.0,
                vram_percent=93.0,
            ),
            foreground("GAME"),
        )

        self.assertIn(RuntimeStateId.MEMORY_PRESSURE, state.active_states)
        self.assertIn(RuntimeStateId.GPU_PRESSURE, state.active_states)

    def test_missing_gpu_values_do_not_raise(self):
        state = analyzer().analyze(
            profile(),
            telemetry(cpu=20.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
        )

        self.assertIsNone(state.pressure_metrics.gpu_percent)
        self.assertIsNone(state.pressure_metrics.vram_percent)

    def test_missing_temperature_values_do_not_raise(self):
        state = analyzer().analyze(
            profile(thermal_sensor_available=True),
            telemetry(cpu=20.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
        )

        self.assertTrue(state.pressure_metrics.temperature_available)
        self.assertIsNone(state.pressure_metrics.temperature)

    def test_confidence_is_always_in_range(self):
        samples = [
            telemetry(cpu=4.0, ram_percent=40.0, available_ram_mb=18000.0),
            telemetry(cpu=99.0, ram_percent=98.0, available_ram_mb=128.0, gpu=99.0, vram_percent=99.0),
            telemetry(cpu=None, ram_percent=None, available_ram_mb=None),
        ]

        for snapshot in samples:
            with self.subTest(snapshot=snapshot):
                state = analyzer().analyze(profile(), snapshot, foreground("UNKNOWN", 0.0))
                self.assertGreaterEqual(state.confidence, 0.0)
                self.assertLessEqual(state.confidence, 1.0)

    def test_critical_evaluation_interval_is_shorter_than_idle(self):
        idle = analyzer().analyze(
            profile(),
            telemetry(cpu=3.0, ram_percent=35.0, available_ram_mb=19000.0),
            foreground("SYSTEM"),
        )
        critical = analyzer().analyze(
            profile(),
            telemetry(cpu=99.0, ram_percent=98.0, available_ram_mb=128.0),
            foreground("SYSTEM"),
        )

        self.assertLess(critical.next_evaluation_seconds, idle.next_evaluation_seconds)

    def test_thresholds_load_from_json_path_and_dict(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime_state_thresholds.json"
            path.write_text(
                '{"idle_cpu_percent": 6.0, "state_persistence_seconds": 0.0}',
                encoding="utf-8",
            )
            from_path = RuntimeStateAnalyzer(thresholds_path=path)
            from_dict = RuntimeStateAnalyzer(
                thresholds={"idle_cpu_percent": 7.0, "state_persistence_seconds": 0.0},
                thresholds_path=None,
            )

        self.assertEqual(6.0, from_path.thresholds.idle_cpu_percent)
        self.assertEqual(7.0, from_dict.thresholds.idle_cpu_percent)

    def test_hysteresis_and_stabilization_prevent_oscillation_and_recovery(self):
        thresholds = RuntimeStateThresholds(
            busy_cpu_enter_percent=70.0,
            busy_cpu_exit_percent=55.0,
            state_persistence_seconds=3.0,
            pressure_persistence_seconds=0.0,
            critical_persistence_seconds=0.0,
        )
        subject = RuntimeStateAnalyzer(thresholds=thresholds)
        base = datetime(2026, 7, 11, tzinfo=timezone.utc)

        normal = subject.analyze(
            profile(),
            telemetry(cpu=30.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base,
        )
        transient_busy = subject.analyze(
            profile(),
            telemetry(cpu=90.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=1),
        )
        stable_busy = subject.analyze(
            profile(),
            telemetry(cpu=90.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=4),
        )
        above_exit_busy = subject.analyze(
            profile(),
            telemetry(cpu=60.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=5),
        )
        transient_normal = subject.analyze(
            profile(),
            telemetry(cpu=30.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=6),
        )
        recovered_normal = subject.analyze(
            profile(),
            telemetry(cpu=30.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=9),
        )

        self.assertEqual(RuntimeStateId.NORMAL, normal.primary_state)
        self.assertEqual(RuntimeStateId.NORMAL, transient_busy.primary_state)
        self.assertEqual(RuntimeStateId.BUSY, stable_busy.primary_state)
        self.assertEqual(RuntimeStateId.BUSY, above_exit_busy.primary_state)
        self.assertEqual(RuntimeStateId.BUSY, transient_normal.primary_state)
        self.assertEqual(RuntimeStateId.NORMAL, recovered_normal.primary_state)

    def test_separate_analyzers_do_not_share_stabilization_state(self):
        thresholds = RuntimeStateThresholds(state_persistence_seconds=3.0)
        first = RuntimeStateAnalyzer(thresholds=thresholds)
        second = RuntimeStateAnalyzer(thresholds=thresholds)
        base = datetime(2026, 7, 11, tzinfo=timezone.utc)

        first.analyze(
            profile(),
            telemetry(cpu=30.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base,
        )
        first_result = first.analyze(
            profile(),
            telemetry(cpu=90.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=1),
        )
        second_result = second.analyze(
            profile(),
            telemetry(cpu=90.0, ram_percent=50.0, available_ram_mb=12000.0),
            foreground("SYSTEM"),
            timestamp=base + timedelta(seconds=1),
        )

        self.assertEqual(RuntimeStateId.NORMAL, first_result.primary_state)
        self.assertEqual(RuntimeStateId.BUSY, second_result.primary_state)

    def test_invalid_or_incomplete_optional_metrics_fail_gracefully(self):
        snapshot = telemetry(cpu="bad", ram_percent=None, available_ram_mb=None)
        snapshot["gpu"]["utilization_percent"] = "bad"
        snapshot["gpu"]["memory_total_bytes"] = "bad"
        snapshot["gpu"]["memory_used_bytes"] = "bad"
        snapshot["gpu"]["memory_free_bytes"] = "bad"

        state = analyzer().analyze(profile(), snapshot, foreground("UNKNOWN", 0.0))

        self.assertIn(state.primary_state, set(RuntimeStateId))
        self.assertGreaterEqual(state.confidence, 0.0)
        self.assertLessEqual(state.confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
