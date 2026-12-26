# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import math
from dataclasses import replace

from schemas.thermal_resource_schema import (
    AdaptiveRamHeadroomObservation,
    ContributionClassification,
    EffectClassification,
    EffectObservation,
    OperatingMode,
    RamPressureDecision,
    RamPressureObservation,
    RamPressureState,
    ThermalAction,
    ThermalDecision,
    ThermalObservation,
    ThermalState,
    ThermalThrottlingStatus,
    ThermalThresholds,
    VramPressureDecision,
    VramPressureObservation,
    VramPressureState,
)


GIB = 1024**3
MIB = 1024**2
VALIDATION_OVERLAY_TOKEN = "TASK_216_4_3_VALIDATION_DERAMP_OVERLAY"
VALIDATION_OVERLAY_TOKEN_PREFIX = "LOCALAGENT_VALIDATION_DERAMP_OVERLAY:"
VALIDATION_OVERLAY_MINIMUM_NOISE_MARGIN_CELSIUS = 3.0
VALIDATION_OVERLAY_MINIMUM_BASELINE_SAMPLES = 30
SELECTIVE_SHEDDING_ORDER = (
    "speculative_work",
    "duplicate_verifier_work",
    "background_retrieval_or_indexing",
    "optional_vision_refresh",
    "optional_ocr_refresh",
    "optional_critic_or_reasoning_expansion",
    "newest_worker_or_duty_increase",
    "noninteractive_background_models",
    "essential_foreground_work",
)


def derive_thermal_thresholds(
    device_thermal_limit_celsius: float,
    *,
    trusted_critical_celsius: float | None = None,
    source: str = "trusted_hardware_provider",
    warm_observe_celsius: float | None = None,
    soft_deramp_celsius: float | None = None,
    protect_celsius: float | None = None,
    abort_celsius: float | None = None,
) -> ThermalThresholds:
    limit = _finite(device_thermal_limit_celsius, "device thermal limit")
    critical = (
        _finite(trusted_critical_celsius, "trusted critical threshold")
        if trusted_critical_celsius is not None
        else None
    )
    explicit = (
        warm_observe_celsius,
        soft_deramp_celsius,
        protect_celsius,
        abort_celsius,
    )
    if any(value is not None for value in explicit) and not all(
        value is not None for value in explicit
    ):
        raise ValueError("verified control thresholds must be supplied as one profile")
    if all(value is not None for value in explicit):
        warm, soft, protect, abort = (
            _finite(value, label)
            for value, label in zip(
                explicit,
                ("warm threshold", "soft threshold", "protect threshold", "abort threshold"),
            )
        )
        abort = min(abort, limit - 1.0, critical) if critical is not None else min(abort, limit - 1.0)
    else:
        soft = min(90.0, limit - 8.0)
        warm = soft - 10.0
        protect = min(95.0, limit - 3.0)
        abort = min(limit - 1.0, critical) if critical is not None else limit - 1.0
    if not warm < soft < protect < abort <= limit:
        raise ValueError("derived thermal thresholds are not strictly ordered")
    return ThermalThresholds(
        device_thermal_limit_celsius=limit,
        warm_observe_celsius=warm,
        soft_deramp_celsius=soft,
        protect_celsius=protect,
        abort_celsius=abort,
        trusted_critical_celsius=critical,
        source=str(source),
    )


