# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math


class ThermalState(str, Enum):
    NORMAL = "THERMAL_NORMAL"
    WARM_OBSERVE = "THERMAL_WARM_OBSERVE"
    SOFT_DERAMP = "THERMAL_SOFT_DERAMP"
    PROTECTIVE_SHEDDING = "THERMAL_PROTECTIVE_SHEDDING"
    ABORT = "THERMAL_ABORT"
    TELEMETRY_DEGRADED = "THERMAL_TELEMETRY_DEGRADED"
    TELEMETRY_UNAVAILABLE = "THERMAL_TELEMETRY_UNAVAILABLE"


class GpuThermalState(str, Enum):
    """Provider-neutral accelerator lifecycle and thermal control states."""

    NORMAL = "GPU_THERMAL_NORMAL"
    WARM_OBSERVE = "GPU_THERMAL_WARM_OBSERVE"
    SOFT_DERAMP = "GPU_THERMAL_SOFT_DERAMP"
    PROTECTIVE_SHEDDING = "GPU_THERMAL_PROTECTIVE_SHEDDING"
    ABORT = "GPU_THERMAL_ABORT"
    TELEMETRY_DEGRADED = "GPU_TELEMETRY_DEGRADED"
    TELEMETRY_UNAVAILABLE = "GPU_TELEMETRY_UNAVAILABLE"
    DEVICE_LOST = "GPU_DEVICE_LOST"


class ThermalThrottlingStatus(str, Enum):
    """Typed state for the optional thermal-throttling capability."""

    AVAILABLE_ACTIVE = "AVAILABLE_ACTIVE"
    AVAILABLE_INACTIVE = "AVAILABLE_INACTIVE"
    UNAVAILABLE = "UNAVAILABLE"
    STALE = "STALE"
    UNTRUSTED = "UNTRUSTED"
    CONFLICTING = "CONFLICTING"


class ThermalAction(str, Enum):
    ALLOW_AUTHORIZED_EXECUTION = "ALLOW_AUTHORIZED_EXECUTION"
    FREEZE_EXPANSION = "FREEZE_EXPANSION"
    INCREASE_SAFE_SAMPLING = "INCREASE_SAFE_SAMPLING"
    SELECTIVE_DERAMP = "SELECTIVE_DERAMP"
    STABILIZE = "STABILIZE"
    CAUTIOUS_RECOVERY = "CAUTIOUS_RECOVERY"
    PROTECTIVE_SHEDDING = "PROTECTIVE_SHEDDING"
    STOP_NEW_EFFECTS = "STOP_NEW_EFFECTS"
    ORCHESTRATOR_CANCEL_ONCE = "ORCHESTRATOR_CANCEL_ONCE"
    CONSERVATIVE_BOUNDED_ENVELOPE = "CONSERVATIVE_BOUNDED_ENVELOPE"
    ATTEMPT_PROVIDER_RECOVERY = "ATTEMPT_PROVIDER_RECOVERY"
    PRESERVE_INTERACTION = "PRESERVE_INTERACTION"


class OperatingMode(str, Enum):
    INTERACTIVE_USER_ACTIVE = "INTERACTIVE_USER_ACTIVE"
    BACKGROUND_BATCH = "BACKGROUND_BATCH"
    MIXED_INTERACTIVE = "MIXED_INTERACTIVE"
    DEGRADED_SAFE = "DEGRADED_SAFE"
    THERMAL_RECOVERY = "THERMAL_RECOVERY"


class RamPressureState(str, Enum):
    NORMAL = "RAM_NORMAL"
    NO_NEW_ALLOCATION = "RAM_NO_NEW_ALLOCATION"
    SELECTIVE_RELEASE = "RAM_SELECTIVE_RELEASE"
    PROTECT = "RAM_PROTECT"
    ABORT = "RAM_ABORT"


class VramPressureState(str, Enum):
    NORMAL = "VRAM_NORMAL"
    NO_NEW_ALLOCATION = "VRAM_NO_NEW_ALLOCATION"
    SELECTIVE_RELEASE = "VRAM_SELECTIVE_RELEASE"
    PROTECT = "VRAM_PROTECT"
    ABORT = "VRAM_ABORT"
    UNAVAILABLE = "VRAM_TELEMETRY_UNAVAILABLE"


