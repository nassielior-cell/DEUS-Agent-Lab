# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.paths import PROJECT_ROOT
from schemas.foreground_activity_schema import (
    ApplicationCategory,
    ForegroundActivitySnapshot,
)
from schemas.hardware_profile_schema import HardwareProfile, PowerSource
from schemas.runtime_state_schema import (
    PressureMetrics,
    RuntimeState,
    RuntimeStateId,
    SafetyMargins,
)
from schemas.telemetry_schema import TelemetrySnapshot


DEFAULT_THRESHOLDS_PATH = PROJECT_ROOT / "config" / "runtime_state_thresholds.json"
MB = 1024 * 1024
PRESSURE_STATES = {
    RuntimeStateId.BATTERY_SAVER,
    RuntimeStateId.MEMORY_PRESSURE,
    RuntimeStateId.GPU_PRESSURE,
    RuntimeStateId.THERMAL_PRESSURE,
    RuntimeStateId.CRITICAL,
}


@dataclass(frozen=True)
class RuntimeStateThresholds:
    idle_cpu_percent: float = 12.0
    idle_ram_percent: float = 65.0
    busy_cpu_enter_percent: float = 70.0
    busy_cpu_exit_percent: float = 55.0
    busy_ram_enter_percent: float = 78.0
    busy_ram_exit_percent: float = 68.0
    busy_assistant_workers: int = 3
    memory_pressure_ram_enter_percent: float = 88.0
    memory_pressure_ram_exit_percent: float = 82.0
    required_free_ram_mb: float = 2048.0
    critical_available_ram_mb: float = 512.0
    gpu_pressure_enter_percent: float = 85.0
    gpu_pressure_exit_percent: float = 72.0
    vram_pressure_enter_percent: float = 88.0
    vram_pressure_exit_percent: float = 80.0
    required_free_vram_mb: float = 1024.0
    critical_gpu_percent: float = 98.0
    critical_vram_percent: float = 97.0
    thermal_pressure_enter_celsius: float = 85.0
    thermal_pressure_exit_celsius: float = 78.0
    critical_temperature_celsius: float = 95.0
    battery_saver_percent: float = 25.0
    critical_battery_percent: float = 7.0
    critical_cpu_percent: float = 98.0
    critical_ram_percent: float = 97.0
    critical_assistant_workers: int = 12
    state_persistence_seconds: float = 3.0
    pressure_persistence_seconds: float = 2.0
    critical_persistence_seconds: float = 0.0
    next_evaluation_seconds: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.next_evaluation_seconds is None:
            object.__setattr__(
                self,
                "next_evaluation_seconds",
                {
                    RuntimeStateId.IDLE.value: 10,
                    RuntimeStateId.NORMAL.value: 5,
                    RuntimeStateId.BUSY.value: 2,
                    RuntimeStateId.GAMING.value: 2,
                    RuntimeStateId.CREATIVE_WORK.value: 2,
                    RuntimeStateId.DEVELOPMENT.value: 2,
                    RuntimeStateId.BATTERY_SAVER.value: 3,
                    RuntimeStateId.MEMORY_PRESSURE.value: 2,
                    RuntimeStateId.GPU_PRESSURE.value: 2,
                    RuntimeStateId.THERMAL_PRESSURE.value: 2,
                    RuntimeStateId.CRITICAL.value: 1,
                },
            )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeStateThresholds":
        known_fields = {field.name for field in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known_fields}
        return cls(**filtered)

    @classmethod
    def from_json_file(cls, path: str | Path) -> "RuntimeStateThresholds":
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("runtime state thresholds JSON must contain an object")
        return cls.from_dict(data)


@dataclass
class _PendingState:
    state: RuntimeStateId
    first_seen: datetime


