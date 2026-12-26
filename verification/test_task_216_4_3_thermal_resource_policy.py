# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import threading
import time

import pytest

from core.thermal_resource_policy import (
    SELECTIVE_SHEDDING_ORDER,
    VALIDATION_OVERLAY_TOKEN,
    VALIDATION_OVERLAY_MINIMUM_NOISE_MARGIN_CELSIUS,
    classify_effect,
    derive_thermal_thresholds,
    evaluate_ram_pressure,
    evaluate_thermal,
    evaluate_vram_pressure,
)
from schemas.telemetry_schema import CpuThermalTelemetry, MetricStatus
from schemas.thermal_resource_schema import (
    ContributionClassification,
    EffectObservation,
    RamPressureObservation,
    RamPressureState,
    ThermalAction,
    ThermalObservation,
    ThermalState,
    VramPressureObservation,
    VramPressureState,
)






GIB = 1024**3
MIB = 1024**2


@pytest.mark.parametrize("duration", [0.0, 0.5, 9.99, 10.0])
def test_paging_reason_distinguishes_current_pressure_from_proven_duration(duration):
    observation = RamPressureObservation(
        total_physical_bytes=16 * GIB, available_physical_bytes=8 * GIB,
        commit_total_bytes=8 * GIB, commit_limit_bytes=24 * GIB,
        page_reads_per_second=128.0, severe_paging_seconds=duration,
    )
    result = evaluate_ram_pressure(observation)
    # Immediate protection and the ten-second cancellation boundary are both
    # retained. The public reason must describe only the measured duration.
    assert not result.new_allocation_allowed
    if duration < 10.0:
        assert result.state is RamPressureState.PROTECT
        assert result.reason_codes == ("severe_paging",)
        assert not result.cancellation_required
    else:
        assert result.state is RamPressureState.ABORT
        assert result.reason_codes == ("severe_sustained_paging",)
        assert result.cancellation_required


def thermal(**changes: object) -> ThermalObservation:
    base = ThermalObservation(
        device_identity="simulated-cpu",
        provider_generation="generation-a",
        provider_source="LibreHardwareMonitorLib/0.9.6",
        package_temperature_celsius=65.0,
        maximum_core_temperature_celsius=67.0,
        device_thermal_limit_celsius=100.0,
        trusted_critical_celsius=100.0,
        control_warm_observe_celsius=82.0,
        control_soft_deramp_celsius=85.0,
        control_protect_celsius=95.0,
        control_abort_celsius=99.0,
        control_immediate_soft_deramp=True,
        control_threshold_source="TASK_216_4_3_VERIFIED_DEVICE_CONTROL_PROFILE",
        provider_trusted=True,
        provider_fresh=True,
        sensor_status="OK",
        aggregate_utilization_percent=100.0,
        maximum_logical_utilization_percent=100.0,
    )
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("limit", "soft", "protect", "abort"),
    [(100.0, 90.0, 95.0, 99.0), (88.0, 80.0, 85.0, 87.0)],
)
def test_hardware_derived_thresholds(
    limit: float, soft: float, protect: float, abort: float
) -> None:
    result = derive_thermal_thresholds(limit, trusted_critical_celsius=limit)
    assert (result.soft_deramp_celsius, result.protect_celsius, result.abort_celsius) == (
        soft,
        protect,
        abort,
    )


def test_current_verified_cpu_profile_is_82_85_95_99() -> None:
    result = evaluate_thermal(thermal())
    assert result.thresholds is not None
    assert (
        result.thresholds.warm_observe_celsius,
        result.thresholds.soft_deramp_celsius,
        result.thresholds.protect_celsius,
        result.thresholds.abort_celsius,
    ) == (82.0, 85.0, 95.0, 99.0)