class ContributionClassification(str, Enum):
    POSITIVE_MATERIAL_CONTRIBUTION = "POSITIVE_MATERIAL_CONTRIBUTION"
    POSITIVE_SMALL_CONTRIBUTION = "POSITIVE_SMALL_CONTRIBUTION"
    NO_MEASURABLE_CONTRIBUTION_WITHIN_NOISE = (
        "NO_MEASURABLE_CONTRIBUTION_WITHIN_NOISE"
    )
    NEGATIVE_OR_REPLACED_CONTRIBUTION = "NEGATIVE_OR_REPLACED_CONTRIBUTION"
    CONTRIBUTION_OBSCURED_BY_BACKGROUND_ACTIVITY = (
        "CONTRIBUTION_OBSCURED_BY_BACKGROUND_ACTIVITY"
    )
    EFFECT_NOT_OBSERVED_DUE_TO_TELEMETRY_FAILURE = (
        "EFFECT_NOT_OBSERVED_DUE_TO_TELEMETRY_FAILURE"
    )


@dataclass(frozen=True)
class ThermalThresholds:
    device_thermal_limit_celsius: float
    warm_observe_celsius: float
    soft_deramp_celsius: float
    protect_celsius: float
    abort_celsius: float
    trusted_critical_celsius: float | None = None
    source: str = "trusted_hardware_provider"


@dataclass(frozen=True)
class ThermalObservation:
    device_identity: str
    provider_generation: str | int
    provider_source: str
    package_temperature_celsius: float | None = None
    maximum_core_temperature_celsius: float | None = None
    device_thermal_limit_celsius: float | None = None
    trusted_critical_celsius: float | None = None
    control_warm_observe_celsius: float | None = None
    control_soft_deramp_celsius: float | None = None
    control_protect_celsius: float | None = None
    control_abort_celsius: float | None = None
    control_immediate_soft_deramp: bool = False
    control_threshold_source: str | None = None
    rolling_median_celsius: float | None = None
    rolling_p95_celsius: float | None = None
    recent_maximum_celsius: float | None = None
    slope_celsius_per_second: float = 0.0
    seconds_at_or_above_soft: float = 0.0
    throttling_status: ThermalThrottlingStatus = ThermalThrottlingStatus.UNAVAILABLE
    throttling_active: bool | None = None
    thermal_throttling_seconds: float = 0.0
    repeated_throttling_events: int = 0
    critical_thermal_state: bool = False
    fan_response_observed: bool | None = None
    provider_trusted: bool = True
    provider_fresh: bool = True
    provider_conflict: bool = False
    sensor_status: str = "OK"
    fresh_recovery_samples: int = 0
    aggregate_utilization_percent: float | None = None
    maximum_logical_utilization_percent: float | None = None
    responsiveness_latency_seconds: float | None = None
    responsiveness_limit_seconds: float = 0.25
    operating_mode: OperatingMode = OperatingMode.INTERACTIVE_USER_ACTIVE
    prior_deramp_applied: bool = False
    protective_response_failed: bool = False
    validation_overlay_token: str | None = None
    validation_soft_threshold_celsius: float | None = None
    validation_overlay_baseline_max_celsius: float | None = None
    validation_overlay_baseline_sample_count: int = 0
    validation_overlay_baseline_stable: bool = False
    die_temperature_celsius: float | None = None
    tctl_tdie_temperature_celsius: float | None = None
    tctl_temperature_celsius: float | None = None

    @property
    def control_temperature_celsius(self) -> float | None:
        values = (
            self.package_temperature_celsius,
            self.maximum_core_temperature_celsius,
            self.die_temperature_celsius,
            self.tctl_tdie_temperature_celsius,
        )
        # Separate Tctl may include a control offset; no die-limit comparison.
        finite = [float(value) for value in values if type(value) in (int, float)
                  and math.isfinite(value) and -20 <= value <= 150]
        return max(finite) if finite else None