class RuntimeStateAnalyzer:
    """Pure deterministic analyzer for runtime state snapshots."""

    def __init__(
        self,
        thresholds: RuntimeStateThresholds | dict[str, Any] | None = None,
        *,
        thresholds_path: str | Path | None = DEFAULT_THRESHOLDS_PATH,
    ) -> None:
        self.thresholds = self._resolve_thresholds(thresholds, thresholds_path)
        self._primary_state: RuntimeStateId | None = None
        self._active_states: set[RuntimeStateId] = set()
        self._pending_primary: _PendingState | None = None
        self._pending_active_changes: dict[RuntimeStateId, _PendingState] = {}

    def analyze(
        self,
        hardware_profile: HardwareProfile | dict[str, Any],
        telemetry_snapshot: TelemetrySnapshot | dict[str, Any],
        foreground_activity: ForegroundActivitySnapshot | dict[str, Any],
        *,
        timestamp: datetime | str | None = None,
    ) -> RuntimeState:
        profile = _coerce_profile(hardware_profile)
        telemetry = _coerce_telemetry(telemetry_snapshot)
        foreground = _coerce_foreground(foreground_activity)
        evaluated_at = _coerce_timestamp(timestamp) or _coerce_timestamp(telemetry.timestamp)
        if evaluated_at is None:
            evaluated_at = datetime.now(timezone.utc)

        metrics = self._pressure_metrics(profile, telemetry)
        margins = self._safety_margins(profile, telemetry, metrics)
        raw_active, reasons = self._raw_active_states(profile, telemetry, foreground, metrics, margins)
        raw_primary = self._raw_primary_state(raw_active, foreground, metrics)
        stable_primary = self._stabilize_primary(raw_primary, evaluated_at, reasons)
        stable_active = self._stabilize_active_states(raw_active, stable_primary, evaluated_at, reasons)
        confidence = self._confidence(stable_primary, stable_active, foreground, metrics, margins)

        return RuntimeState(
            primary_state=stable_primary,
            active_states=self._ordered_states(stable_active, stable_primary),
            confidence=confidence,
            reasons=reasons,
            pressure_metrics=metrics,
            safety_margins=margins,
            next_evaluation_seconds=self._next_evaluation_seconds(stable_active, stable_primary),
            timestamp=evaluated_at.isoformat(),
        )

    def reset_stabilization(self) -> None:
        self._primary_state = None
        self._active_states.clear()
        self._pending_primary = None
        self._pending_active_changes.clear()

    def _raw_active_states(
        self,
        profile: HardwareProfile,
        telemetry: TelemetrySnapshot,
        foreground: ForegroundActivitySnapshot,
        metrics: PressureMetrics,
        margins: SafetyMargins,
    ) -> tuple[set[RuntimeStateId], list[str]]:
        states: set[RuntimeStateId] = set()
        reasons: list[str] = []
        thresholds = self.thresholds

        if foreground.category is ApplicationCategory.GAME:
            states.add(RuntimeStateId.GAMING)
            reasons.append("Foreground application classified as GAME.")
        elif foreground.category is ApplicationCategory.CREATIVE:
            states.add(RuntimeStateId.CREATIVE_WORK)
            reasons.append("Foreground application classified as CREATIVE.")
        elif foreground.category is ApplicationCategory.DEVELOPMENT:
            states.add(RuntimeStateId.DEVELOPMENT)
            reasons.append("Foreground application classified as DEVELOPMENT.")

        if self._above_enter_or_still_active(
            RuntimeStateId.MEMORY_PRESSURE,
            metrics.ram_percent,
            thresholds.memory_pressure_ram_enter_percent,
            thresholds.memory_pressure_ram_exit_percent,
        ) or (
            metrics.available_ram_mb is not None
            and metrics.available_ram_mb < self._required_free_ram_mb(profile)
        ):
            states.add(RuntimeStateId.MEMORY_PRESSURE)
            if metrics.ram_percent is not None and metrics.ram_percent >= thresholds.memory_pressure_ram_enter_percent:
                reasons.append("RAM usage above memory pressure threshold.")
            if margins.free_ram_margin_mb is not None and margins.free_ram_margin_mb < 0:
                reasons.append("Available RAM below reserve.")

        if self._above_enter_or_still_active(
            RuntimeStateId.GPU_PRESSURE,
            metrics.gpu_percent,
            thresholds.gpu_pressure_enter_percent,
            thresholds.gpu_pressure_exit_percent,
        ) or self._above_enter_or_still_active(
            RuntimeStateId.GPU_PRESSURE,
            metrics.vram_percent,
            thresholds.vram_pressure_enter_percent,
            thresholds.vram_pressure_exit_percent,
        ) or (margins.free_vram_margin_mb is not None and margins.free_vram_margin_mb < 0):
            states.add(RuntimeStateId.GPU_PRESSURE)
            if metrics.gpu_percent is not None and metrics.gpu_percent >= thresholds.gpu_pressure_enter_percent:
                reasons.append("GPU usage above threshold.")
            if metrics.vram_percent is not None and metrics.vram_percent >= thresholds.vram_pressure_enter_percent:
                reasons.append("VRAM usage above threshold.")
            if margins.free_vram_margin_mb is not None and margins.free_vram_margin_mb < 0:
                reasons.append("Available VRAM below reserve.")

        if metrics.temperature_available and self._above_enter_or_still_active(
            RuntimeStateId.THERMAL_PRESSURE,
            metrics.temperature,
            thresholds.thermal_pressure_enter_celsius,
            thresholds.thermal_pressure_exit_celsius,
        ):
            states.add(RuntimeStateId.THERMAL_PRESSURE)
            reasons.append("Temperature above thermal pressure threshold.")

        if (
            telemetry.battery.present is True
            and telemetry.battery.power_plugged is False
            and telemetry.battery.percent is not None
            and telemetry.battery.percent <= thresholds.battery_saver_percent
        ) or (
            profile.battery_present is True
            and profile.power_source is PowerSource.BATTERY
            and profile.battery_percent is not None
            and profile.battery_percent <= thresholds.battery_saver_percent
        ):
            states.add(RuntimeStateId.BATTERY_SAVER)
            reasons.append("Battery is unplugged and below saver threshold.")

        if self._is_critical(telemetry, metrics):
            states.add(RuntimeStateId.CRITICAL)
            reasons.append("One or more critical pressure thresholds are exceeded.")

        if not states:
            if self._is_idle(metrics, foreground):
                states.add(RuntimeStateId.IDLE)
                reasons.append("CPU and memory usage are low with no heavy foreground classification.")
            elif self._is_busy(metrics):
                states.add(RuntimeStateId.BUSY)
                reasons.append("CPU, memory, or assistant worker count indicates active load.")
            else:
                states.add(RuntimeStateId.NORMAL)
                reasons.append("Telemetry is within normal operating thresholds.")
        elif self._is_busy(metrics):
            states.add(RuntimeStateId.BUSY)
            reasons.append("System load also meets BUSY criteria.")

        return states, reasons

    def _raw_primary_state(
        self,
        states: set[RuntimeStateId],
        foreground: ForegroundActivitySnapshot,
        metrics: PressureMetrics,
    ) -> RuntimeStateId:
        if RuntimeStateId.CRITICAL in states:
            return RuntimeStateId.CRITICAL
        for state in (
            RuntimeStateId.GAMING,
            RuntimeStateId.CREATIVE_WORK,
            RuntimeStateId.DEVELOPMENT,
        ):
            if state in states:
                return state
        for state in (
            RuntimeStateId.THERMAL_PRESSURE,
            RuntimeStateId.MEMORY_PRESSURE,
            RuntimeStateId.GPU_PRESSURE,
            RuntimeStateId.BATTERY_SAVER,
            RuntimeStateId.BUSY,
            RuntimeStateId.IDLE,
            RuntimeStateId.NORMAL,
        ):
            if state in states:
                return state
        return RuntimeStateId.NORMAL

    def _stabilize_primary(
        self,
        candidate: RuntimeStateId,
        timestamp: datetime,
        reasons: list[str],
    ) -> RuntimeStateId:
        if self._primary_state is None:
            self._primary_state = candidate
            self._pending_primary = None
            return candidate
        if candidate == self._primary_state:
            self._pending_primary = None
            return self._primary_state

        persistence = self._persistence_seconds(candidate, primary=True)
        if persistence <= 0:
            self._primary_state = candidate
            self._pending_primary = None
            return candidate

        if self._pending_primary is None or self._pending_primary.state != candidate:
            self._pending_primary = _PendingState(candidate, timestamp)
            reasons.append(
                f"Primary state change to {candidate.value} is pending stabilization."
            )
            return self._primary_state

        elapsed = (timestamp - self._pending_primary.first_seen).total_seconds()
        if elapsed >= persistence:
            self._primary_state = candidate
            self._pending_primary = None
            return candidate

        reasons.append(
            f"Primary state remains {self._primary_state.value} until {candidate.value} persists."
        )
        return self._primary_state

    def _stabilize_active_states(
        self,
        raw_states: set[RuntimeStateId],
        stable_primary: RuntimeStateId,
        timestamp: datetime,
        reasons: list[str],
    ) -> set[RuntimeStateId]:
        if not self._active_states:
            self._active_states = set(raw_states)
            self._active_states.add(stable_primary)
            return set(self._active_states)

        stabilized = set(self._active_states)
        all_states = set(RuntimeStateId)
        for state in all_states:
            should_be_active = state in raw_states or state == stable_primary
            is_active = state in stabilized
            if should_be_active == is_active:
                self._pending_active_changes.pop(state, None)
                continue

            persistence = self._persistence_seconds(state, primary=False)
            if persistence <= 0:
                if should_be_active:
                    stabilized.add(state)
                else:
                    stabilized.discard(state)
                self._pending_active_changes.pop(state, None)
                continue

            pending = self._pending_active_changes.get(state)
            if pending is None:
                self._pending_active_changes[state] = _PendingState(state, timestamp)
                continue
            elapsed = (timestamp - pending.first_seen).total_seconds()
            if elapsed >= persistence:
                if should_be_active:
                    stabilized.add(state)
                else:
                    stabilized.discard(state)
                self._pending_active_changes.pop(state, None)

        stabilized.add(stable_primary)
        self._active_states = stabilized
        if raw_states != stabilized:
            reasons.append("Active state set adjusted by stabilization window.")
        return set(stabilized)

    def _pressure_metrics(
        self,
        profile: HardwareProfile,
        telemetry: TelemetrySnapshot,
    ) -> PressureMetrics:
        gpu_devices = telemetry.gpu_devices or [telemetry.gpu]
        totals = [
            parsed
            for device in gpu_devices
            if (parsed := _non_negative_float_or_none(device.memory_total_bytes))
            is not None
        ]
        used_values = [
            parsed
            for device in gpu_devices
            if (parsed := _non_negative_float_or_none(device.memory_used_bytes))
            is not None
        ]
        utilizations = [
            parsed
            for device in gpu_devices
            if (parsed := _bounded_percent_or_none(device.utilization_percent))
            is not None
        ]
        gpu_total = sum(totals) if totals else None
        gpu_used = sum(used_values) if used_values else None
        return PressureMetrics(
            cpu_percent=_round_or_none(telemetry.cpu.total_percent),
            ram_percent=_round_or_none(telemetry.ram.percent),
            available_ram_mb=_bytes_to_mb(telemetry.ram.available_bytes),
            gpu_percent=_round_or_none(max(utilizations) if utilizations else None),
            vram_percent=_percentage(gpu_used, gpu_total),
            temperature_available=bool(profile.thermal_sensor_available),
            temperature=None,
            assistant_workers=telemetry.assistant_runtime.worker_count,
        )

    def _safety_margins(
        self,
        profile: HardwareProfile,
        telemetry: TelemetrySnapshot,
        metrics: PressureMetrics,
    ) -> SafetyMargins:
        gpu_devices = telemetry.gpu_devices or [telemetry.gpu]
        free_values = [
            parsed
            for device in gpu_devices
            if (parsed := _non_negative_float_or_none(device.memory_free_bytes))
            is not None
        ]
        free_vram_mb = _bytes_to_mb(sum(free_values) if free_values else None)
        return SafetyMargins(
            free_ram_margin_mb=_subtract(metrics.available_ram_mb, self._required_free_ram_mb(profile)),
            free_vram_margin_mb=_subtract(free_vram_mb, self._required_free_vram_mb(profile)),
            cpu_headroom_percent=_subtract(100.0, metrics.cpu_percent),
        )

    def _is_critical(self, telemetry: TelemetrySnapshot, metrics: PressureMetrics) -> bool:
        thresholds = self.thresholds
        battery_critical = (
            telemetry.battery.present is True
            and telemetry.battery.power_plugged is False
            and telemetry.battery.percent is not None
            and telemetry.battery.percent <= thresholds.critical_battery_percent
        )
        return any(
            (
                _at_or_above(metrics.cpu_percent, thresholds.critical_cpu_percent),
                _at_or_above(metrics.ram_percent, thresholds.critical_ram_percent),
                _at_or_below(metrics.available_ram_mb, thresholds.critical_available_ram_mb),
                _at_or_above(metrics.gpu_percent, thresholds.critical_gpu_percent),
                _at_or_above(metrics.vram_percent, thresholds.critical_vram_percent),
                metrics.temperature_available
                and _at_or_above(metrics.temperature, thresholds.critical_temperature_celsius),
                metrics.assistant_workers is not None
                and metrics.assistant_workers >= thresholds.critical_assistant_workers,
                battery_critical,
            )
        )

    def _is_busy(self, metrics: PressureMetrics) -> bool:
        thresholds = self.thresholds
        return any(
            (
                self._above_enter_or_still_active(
                    RuntimeStateId.BUSY,
                    metrics.cpu_percent,
                    thresholds.busy_cpu_enter_percent,
                    thresholds.busy_cpu_exit_percent,
                ),
                self._above_enter_or_still_active(
                    RuntimeStateId.BUSY,
                    metrics.ram_percent,
                    thresholds.busy_ram_enter_percent,
                    thresholds.busy_ram_exit_percent,
                ),
                metrics.assistant_workers is not None
                and metrics.assistant_workers >= thresholds.busy_assistant_workers,
            )
        )

    def _is_idle(
        self,
        metrics: PressureMetrics,
        foreground: ForegroundActivitySnapshot,
    ) -> bool:
        if foreground.category in {
            ApplicationCategory.GAME,
            ApplicationCategory.CREATIVE,
            ApplicationCategory.DEVELOPMENT,
        }:
            return False
        return (
            _at_or_below(metrics.cpu_percent, self.thresholds.idle_cpu_percent)
            and _at_or_below(metrics.ram_percent, self.thresholds.idle_ram_percent)
            and (metrics.assistant_workers is None or metrics.assistant_workers == 0)
        )

    def _above_enter_or_still_active(
        self,
        state: RuntimeStateId,
        value: float | None,
        enter: float,
        exit_value: float,
    ) -> bool:
        if value is None:
            return False
        if state in self._active_states:
            return value >= exit_value
        return value >= enter

    def _confidence(
        self,
        primary: RuntimeStateId,
        active_states: set[RuntimeStateId],
        foreground: ForegroundActivitySnapshot,
        metrics: PressureMetrics,
        margins: SafetyMargins,
    ) -> float:
        known_metrics = sum(
            value is not None
            for value in (
                metrics.cpu_percent,
                metrics.ram_percent,
                metrics.available_ram_mb,
                metrics.gpu_percent,
                metrics.vram_percent,
            )
        )
        metric_base = 0.45 + min(0.25, known_metrics * 0.05)
        if primary in {
            RuntimeStateId.GAMING,
            RuntimeStateId.CREATIVE_WORK,
            RuntimeStateId.DEVELOPMENT,
        }:
            metric_base = max(metric_base, 0.45 + foreground.confidence * 0.45)
        if RuntimeStateId.CRITICAL in active_states:
            metric_base = max(metric_base, 0.9)
        elif active_states & PRESSURE_STATES:
            metric_base = max(metric_base, 0.76)
        elif primary in {RuntimeStateId.IDLE, RuntimeStateId.NORMAL}:
            metric_base = min(metric_base, 0.82)
        if margins.free_ram_margin_mb is not None and margins.free_ram_margin_mb < 0:
            metric_base += 0.05
        if margins.free_vram_margin_mb is not None and margins.free_vram_margin_mb < 0:
            metric_base += 0.05
        return round(max(0.0, min(0.99, metric_base)), 2)

    def _next_evaluation_seconds(
        self,
        active_states: set[RuntimeStateId],
        primary: RuntimeStateId,
    ) -> int:
        intervals = self.thresholds.next_evaluation_seconds or {}
        if RuntimeStateId.CRITICAL in active_states:
            return int(intervals.get(RuntimeStateId.CRITICAL.value, 1))
        pressure_intervals = [
            int(intervals.get(state.value, 2))
            for state in active_states
            if state in PRESSURE_STATES
        ]
        if pressure_intervals:
            return min(pressure_intervals)
        return int(intervals.get(primary.value, 5))

    def _ordered_states(
        self,
        active_states: set[RuntimeStateId],
        primary: RuntimeStateId,
    ) -> list[RuntimeStateId]:
        order = [
            primary,
            RuntimeStateId.CRITICAL,
            RuntimeStateId.GAMING,
            RuntimeStateId.CREATIVE_WORK,
            RuntimeStateId.DEVELOPMENT,
            RuntimeStateId.MEMORY_PRESSURE,
            RuntimeStateId.GPU_PRESSURE,
            RuntimeStateId.THERMAL_PRESSURE,
            RuntimeStateId.BATTERY_SAVER,
            RuntimeStateId.BUSY,
            RuntimeStateId.NORMAL,
            RuntimeStateId.IDLE,
        ]
        result: list[RuntimeStateId] = []
        for state in order:
            if state in active_states and state not in result:
                result.append(state)
        return result

    def _persistence_seconds(self, state: RuntimeStateId, *, primary: bool) -> float:
        if state is RuntimeStateId.CRITICAL:
            return self.thresholds.critical_persistence_seconds
        if primary:
            return self.thresholds.state_persistence_seconds
        return self.thresholds.pressure_persistence_seconds

    def _required_free_ram_mb(self, profile: HardwareProfile) -> float:
        configured = self.thresholds.required_free_ram_mb
        if profile.safe_default_limits is None:
            return configured
        return max(configured, float(profile.safe_default_limits.required_free_ram_mb))

    def _required_free_vram_mb(self, profile: HardwareProfile) -> float:
        configured = self.thresholds.required_free_vram_mb
        if profile.safe_default_limits is None:
            return configured
        return max(configured, float(profile.safe_default_limits.required_free_vram_mb))

    @staticmethod
    def _resolve_thresholds(
        thresholds: RuntimeStateThresholds | dict[str, Any] | None,
        thresholds_path: str | Path | None,
    ) -> RuntimeStateThresholds:
        if isinstance(thresholds, RuntimeStateThresholds):
            return thresholds
        if isinstance(thresholds, dict):
            return RuntimeStateThresholds.from_dict(thresholds)
        if thresholds_path and Path(thresholds_path).exists():
            return RuntimeStateThresholds.from_json_file(thresholds_path)
        return RuntimeStateThresholds()