@pytest.mark.parametrize(
    ("observation", "previous", "expected"),
    [
        (thermal(package_temperature_celsius=None, maximum_core_temperature_celsius=None), ThermalState.NORMAL, ThermalState.TELEMETRY_UNAVAILABLE),
        (thermal(provider_trusted=False), ThermalState.NORMAL, ThermalState.TELEMETRY_DEGRADED),
        (thermal(provider_fresh=False), ThermalState.NORMAL, ThermalState.TELEMETRY_DEGRADED),
        (thermal(provider_conflict=True), ThermalState.NORMAL, ThermalState.TELEMETRY_DEGRADED),
        (thermal(device_thermal_limit_celsius=None), ThermalState.NORMAL, ThermalState.TELEMETRY_DEGRADED),
        (thermal(package_temperature_celsius=99.0, maximum_core_temperature_celsius=99.0), ThermalState.NORMAL, ThermalState.ABORT),
        (thermal(critical_thermal_state=True), ThermalState.NORMAL, ThermalState.ABORT),
        (thermal(package_temperature_celsius=96.0, maximum_core_temperature_celsius=96.0), ThermalState.NORMAL, ThermalState.PROTECTIVE_SHEDDING),
        (thermal(package_temperature_celsius=85.0, maximum_core_temperature_celsius=85.0), ThermalState.NORMAL, ThermalState.SOFT_DERAMP),
        (thermal(package_temperature_celsius=82.0, maximum_core_temperature_celsius=82.0, slope_celsius_per_second=0.1), ThermalState.NORMAL, ThermalState.WARM_OBSERVE),
        (thermal(package_temperature_celsius=85.0, maximum_core_temperature_celsius=85.0, slope_celsius_per_second=1.1), ThermalState.NORMAL, ThermalState.SOFT_DERAMP),
        (thermal(package_temperature_celsius=81.0, maximum_core_temperature_celsius=81.0, slope_celsius_per_second=0.5), ThermalState.NORMAL, ThermalState.SOFT_DERAMP),
        (thermal(throttling_active=True, repeated_throttling_events=2), ThermalState.NORMAL, ThermalState.SOFT_DERAMP),
        (thermal(responsiveness_latency_seconds=0.4), ThermalState.NORMAL, ThermalState.WARM_OBSERVE),
        (thermal(package_temperature_celsius=70.0, maximum_core_temperature_celsius=70.0), ThermalState.NORMAL, ThermalState.NORMAL),
        (thermal(package_temperature_celsius=80.0, maximum_core_temperature_celsius=80.0, slope_celsius_per_second=-0.1, fresh_recovery_samples=10), ThermalState.SOFT_DERAMP, ThermalState.NORMAL),
        (thermal(package_temperature_celsius=81.0, maximum_core_temperature_celsius=81.0, slope_celsius_per_second=-0.1, fresh_recovery_samples=10), ThermalState.SOFT_DERAMP, ThermalState.SOFT_DERAMP),
    ],
)
def test_deterministic_thermal_state_matrix(
    observation: ThermalObservation,
    previous: ThermalState,
    expected: ThermalState,
) -> None:
    result = evaluate_thermal(observation, previous_state=previous)
    assert result.state is expected
    assert not result.utilization_only_safety_decision


def test_utilization_never_causes_thermal_abort() -> None:
    result = evaluate_thermal(
        thermal(
            package_temperature_celsius=60.0,
            maximum_core_temperature_celsius=61.0,
            aggregate_utilization_percent=100.0,
            maximum_logical_utilization_percent=100.0,
        )
    )
    assert result.state is ThermalState.NORMAL
    assert ThermalAction.ALLOW_AUTHORIZED_EXECUTION in result.actions


def test_soft_excursion_has_exact_selective_shedding_order_and_no_cancel() -> None:
    result = evaluate_thermal(
        thermal(
            package_temperature_celsius=85.0,
            maximum_core_temperature_celsius=85.0,
        )
    )
    assert result.state is ThermalState.SOFT_DERAMP
    assert result.shedding_order == SELECTIVE_SHEDDING_ORDER
    assert not result.cancellation_required