def evaluate_thermal(
    observation: ThermalObservation,
    *,
    previous_state: ThermalState = ThermalState.NORMAL,
    soft_confirmation_seconds: float = 3.0,
    forecast_horizon_seconds: float = 10.0,
) -> ThermalDecision:
    temperature = observation.control_temperature_celsius
    unavailable = (
        temperature is None
        or observation.sensor_status.upper() in {"UNAVAILABLE", "UNSUPPORTED", "UNKNOWN"}
    )
    if unavailable:
        return _thermal_decision(
            ThermalState.TELEMETRY_UNAVAILABLE,
            ("trusted_temperature_unavailable",),
            None,
            None,
            False,
        )
    if (
        not observation.provider_trusted
        or not observation.provider_fresh
        or observation.provider_conflict
        or observation.sensor_status.upper() in {"ERROR", "STALE"}
        or not -20.0 <= float(temperature) <= 150.0
    ):
        reasons = []
        if not observation.provider_trusted:
            reasons.append("provider_untrusted")
        if not observation.provider_fresh or observation.sensor_status.upper() == "STALE":
            reasons.append("provider_stale")
        if observation.provider_conflict:
            reasons.append("provider_conflict")
        if not -20.0 <= float(temperature) <= 150.0:
            reasons.append("impossible_temperature")
        if not reasons:
            reasons.append("provider_error")
        return _thermal_decision(
            ThermalState.TELEMETRY_DEGRADED,
            tuple(reasons),
            None,
            None,
            False,
        )
    if observation.device_thermal_limit_celsius is None:
        return _thermal_decision(
            ThermalState.TELEMETRY_DEGRADED,
            ("verified_device_limit_unavailable",),
            None,
            None,
            False,
        )

    try:
        thresholds = derive_thermal_thresholds(
            observation.device_thermal_limit_celsius,
            trusted_critical_celsius=observation.trusted_critical_celsius,
            source=observation.control_threshold_source or observation.provider_source,
            warm_observe_celsius=observation.control_warm_observe_celsius,
            soft_deramp_celsius=observation.control_soft_deramp_celsius,
            protect_celsius=observation.control_protect_celsius,
            abort_celsius=observation.control_abort_celsius,
        )
    except (TypeError, ValueError):
        return _thermal_decision(
            ThermalState.TELEMETRY_DEGRADED,
            ("verified_control_threshold_profile_invalid",),
            None,
            None,
            False,
        )
    overlay_requested = observation.validation_soft_threshold_celsius is not None
    baseline_maximum = observation.validation_overlay_baseline_max_celsius
    overlay_active = bool(
        overlay_requested
        and baseline_maximum is not None
        and _validation_overlay_token_authorized(observation.validation_overlay_token)
        and observation.validation_overlay_baseline_stable
        and observation.validation_overlay_baseline_sample_count
        >= VALIDATION_OVERLAY_MINIMUM_BASELINE_SAMPLES
        and float(observation.validation_soft_threshold_celsius)
        >= float(baseline_maximum) + VALIDATION_OVERLAY_MINIMUM_NOISE_MARGIN_CELSIUS
        and float(observation.validation_soft_threshold_celsius)
        < thresholds.warm_observe_celsius
        and float(observation.validation_soft_threshold_celsius)
        < thresholds.soft_deramp_celsius
        and float(observation.validation_soft_threshold_celsius) > -20.0
    )
    effective_soft = (
        float(observation.validation_soft_threshold_celsius)
        if overlay_active
        else thresholds.soft_deramp_celsius
    )
    reasons: list[str] = []
    throttling_status = _effective_throttling_status(observation)
    if throttling_status is ThermalThrottlingStatus.UNAVAILABLE:
        reasons.append("throttling_status_unavailable_not_claimed")
    elif throttling_status is ThermalThrottlingStatus.AVAILABLE_INACTIVE:
        reasons.append("trusted_throttling_status_available_inactive")
    if overlay_active:
        reasons.append("validation_overlay_active")
    elif overlay_requested:
        reasons.append("invalid_validation_overlay_rejected")

    slope = _finite(observation.slope_celsius_per_second, "thermal slope")
    failed_protective_response = bool(
        observation.protective_response_failed
        or (
            previous_state is ThermalState.PROTECTIVE_SHEDDING
            and temperature >= thresholds.protect_celsius
            and slope > 0.0
        )
    )
    if (
        observation.critical_thermal_state
        or temperature >= thresholds.abort_celsius
        or failed_protective_response
    ):
        reasons.append(
            "trusted_critical_thermal_state"
            if observation.critical_thermal_state
            else (
                "protective_response_failed"
                if failed_protective_response
                else "temperature_at_or_above_abort"
            )
        )
        return _thermal_decision(
            ThermalState.ABORT,
            tuple(reasons),
            thresholds,
            effective_soft,
            overlay_active,
        )

    if temperature >= thresholds.protect_celsius:
        reasons.append("temperature_at_or_above_protect")
        return _thermal_decision(
            ThermalState.PROTECTIVE_SHEDDING,
            tuple(reasons),
            thresholds,
            effective_soft,
            overlay_active,
        )

    if throttling_status in {
        ThermalThrottlingStatus.STALE,
        ThermalThrottlingStatus.UNTRUSTED,
        ThermalThrottlingStatus.CONFLICTING,
    }:
        reasons.append(f"optional_throttling_status_{throttling_status.value.lower()}")
        return _thermal_decision(
            ThermalState.WARM_OBSERVE,
            tuple(reasons),
            thresholds,
            effective_soft,
            overlay_active,
        )

    forecast = temperature + max(0.0, slope) * max(0.0, forecast_horizon_seconds)
    sustained_soft = (
        temperature >= effective_soft
        and (
            observation.control_immediate_soft_deramp
            or observation.seconds_at_or_above_soft >= soft_confirmation_seconds
        )
    )
    rapid_forecast = slope > 0.0 and forecast >= effective_soft
    throttling_active = throttling_status is ThermalThrottlingStatus.AVAILABLE_ACTIVE
    repeated_throttle = (
        throttling_active
        and (
            observation.thermal_throttling_seconds >= 2.0
            or observation.repeated_throttling_events >= 2
        )
    )
    failed_prior_deramp = observation.prior_deramp_applied and temperature >= effective_soft

    if previous_state in {
        ThermalState.SOFT_DERAMP,
        ThermalState.PROTECTIVE_SHEDDING,
    }:
        recovery_ready = (
            temperature <= effective_soft - 5.0
            and slope <= 0.0
            and observation.fresh_recovery_samples >= 10
        )
        if not recovery_ready:
            reasons.append("soft_deramp_hysteresis_holds")
            return _thermal_decision(
                ThermalState.SOFT_DERAMP,
                tuple(reasons),
                thresholds,
                effective_soft,
                overlay_active,
            )
        reasons.append("stable_hysteresis_recovery")

    if sustained_soft or rapid_forecast or repeated_throttle or failed_prior_deramp:
        if sustained_soft:
            reasons.append("sustained_temperature_above_soft")
        if rapid_forecast:
            reasons.append("positive_slope_forecasts_soft_deramp")
        if repeated_throttle:
            reasons.append("repeated_thermal_throttling")
        if failed_prior_deramp:
            reasons.append("temperature_high_after_prior_deramp")
        return _thermal_decision(
            ThermalState.SOFT_DERAMP,
            tuple(reasons),
            thresholds,
            effective_soft,
            overlay_active,
        )

    responsiveness_slow = bool(
        observation.responsiveness_latency_seconds is not None
        and observation.responsiveness_latency_seconds
        > observation.responsiveness_limit_seconds
    )
    warm = (
        temperature >= min(thresholds.warm_observe_celsius, effective_soft - 2.0)
        or temperature >= effective_soft
        or (slope > 0.0 and forecast >= effective_soft)
        or throttling_active
        or responsiveness_slow
    )
    if warm:
        if temperature >= effective_soft:
            reasons.append("momentary_or_unconfirmed_soft_excursion")
        elif responsiveness_slow:
            reasons.append("responsiveness_boundary_exceeded")
        elif throttling_active:
            reasons.append("minor_nonprogressive_throttling")
        else:
            reasons.append("warm_observe_boundary")
        return _thermal_decision(
            ThermalState.WARM_OBSERVE,
            tuple(reasons),
            thresholds,
            effective_soft,
            overlay_active,
            responsiveness_slow=responsiveness_slow,
        )

    if previous_state is not ThermalState.NORMAL:
        reasons.append("cautious_recovery_complete")
    else:
        reasons.append("trusted_thermal_headroom")
    return _thermal_decision(
        ThermalState.NORMAL,
        tuple(reasons),
        thresholds,
        effective_soft,
        overlay_active,
    )