def _coerce_profile(value: HardwareProfile | dict[str, Any]) -> HardwareProfile:
    return value if isinstance(value, HardwareProfile) else HardwareProfile.from_dict(value)


def _coerce_telemetry(value: TelemetrySnapshot | dict[str, Any]) -> TelemetrySnapshot:
    return value if isinstance(value, TelemetrySnapshot) else TelemetrySnapshot.from_dict(value)


def _coerce_foreground(
    value: ForegroundActivitySnapshot | dict[str, Any],
) -> ForegroundActivitySnapshot:
    return value if isinstance(value, ForegroundActivitySnapshot) else ForegroundActivitySnapshot.from_dict(value)


def _coerce_timestamp(value: datetime | str | None) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        normalized = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _round_or_none(value: Any) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _non_negative_float_or_none(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0.0 else None


def _bounded_percent_or_none(value: Any) -> float | None:
    parsed = _non_negative_float_or_none(value)
    return parsed if parsed is not None and parsed <= 100.0 else None


def _bytes_to_mb(value: int | None) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value) / MB, 2)
    except (TypeError, ValueError):
        return None


def _percentage(used: int | None, total: int | None) -> float | None:
    if used is None or total in (None, 0):
        return None
    try:
        used_float = float(used)
        total_float = float(total)
    except (TypeError, ValueError):
        return None
    if total_float <= 0:
        return None
    return round((used_float / total_float) * 100, 2)