def test_validation_overlay_changes_only_soft_boundary() -> None:
    base = thermal(
        package_temperature_celsius=68.0,
        maximum_core_temperature_celsius=68.0,
        validation_overlay_token=VALIDATION_OVERLAY_TOKEN,
        validation_soft_threshold_celsius=68.0,
        validation_overlay_baseline_max_celsius=(
            68.0 - VALIDATION_OVERLAY_MINIMUM_NOISE_MARGIN_CELSIUS
        ),
        validation_overlay_baseline_sample_count=30,
        validation_overlay_baseline_stable=True,
    )
    decision = evaluate_thermal(base)
    assert decision.state is ThermalState.SOFT_DERAMP
    assert decision.validation_overlay_active
    assert decision.thresholds is not None
    assert decision.thresholds.warm_observe_celsius == 82.0
    assert decision.thresholds.soft_deramp_celsius == 85.0
    assert decision.thresholds.protect_celsius == 95.0
    assert decision.thresholds.abort_celsius == 99.0
    rejected = evaluate_thermal(
        replace(base, validation_overlay_token="wrong-token")
    )
    assert not rejected.validation_overlay_active
    assert rejected.state is ThermalState.NORMAL


def test_fixed_or_unproven_validation_overlay_is_rejected() -> None:
    base = thermal(
        package_temperature_celsius=74.0,
        maximum_core_temperature_celsius=74.0,
        validation_overlay_token=VALIDATION_OVERLAY_TOKEN,
        validation_soft_threshold_celsius=74.0,
    )
    decision = evaluate_thermal(base)
    assert not decision.validation_overlay_active
    assert decision.state is ThermalState.NORMAL
    assert "invalid_validation_overlay_rejected" in decision.reason_codes


def test_failed_protective_response_or_critical_state_cancels_exactly_once() -> None:
    failed = evaluate_thermal(
        thermal(
            package_temperature_celsius=95.0,
            maximum_core_temperature_celsius=95.0,
            slope_celsius_per_second=0.2,
        ),
        previous_state=ThermalState.PROTECTIVE_SHEDDING,
    )
    assert failed.state is ThermalState.ABORT
    assert failed.reason_codes[-1] == "protective_response_failed"
    assert failed.actions.count(ThermalAction.ORCHESTRATOR_CANCEL_ONCE) == 1
    assert failed.cancellation_required


def test_gpu_or_other_cpu_with_same_limit_does_not_inherit_current_cpu_profile() -> None:
    other_cpu = derive_thermal_thresholds(100.0, trusted_critical_celsius=100.0)
    gpu = derive_thermal_thresholds(88.0, trusted_critical_celsius=88.0)
    assert (
        other_cpu.warm_observe_celsius,
        other_cpu.soft_deramp_celsius,
        other_cpu.protect_celsius,
        other_cpu.abort_celsius,
    ) == (80.0, 90.0, 95.0, 99.0)
    assert (
        gpu.warm_observe_celsius,
        gpu.soft_deramp_celsius,
        gpu.protect_celsius,
        gpu.abort_celsius,
    ) == (70.0, 80.0, 85.0, 87.0)