_ADAPTIVE_RAM_FACTORS = {"FULL-E1": (1, 1), "PARTIAL-E1": (5, 4), "UTIL-E1": (3, 2)}
_LEGACY_RAM_FRACTIONS = {"FULL-E1": .30, "PARTIAL-E1": .35, "UTIL-E1": .40, "MIN-E1": .50, "ICE-E0": 1.0}


def adaptive_ram_headroom_bytes(
    total_physical_bytes: int, evidence: AdaptiveRamHeadroomObservation | None,
) -> int | None:
    """Approved implementation/testing candidate, not a permission or production default.

    Its original owner must bind these facts to a current telemetry generation.
    An incomplete forecast/ownership or safety observation keeps the old floor.
    Already resident allocations are accounted for by Windows available RAM;
    only additional foreground demand, recovery and measured growth belong here.
    """
    if evidence is None:
        return None
    if type(evidence) is not AdaptiveRamHeadroomObservation:
        raise TypeError("original adaptive RAM evidence required")
    if type(total_physical_bytes) is not int or total_physical_bytes <= 0:
        return None
    if evidence.envelope_id not in _ADAPTIVE_RAM_FACTORS:
        return None  # MIN/ICE and unknown envelopes are unchanged.
    if not all(value is True for value in (
        evidence.physical_current, evidence.commit_current, evidence.paging_current,
        evidence.responsiveness_current, evidence.forecast_current, evidence.ownership_current,
    )):
        return None
    amounts = (evidence.foreground_additional_bytes, evidence.foreground_recovery_bytes,
               evidence.protected_goal_recovery_bytes)
    if any(type(value) is not int or value < 0 for value in amounts):
        return None
    hold = evidence.retained_policy_headroom_bytes
    if type(hold) is not int or hold < 0:
        return None
    growth, horizon = evidence.measured_growth_bytes_per_second, evidence.reaction_horizon_seconds
    if (type(growth) not in (int, float) or not math.isfinite(growth) or growth < 0
            or type(horizon) not in (int, float) or not math.isfinite(horizon) or horizon <= 0):
        return None
    projected_growth = growth * horizon
    if not math.isfinite(projected_growth):
        return None
    # Integer rational arithmetic rounds upward once, after the factor.
    # 8% = 2/25; this also avoids float precision loss in large byte counts.
    base_numerator = max(3 * GIB * 25 // 2, min(4 * GIB * 25, total_physical_bytes * 2))
    numerator, denominator = _ADAPTIVE_RAM_FACTORS[evidence.envelope_id]
    divisor = 25 * denominator
    envelope_floor = (base_numerator * numerator + divisor - 1) // divisor
    return max(hold, max(envelope_floor, amounts[0] + amounts[1], amounts[2]) + math.ceil(projected_growth))


def dynamic_ram_reserve_bytes(observation: RamPressureObservation) -> int:
    _non_negative(observation.total_physical_bytes, "total physical bytes")
    candidate = adaptive_ram_headroom_bytes(observation.total_physical_bytes, observation.adaptive_headroom)
    if candidate is not None:
        return max(candidate, observation.measured_interactive_reserve_bytes)
    legacy_fraction = (_LEGACY_RAM_FRACTIONS.get(observation.adaptive_headroom.envelope_id, 1.0)
                       if observation.adaptive_headroom is not None else .15)
    return max(
        math.ceil(observation.total_physical_bytes * legacy_fraction),
        2 * GIB,
        observation.projected_next_allocation_bytes
        + observation.allocation_safety_margin_bytes,
        observation.measured_interactive_reserve_bytes,
    )


def evaluate_ram_pressure(observation: RamPressureObservation) -> RamPressureDecision:
    reserve = dynamic_ram_reserve_bytes(observation)
    available = _non_negative(
        observation.available_physical_bytes, "available physical bytes"
    )
    projected = available - max(0, observation.projected_next_allocation_bytes)
    headroom = None
    if observation.commit_total_bytes is not None and observation.commit_limit_bytes is not None:
        headroom = observation.commit_limit_bytes - observation.commit_total_bytes
    measured_headroom = observation.commit_headroom_bytes
    if measured_headroom is not None and (type(measured_headroom) is not int or measured_headroom < 0):
        raise ValueError("measured commit headroom must be non-negative integer bytes")
    contradictory = observation.counters_conflicting or bool(
        headroom is not None and headroom < 0
    ) or bool(
        measured_headroom is not None and headroom is not None and measured_headroom != headroom
    )
    if measured_headroom is not None:
        headroom = measured_headroom
    severe_paging = bool(
        (observation.page_reads_per_second or 0.0) >= 128.0
        or (observation.pages_per_second or 0.0) >= 1024.0
    )
    reasons: list[str] = []

    if (
        observation.allocation_failed
        or observation.release_failed
        or not observation.control_responsive
        or observation.commit_pressure_unrecoverable
        or (severe_paging and observation.severe_paging_seconds is not None
            and observation.severe_paging_seconds >= 10.0)
    ):
        if observation.allocation_failed:
            reasons.append("allocation_failure")
        if observation.release_failed:
            reasons.append("owned_memory_release_failure")
        if not observation.control_responsive:
            reasons.append("memory_control_unresponsive")
        if observation.commit_pressure_unrecoverable:
            reasons.append("unrecoverable_commit_pressure")
        if (severe_paging and observation.severe_paging_seconds is not None
                and observation.severe_paging_seconds >= 10.0):
            reasons.append("severe_sustained_paging")
        return RamPressureDecision(
            RamPressureState.ABORT,
            reserve,
            headroom,
            projected,
            False,
            True,
            True,
            tuple(reasons),
        )

    if contradictory:
        return RamPressureDecision(
            RamPressureState.PROTECT,
            reserve,
            headroom,
            projected,
            False,
            True,
            False,
            ("contradictory_memory_counters",),
        )

    critically_low = available < max(512 * MIB, reserve // 3)
    commit_critical = headroom is not None and headroom < max(512 * MIB, reserve // 3)
    if critically_low or commit_critical or severe_paging:
        if critically_low:
            reasons.append("physical_available_critical")
        if commit_critical:
            reasons.append("commit_headroom_critical")
        if severe_paging:
            reasons.append("severe_paging")
        return RamPressureDecision(
            RamPressureState.PROTECT,
            reserve,
            headroom,
            projected,
            False,
            True,
            False,
            tuple(reasons),
        )

    if headroom is None:
        return RamPressureDecision(
            RamPressureState.NO_NEW_ALLOCATION, reserve, None, projected,
            False, False, False, ("commit_headroom_unavailable",),
        )

    projected_commit_unsafe = bool(
        headroom is not None
        and headroom
        < observation.projected_next_allocation_bytes
        + observation.allocation_safety_margin_bytes
    )
    adaptive_context = observation.adaptive_headroom is not None
    physical_unsafe = (projected < reserve if adaptive_context else available < reserve)
    if adaptive_context:
        projected_commit_unsafe = headroom - observation.projected_next_allocation_bytes < reserve
    if physical_unsafe or projected_commit_unsafe:
        reasons.append(
            "physical_available_below_reserve"
            if available < reserve
            else "projected_commit_headroom_below_margin"
        )
        return RamPressureDecision(
            RamPressureState.SELECTIVE_RELEASE,
            reserve,
            headroom,
            projected,
            False,
            True,
            False,
            tuple(reasons),
        )

    if projected < reserve:
        return RamPressureDecision(
            RamPressureState.NO_NEW_ALLOCATION,
            reserve,
            headroom,
            projected,
            False,
            False,
            False,
            ("projected_available_below_reserve",),
        )

    return RamPressureDecision(
        RamPressureState.NORMAL,
        reserve,
        headroom,
        projected,
        True,
        False,
        False,
        ("physical_and_commit_headroom_safe",),
    )


def dynamic_vram_reserve_bytes(observation: VramPressureObservation) -> int | None:
    if observation.total_vram_bytes is None:
        return None
    return max(
        math.ceil(observation.total_vram_bytes * 0.10),
        512 * MIB,
        observation.projected_next_allocation_bytes + 256 * MIB,
        observation.runtime_required_reserve_bytes,
    )


def evaluate_vram_pressure(observation: VramPressureObservation) -> VramPressureDecision:
    reserve = dynamic_vram_reserve_bytes(observation)
    counters_conflicting = bool(
        observation.counters_conflicting
        or (
            observation.total_vram_bytes is not None
            and observation.free_vram_bytes is not None
            and observation.used_vram_bytes is not None
            and (
                observation.free_vram_bytes > observation.total_vram_bytes
                or observation.used_vram_bytes > observation.total_vram_bytes
                or observation.free_vram_bytes + observation.used_vram_bytes
                > observation.total_vram_bytes
            )
        )
        or (
            observation.total_vram_bytes is not None
            and observation.task_owned_allocation_bytes
            > observation.total_vram_bytes
        )
    )
    if (
        reserve is None
        or observation.free_vram_bytes is None
        or not observation.telemetry_fresh
        or counters_conflicting
    ):
        return VramPressureDecision(
            VramPressureState.UNAVAILABLE,
            reserve,
            None,
            False,
            False,
            False,
            ((
                "vram_counters_conflicting"
                if counters_conflicting
                else "trusted_vram_telemetry_unavailable"
            ),),
        )
    projected = observation.free_vram_bytes - observation.projected_next_allocation_bytes
    if (
        observation.device_lost
        or observation.allocation_failed
        or observation.release_failed
        or not observation.control_responsive
    ):
        return VramPressureDecision(
            VramPressureState.ABORT,
            reserve,
            projected,
            False,
            True,
            True,
            ((
                "gpu_device_lost"
                if observation.device_lost
                else (
                    "vram_allocation_failure"
                    if observation.allocation_failed
                    else (
                        "vram_release_failure"
                        if observation.release_failed
                        else "vram_control_unresponsive"
                    )
                )
            ),),
        )
    if observation.eviction_or_spill_active:
        return VramPressureDecision(
            VramPressureState.PROTECT,
            reserve,
            projected,
            False,
            True,
            False,
            ("vram_eviction_or_shared_memory_spill",),
        )
    if observation.free_vram_bytes < reserve:
        return VramPressureDecision(
            VramPressureState.SELECTIVE_RELEASE,
            reserve,
            projected,
            False,
            True,
            False,
            ("free_vram_below_reserve",),
        )
    if projected < reserve:
        return VramPressureDecision(
            VramPressureState.NO_NEW_ALLOCATION,
            reserve,
            projected,
            False,
            False,
            False,
            ("projected_free_vram_below_reserve",),
        )
    return VramPressureDecision(
        VramPressureState.NORMAL,
        reserve,
        projected,
        True,
        False,
        False,
        ("vram_headroom_safe",),
    )


def classify_effect(observation: EffectObservation) -> EffectClassification:
    identity_and_authority = (
        observation.physical_identity_exists
        and observation.authorization_valid
        and observation.heartbeat_fresh
        and observation.effect_window_elapsed
        and not observation.unknown_actuation_remaining
    )
    if not identity_and_authority or not observation.telemetry_covers_window:
        reasons = []
        if not observation.physical_identity_exists:
            reasons.append("physical_identity_missing")
        if not observation.authorization_valid:
            reasons.append("authorization_invalid")
        if not observation.heartbeat_fresh:
            reasons.append("heartbeat_stale")
        if not observation.telemetry_covers_window:
            reasons.append("telemetry_window_incomplete")
        if not observation.effect_window_elapsed:
            reasons.append("effect_window_not_elapsed")
        if observation.unknown_actuation_remaining:
            reasons.append("unknown_actuation_remaining")
        return EffectClassification(
            ContributionClassification.EFFECT_NOT_OBSERVED_DUE_TO_TELEMETRY_FAILURE,
            False,
            True,
            None,
            tuple(reasons),
        )

    contribution = observation.measured_contribution
    if observation.background_obscured:
        classification = (
            ContributionClassification.CONTRIBUTION_OBSCURED_BY_BACKGROUND_ACTIVITY
        )
        estimate = 0.0
        reasons = ("background_activity_obscures_contribution",)
    elif observation.replaced_or_worker_exited or (
        contribution is not None and contribution < -abs(observation.noise_floor)
    ):
        classification = ContributionClassification.NEGATIVE_OR_REPLACED_CONTRIBUTION
        estimate = min(0.0, float(contribution or 0.0))
        reasons = ("negative_or_replaced_contribution_observed",)
    elif contribution is None or abs(contribution) <= abs(observation.noise_floor):
        classification = (
            ContributionClassification.NO_MEASURABLE_CONTRIBUTION_WITHIN_NOISE
        )
        estimate = 0.0
        reasons = ("observed_contribution_within_noise",)
    elif contribution >= observation.material_contribution:
        classification = ContributionClassification.POSITIVE_MATERIAL_CONTRIBUTION
        estimate = float(contribution)
        reasons = ("material_positive_contribution_observed",)
    else:
        classification = ContributionClassification.POSITIVE_SMALL_CONTRIBUTION
        estimate = max(0.0, float(contribution))
        reasons = ("small_positive_contribution_observed",)
    return EffectClassification(classification, True, False, estimate, reasons)


def without_validation_overlay(observation: ThermalObservation) -> ThermalObservation:
    return replace(
        observation,
        validation_overlay_token=None,
        validation_soft_threshold_celsius=None,
        validation_overlay_baseline_max_celsius=None,
        validation_overlay_baseline_sample_count=0,
        validation_overlay_baseline_stable=False,
    )


def _validation_overlay_token_authorized(token: str | None) -> bool:
    value = str(token or "")
    return bool(
        value == VALIDATION_OVERLAY_TOKEN
        or (
            value.startswith(VALIDATION_OVERLAY_TOKEN_PREFIX)
            and len(value) > len(VALIDATION_OVERLAY_TOKEN_PREFIX)
        )
    )


def _thermal_decision(
    state: ThermalState,
    reasons: tuple[str, ...],
    thresholds: ThermalThresholds | None,
    effective_soft: float | None,
    overlay_active: bool,
    *,
    responsiveness_slow: bool = False,
) -> ThermalDecision:
    if state is ThermalState.NORMAL:
        actions = (ThermalAction.ALLOW_AUTHORIZED_EXECUTION,)
        expansion = True
        cancellation = False
        safety_claim = True
    elif state is ThermalState.WARM_OBSERVE:
        actions = (
            ThermalAction.FREEZE_EXPANSION,
            ThermalAction.INCREASE_SAFE_SAMPLING,
            ThermalAction.PRESERVE_INTERACTION,
        )
        if responsiveness_slow:
            actions += (ThermalAction.SELECTIVE_DERAMP,)
        expansion = False
        cancellation = False
        safety_claim = True
    elif state is ThermalState.SOFT_DERAMP:
        actions = (
            ThermalAction.FREEZE_EXPANSION,
            ThermalAction.SELECTIVE_DERAMP,
            ThermalAction.STABILIZE,
            ThermalAction.PRESERVE_INTERACTION,
        )
        expansion = False
        cancellation = False
        safety_claim = True
    elif state is ThermalState.PROTECTIVE_SHEDDING:
        actions = (
            ThermalAction.FREEZE_EXPANSION,
            ThermalAction.PROTECTIVE_SHEDDING,
            ThermalAction.STABILIZE,
            ThermalAction.PRESERVE_INTERACTION,
        )
        expansion = False
        cancellation = False
        safety_claim = True
    elif state is ThermalState.ABORT:
        actions = (
            ThermalAction.STOP_NEW_EFFECTS,
            ThermalAction.ORCHESTRATOR_CANCEL_ONCE,
            ThermalAction.PRESERVE_INTERACTION,
        )
        expansion = False
        cancellation = True
        safety_claim = True
    else:
        actions = (
            ThermalAction.FREEZE_EXPANSION,
            ThermalAction.CONSERVATIVE_BOUNDED_ENVELOPE,
            ThermalAction.ATTEMPT_PROVIDER_RECOVERY,
            ThermalAction.PRESERVE_INTERACTION,
        )
        expansion = False
        cancellation = False
        safety_claim = False
    return ThermalDecision(
        state=state,
        actions=actions,
        reason_codes=reasons,
        thresholds=thresholds,
        effective_soft_deramp_celsius=effective_soft,
        validation_overlay_active=overlay_active,
        expansion_allowed=expansion,
        cancellation_required=cancellation,
        thermal_safety_claim_allowed=safety_claim,
        utilization_only_safety_decision=False,
        shedding_order=(
            SELECTIVE_SHEDDING_ORDER
            if state
            in {
                ThermalState.SOFT_DERAMP,
                ThermalState.PROTECTIVE_SHEDDING,
                ThermalState.WARM_OBSERVE,
            }
            else ()
        ),
    )


def _finite(value: float, label: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _effective_throttling_status(
    observation: ThermalObservation,
) -> ThermalThrottlingStatus:
    status = observation.throttling_status
    if status is not ThermalThrottlingStatus.UNAVAILABLE:
        return status
    if observation.throttling_active is True:
        return ThermalThrottlingStatus.AVAILABLE_ACTIVE
    if observation.throttling_active is False:
        return ThermalThrottlingStatus.AVAILABLE_INACTIVE
    return ThermalThrottlingStatus.UNAVAILABLE


def _non_negative(value: int, label: str) -> int:
    result = int(value)
    if result < 0:
        raise ValueError(f"{label} cannot be negative")
    return result