def _subtract(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return round(left - right, 2)


def _at_or_above(value: float | None, threshold: float) -> bool:
    return value is not None and value >= threshold


def _at_or_below(value: float | None, threshold: float) -> bool:
    return value is not None and value <= threshold


def _manual_profile() -> dict[str, Any]:
    return {
        "profile_version": "manual",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "operating_system": "Windows",
        "operating_system_version": "manual",
        "architecture": "x86_64",
        "platform_details": "manual",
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


def _manual_telemetry(
    *,
    cpu: float,
    ram_percent: float,
    available_ram_mb: float,
    gpu: float | None = None,
    vram_percent: float | None = None,
    workers: int = 0,
) -> dict[str, Any]:
    total_vram = 8 * 1024 * MB
    used_vram = int(total_vram * ((vram_percent or 0.0) / 100.0))
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "polling_mode": "NORMAL",
        "polling_interval_seconds": 2.0,
        "running": False,
        "cpu": {"total_percent": cpu, "status": "OK"},
        "ram": {
            "total_bytes": 32 * 1024 * MB,
            "available_bytes": int(available_ram_mb * MB),
            "percent": ram_percent,
            "status": "OK",
        },
        "gpu": {
            "utilization_percent": gpu,
            "memory_total_bytes": total_vram,
            "memory_used_bytes": used_vram,
            "memory_free_bytes": total_vram - used_vram,
            "status": "OK",
        },
        "battery": {"present": False, "status": "UNAVAILABLE"},
        "assistant_runtime": {"worker_count": workers, "status": "OK"},
    }


def _manual_foreground(category: str, confidence: float = 0.9) -> dict[str, Any]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "process_name": "manual.exe",
        "pid": 1,
        "window_title": "Manual Scenario",
        "category": category,
        "fullscreen": category == ApplicationCategory.GAME.value,
        "gpu_heavy_hint": category == ApplicationCategory.GAME.value,
        "protected_application": False,
        "confidence": confidence,
        "hwnd": "unknown",
        "executable_path": "manual.exe",
        "classification_reasons": [f"manual {category} scenario"],
    }