def test_partial_or_invalid_control_profile_fails_closed_without_crash() -> None:
    partial = evaluate_thermal(
        thermal(
            control_warm_observe_celsius=None,
            control_soft_deramp_celsius=85.0,
            control_protect_celsius=None,
            control_abort_celsius=None,
        )
    )
    assert partial.state is ThermalState.TELEMETRY_DEGRADED
    assert not partial.thermal_safety_claim_allowed
    assert partial.thresholds is None


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, RamPressureState.NORMAL),
        ({"available_physical_bytes": 11 * GIB, "projected_next_allocation_bytes": 2 * GIB}, RamPressureState.NO_NEW_ALLOCATION),
        ({"available_physical_bytes": 8 * GIB}, RamPressureState.SELECTIVE_RELEASE),
        ({"available_physical_bytes": 2 * GIB}, RamPressureState.PROTECT),
        ({"commit_total_bytes": 75 * GIB, "commit_limit_bytes": 76 * GIB}, RamPressureState.PROTECT),
        ({"pages_per_second": 1500.0, "severe_paging_seconds": 2.0}, RamPressureState.PROTECT),
        ({"pages_per_second": 1500.0, "severe_paging_seconds": 10.0}, RamPressureState.ABORT),
        ({"allocation_failed": True}, RamPressureState.ABORT),
        ({"release_failed": True}, RamPressureState.ABORT),
        ({"control_responsive": False}, RamPressureState.ABORT),
    ],
)
def test_ram_pressure_matrix(changes: dict[str, object], expected: RamPressureState) -> None:
    base = RamPressureObservation(
        total_physical_bytes=64 * GIB,
        available_physical_bytes=20 * GIB,
        commit_total_bytes=30 * GIB,
        commit_limit_bytes=76 * GIB,
    )
    result = evaluate_ram_pressure(replace(base, **changes))
    assert result.state is expected
    assert result.reserve_bytes >= int(64 * GIB * 0.15)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, VramPressureState.NORMAL),
        ({"free_vram_bytes": 3 * GIB, "projected_next_allocation_bytes": 2 * GIB}, VramPressureState.NO_NEW_ALLOCATION),
        ({"free_vram_bytes": 1 * GIB}, VramPressureState.SELECTIVE_RELEASE),
        ({"eviction_or_spill_active": True}, VramPressureState.PROTECT),
        ({"allocation_failed": True}, VramPressureState.ABORT),
        ({"device_lost": True}, VramPressureState.ABORT),
        ({"telemetry_fresh": False}, VramPressureState.UNAVAILABLE),
    ],
)
def test_vram_pressure_matrix(changes: dict[str, object], expected: VramPressureState) -> None:
    base = VramPressureObservation(
        total_vram_bytes=16 * GIB,
        free_vram_bytes=10 * GIB,
    )
    result = evaluate_vram_pressure(replace(base, **changes))
    assert result.state is expected
    if result.reserve_bytes is not None:
        assert result.reserve_bytes >= int(16 * GIB * 0.10)


@pytest.mark.parametrize(
    ("contribution", "noise", "material", "expected"),
    [
        (20.0, 1.0, 10.0, ContributionClassification.POSITIVE_MATERIAL_CONTRIBUTION),
        (5.0, 1.0, 10.0, ContributionClassification.POSITIVE_SMALL_CONTRIBUTION),
        (0.0, 1.0, 10.0, ContributionClassification.NO_MEASURABLE_CONTRIBUTION_WITHIN_NOISE),
        (-3.0, 1.0, 10.0, ContributionClassification.NEGATIVE_OR_REPLACED_CONTRIBUTION),
    ],
)
def test_observed_contribution_always_clears_pending_effect(
    contribution: float,
    noise: float,
    material: float,
    expected: ContributionClassification,
) -> None:
    result = classify_effect(
        EffectObservation(
            physical_identity_exists=True,
            authorization_valid=True,
            heartbeat_fresh=True,
            telemetry_covers_window=True,
            effect_window_elapsed=True,
            unknown_actuation_remaining=False,
            measured_contribution=contribution,
            noise_floor=noise,
            material_contribution=material,
        )
    )
    assert result.classification is expected
    assert result.pending_effect_cleared
    assert not result.stabilization_failure


def test_only_telemetry_failure_keeps_pending_effect() -> None:
    result = classify_effect(
        EffectObservation(
            physical_identity_exists=True,
            authorization_valid=True,
            heartbeat_fresh=True,
            telemetry_covers_window=False,
            effect_window_elapsed=True,
            unknown_actuation_remaining=False,
            measured_contribution=0.0,
            noise_floor=1.0,
            material_contribution=10.0,
        )
    )
    assert result.classification is ContributionClassification.EFFECT_NOT_OBSERVED_DUE_TO_TELEMETRY_FAILURE
    assert not result.pending_effect_cleared
    assert result.stabilization_failure