@dataclass(frozen=True)
class ThermalDecision:
    state: ThermalState
    actions: tuple[ThermalAction, ...]
    reason_codes: tuple[str, ...]
    thresholds: ThermalThresholds | None
    effective_soft_deramp_celsius: float | None
    validation_overlay_active: bool
    expansion_allowed: bool
    cancellation_required: bool
    thermal_safety_claim_allowed: bool
    utilization_only_safety_decision: bool = False
    shedding_order: tuple[str, ...] = field(default_factory=tuple)
    device_identity: str = ""


@dataclass(frozen=True)
class AdaptiveRamHeadroomObservation:
    """Internal original-owner evidence for the approved testing candidate.

    This input carries no execution permission. Missing facts keep the legacy
    envelope. Foreground values describe ADDITIONAL demand, not an already
    resident working set included in Windows available-memory accounting.
    """

    envelope_id: str
    foreground_additional_bytes: int | None
    foreground_recovery_bytes: int | None
    protected_goal_recovery_bytes: int | None
    measured_growth_bytes_per_second: float | None
    reaction_horizon_seconds: float | None
    physical_current: bool = False
    commit_current: bool = False
    paging_current: bool = False
    responsiveness_current: bool = False
    forecast_current: bool = False
    ownership_current: bool = False
    # Original policy hold during stable recovery, separate from Goal demand.
    retained_policy_headroom_bytes: int = 0


@dataclass(frozen=True)
class RamPressureObservation:
    total_physical_bytes: int
    available_physical_bytes: int
    commit_total_bytes: int | None
    commit_limit_bytes: int | None
    projected_next_allocation_bytes: int = 0
    allocation_safety_margin_bytes: int = 256 * 1024**2
    measured_interactive_reserve_bytes: int = 0
    task_private_bytes: int | None = None
    task_working_set_bytes: int | None = None
    task_owned_allocation_bytes: int = 0
    pages_per_second: float | None = None
    page_reads_per_second: float | None = None
    # None means duration unproved, not zero paging or permission to allocate.
    severe_paging_seconds: float | None = 0.0
    commit_pressure_unrecoverable: bool = False
    allocation_failed: bool = False
    release_failed: bool = False
    control_responsive: bool = True
    counters_conflicting: bool = False
    # A producer may supply measured commit headroom without the raw pair.
    # This is an observation, not a fabricated total/limit or an allocation grant.
    commit_headroom_bytes: int | None = None
    adaptive_headroom: AdaptiveRamHeadroomObservation | None = None


@dataclass(frozen=True)
class RamPressureDecision:
    state: RamPressureState
    reserve_bytes: int
    commit_headroom_bytes: int | None
    projected_available_bytes: int
    new_allocation_allowed: bool
    selective_release_required: bool
    cancellation_required: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class VramPressureObservation:
    total_vram_bytes: int | None
    free_vram_bytes: int | None
    used_vram_bytes: int | None = None
    projected_next_allocation_bytes: int = 0
    runtime_required_reserve_bytes: int = 0
    task_owned_allocation_bytes: int = 0
    shared_gpu_memory_used_bytes: int | None = None
    eviction_or_spill_active: bool = False
    allocation_failed: bool = False
    release_failed: bool = False
    control_responsive: bool = True
    counters_conflicting: bool = False
    device_lost: bool = False
    telemetry_fresh: bool = True


@dataclass(frozen=True)
class VramPressureDecision:
    state: VramPressureState
    reserve_bytes: int | None
    projected_free_bytes: int | None
    new_allocation_allowed: bool
    model_unload_recommended: bool
    cancellation_required: bool
    reason_codes: tuple[str, ...]
    device_identity: str = ""


@dataclass(frozen=True)
class EffectObservation:
    physical_identity_exists: bool
    authorization_valid: bool
    heartbeat_fresh: bool
    telemetry_covers_window: bool
    effect_window_elapsed: bool
    unknown_actuation_remaining: bool
    measured_contribution: float | None
    noise_floor: float
    material_contribution: float
    background_obscured: bool = False
    replaced_or_worker_exited: bool = False


@dataclass(frozen=True)
class EffectClassification:
    classification: ContributionClassification
    pending_effect_cleared: bool
    stabilization_failure: bool
    conservative_contribution_estimate: float | None
    reason_codes: tuple[str, ...]