def _print_state(name: str, state: RuntimeState) -> None:
    secondary = [item.value for item in state.active_states if item != state.primary_state]
    print(f"\n{name}")
    print("Runtime State")
    print(f"Primary: {state.primary_state.value}")
    print(f"Secondary: {', '.join(secondary) if secondary else 'none'}")
    print(f"Confidence: {state.confidence:.2f}")
    print("Reasons:")
    for reason in state.reasons:
        print(f"- {reason}")
    print("Safety Margins:")
    print(f"- RAM margin MB: {state.safety_margins.free_ram_margin_mb}")
    print(f"- VRAM margin MB: {state.safety_margins.free_vram_margin_mb}")
    print(f"- CPU headroom percent: {state.safety_margins.cpu_headroom_percent}")
    print(f"Next Evaluation Seconds: {state.next_evaluation_seconds}")


def _print_manual_test() -> None:
    scenarios = [
        (
            "Idle desktop",
            _manual_telemetry(cpu=5.0, ram_percent=42.0, available_ram_mb=18000.0),
            _manual_foreground("SYSTEM", 0.75),
        ),
        (
            "Gaming",
            _manual_telemetry(
                cpu=58.0,
                ram_percent=74.0,
                available_ram_mb=6200.0,
                gpu=92.0,
                vram_percent=91.0,
            ),
            _manual_foreground("GAME", 0.96),
        ),
        (
            "Memory pressure",
            _manual_telemetry(cpu=35.0, ram_percent=91.0, available_ram_mb=900.0),
            _manual_foreground("BROWSER", 0.65),
        ),
        (
            "Development build",
            _manual_telemetry(cpu=82.0, ram_percent=76.0, available_ram_mb=5200.0, workers=4),
            _manual_foreground("DEVELOPMENT", 0.88),
        ),
        (
            "Critical pressure",
            _manual_telemetry(
                cpu=99.0,
                ram_percent=98.0,
                available_ram_mb=320.0,
                gpu=99.0,
                vram_percent=98.0,
                workers=13,
            ),
            _manual_foreground("UNKNOWN", 0.2),
        ),
    ]
    profile = _manual_profile()
    for name, telemetry, foreground in scenarios:
        analyzer = RuntimeStateAnalyzer()
        state = analyzer.analyze(profile, telemetry, foreground)
        _print_state(name, state)


if __name__ == "__main__":
    _print_manual_test()
