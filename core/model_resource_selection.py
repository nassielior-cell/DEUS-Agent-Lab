# SPDX-License-Identifier: MPL-2.0
"""Dynamic, provider-neutral local model resource selection.

All decisions are projections made before allocation. The selector has no
model-loading API and cannot terminate external applications. It reuses the
canonical RAM and VRAM reserve evaluators and treats thermal state as
authoritative over nominal profile capability.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import threading

from core.model_component_registry import ModelComponentRegistry
from core.model_resource_catalog import default_hardware_profiles
from core.thermal_resource_policy import dynamic_ram_reserve_bytes, evaluate_ram_pressure, evaluate_vram_pressure
from schemas.model_resource_schema import (
    EffectiveRuntimeEnvelope,
    ExecutionPath,
    GIB,
    MIB,
    ModelCapabilityClass,
    ModelResourceEnvelope,
    ModelResidencyState,
    ModelSelectionDecision,
    ModelSelectionRequest,
    QuantizationClass,
    ResourceProjection,
    RuntimeResourceSnapshot,
    SelectionAction,
    SelectionStatus,
    WorkloadPriority,
)
from schemas.thermal_resource_schema import (
    GpuThermalState,
    RamPressureObservation,
    RamPressureState,
    ThermalState,
    VramPressureObservation,
    VramPressureState,
)


_GPU_PATHS = {
    ExecutionPath.GPU_FULL,
    ExecutionPath.GPU_PARTIAL_OFFLOAD,
    ExecutionPath.HYBRID,
}

_QUANT_QUALITY = {
    QuantizationClass.AGGRESSIVE_Q2_Q3: 0,
    QuantizationClass.PRACTICAL_Q4: 1,
    QuantizationClass.RUNTIME_NATIVE: 2,
    QuantizationClass.QUALITY_Q5_Q6: 3,
    QuantizationClass.FP16_BF16: 4,
}

# Compatibility alias retained for historical callers.  Both former import
# paths now expose this exact class object and one combined descriptor API.
ModelRegistry = ModelComponentRegistry



@dataclass
class _HysteresisState:
    current: ModelSelectionDecision | None = None
    degradation_streak: int = 0
    recovery_streak: int = 0
    residency_samples: int = 0
    cooldown_samples: int = 0


class ResourceEnvelopeSelector:
    """Quality-aware selector constrained by current effective headroom."""

    def __init__(
        self, registry: ModelRegistry, *, promotion_samples: int = 3,
        degradation_samples: int = 2, minimum_residency_samples: int = 2,
        cooldown_samples: int = 2,
    ) -> None:
        self.registry = registry
        self.profiles = default_hardware_profiles()
        self.promotion_samples = max(2, int(promotion_samples))
        self.degradation_samples = max(1, int(degradation_samples))
        self.minimum_residency_samples = max(1, int(minimum_residency_samples))
        self.cooldown_samples = max(1, int(cooldown_samples))
        self._lock = threading.RLock()
        self._revision = 0
        self._hysteresis: dict[str, _HysteresisState] = {}

    @staticmethod
    def _memory_capability(bytes_available: int) -> ModelCapabilityClass:
        if bytes_available < 2 * GIB:
            return ModelCapabilityClass.TINY
        if bytes_available < 6 * GIB:
            return ModelCapabilityClass.SMALL
        if bytes_available < 12 * GIB:
            return ModelCapabilityClass.MEDIUM
        if bytes_available < 24 * GIB:
            return ModelCapabilityClass.STRONG
        return ModelCapabilityClass.LARGE

    def effective_envelope(self, snapshot: RuntimeResourceSnapshot) -> EffectiveRuntimeEnvelope:
        if snapshot.nominal_profile not in self.profiles:
            raise ValueError(f"unknown nominal profile: {snapshot.nominal_profile}")
        profile = self.profiles[snapshot.nominal_profile]
        reasons: list[str] = []
        ram_reserve = dynamic_ram_reserve_bytes(RamPressureObservation(
            total_physical_bytes=snapshot.ram_total_bytes,
            available_physical_bytes=snapshot.ram_available_bytes,
            commit_total_bytes=None, commit_limit_bytes=None,
            commit_headroom_bytes=snapshot.commit_headroom_bytes,
            adaptive_headroom=snapshot.adaptive_headroom,
        ))
        safe_ram = max(0, min(snapshot.ram_available_bytes, snapshot.commit_headroom_bytes) - ram_reserve)
        vram_reserve = (
            max(math.ceil(snapshot.vram_total_bytes * .10), 512 * MIB)
            if snapshot.gpu_available and snapshot.vram_total_bytes else 0
        )
        safe_vram = max(0, snapshot.vram_free_bytes - vram_reserve)
        ram_cap = self._memory_capability(safe_ram)
        cpu_cap = profile.maximum_burst_model_class
        if snapshot.cpu_available_percent < 8:
            cpu_cap = ModelCapabilityClass.TINY
            reasons.append("cpu_headroom_critical")
        elif snapshot.cpu_available_percent < 20:
            cpu_cap = ModelCapabilityClass(max(0, int(cpu_cap) - 2))
            reasons.append("cpu_headroom_low")
        elif snapshot.cpu_available_percent < 40:
            cpu_cap = ModelCapabilityClass(max(0, int(cpu_cap) - 1))
            reasons.append("cpu_headroom_reduced")

        gpu_load_allowed = bool(
            snapshot.gpu_available and snapshot.device_healthy and snapshot.provider_healthy
            and snapshot.provider_fresh
            and snapshot.gpu_thermal_state in {GpuThermalState.NORMAL, GpuThermalState.WARM_OBSERVE}
        )
        if gpu_load_allowed:
            gpu_cap = self._memory_capability(safe_vram)
            if snapshot.gpu_available_percent < 12:
                gpu_cap = ModelCapabilityClass.TINY
                reasons.append("gpu_headroom_critical")
            elif snapshot.gpu_available_percent < 30:
                gpu_cap = ModelCapabilityClass(max(0, int(gpu_cap) - 1))
                reasons.append("gpu_headroom_reduced")
        else:
            gpu_cap = ModelCapabilityClass.TINY
            if snapshot.gpu_available:
                reasons.append("gpu_new_load_blocked_by_health_or_thermal_state")

        cap = min(profile.maximum_burst_model_class, ram_cap, max(cpu_cap, gpu_cap))
        promotion_stable = True
        if snapshot.thermal_state is ThermalState.WARM_OBSERVE:
            promotion_stable = False
            reasons.append("thermal_warm_observe_blocks_promotion")
        elif snapshot.thermal_state is ThermalState.SOFT_DERAMP:
            cap = ModelCapabilityClass(max(0, int(cap) - 1))
            promotion_stable = False
            reasons.append("thermal_soft_deramp_caps_effective_tier")
        elif snapshot.thermal_state in {
            ThermalState.PROTECTIVE_SHEDDING, ThermalState.ABORT,
            ThermalState.TELEMETRY_DEGRADED, ThermalState.TELEMETRY_UNAVAILABLE,
        }:
            cap = ModelCapabilityClass.TINY
            gpu_load_allowed = False
            promotion_stable = False
            reasons.append("thermal_authority_minimum_operation")
        if not snapshot.provider_healthy or not snapshot.provider_fresh or not snapshot.device_healthy:
            cap = min(cap, ModelCapabilityClass.TINY)
            promotion_stable = False
            reasons.append("provider_or_device_health_degraded")
        if snapshot.paging_severe:
            cap = ModelCapabilityClass.TINY
            promotion_stable = False
            reasons.append("severe_paging")
        if snapshot.external_contention is not None:
            reasons.append(f"external_contention:{snapshot.external_contention.overlay_name}")
            if not snapshot.external_contention.externally_owned:
                raise ValueError("external contention ownership corrupted")
        if safe_ram == 0:
            reasons.append("ram_reserve_consumes_available_headroom")
        if snapshot.gpu_available and safe_vram == 0:
            reasons.append("vram_reserve_consumes_available_headroom")
        return EffectiveRuntimeEnvelope(
            nominal_profile=snapshot.nominal_profile,
            effective_capability_class=cap,
            safe_ram_headroom_bytes=safe_ram,
            safe_vram_headroom_bytes=safe_vram,
            cpu_available_percent=snapshot.cpu_available_percent,
            gpu_available_percent=snapshot.gpu_available_percent,
            ram_reserve_bytes=ram_reserve,
            vram_reserve_bytes=vram_reserve,
            gpu_new_load_allowed=gpu_load_allowed,
            promotion_headroom_stable=promotion_stable,
            reason_codes=tuple(reasons),
        )

    def _next_revision(self) -> int:
        self._revision += 1
        return self._revision

    @staticmethod
    def _tier_action(tier: ModelCapabilityClass) -> SelectionAction:
        if tier >= ModelCapabilityClass.STRONG:
            return SelectionAction.USE_STRONG
        if tier is ModelCapabilityClass.MEDIUM:
            return SelectionAction.USE_MEDIUM
        return SelectionAction.USE_SMALL

    @staticmethod
    def _target_tier(request: ModelSelectionRequest, profile) -> ModelCapabilityClass:
        if request.task_complexity.value == 0:
            desired = profile.low_resource_model_class
        elif request.task_complexity.value == 1:
            desired = profile.preferred_model_class
        elif request.task_complexity.value == 2:
            desired = profile.high_quality_model_class
        else:
            desired = profile.maximum_burst_model_class
        # Priority is part of admission quality, not merely queue ordering.
        # Optional/background work must not consume burst tiers needed by the
        # control and foreground paths.  Batch work may still use the profile's
        # normal preferred tier when live resources permit it.
        if request.priority <= WorkloadPriority.BACKGROUND_RETRIEVAL:
            desired = min(desired, profile.preferred_model_class)
        if request.priority <= WorkloadPriority.DUPLICATE_VERIFICATION:
            desired = ModelCapabilityClass(max(0, int(desired) - 1))
        if (
            request.latency_requirement.value == "INTERACTIVE"
            and request.task_complexity.value <= 1
        ):
            desired = min(desired, profile.preferred_model_class)
        return min(profile.maximum_burst_model_class, max(desired, request.minimum_quality))

    @staticmethod
    def _combined(candidate: ResourceProjection, pending: tuple[ResourceProjection, ...]) -> ResourceProjection:
        return ResourceProjection(
            ram_bytes=candidate.ram_bytes + sum(item.ram_bytes for item in pending),
            vram_bytes=candidate.vram_bytes + sum(item.vram_bytes for item in pending),
            cpu_percent=min(100.0, candidate.cpu_percent + sum(item.cpu_percent for item in pending)),
            gpu_percent=min(100.0, candidate.gpu_percent + sum(item.gpu_percent for item in pending)),
            context_tokens=candidate.context_tokens,
            batch_size=candidate.batch_size,
            uncertainty_fraction=max((candidate.uncertainty_fraction, *(item.uncertainty_fraction for item in pending))),
            path=candidate.path,
        )

    @staticmethod
    def _fits(
        projection: ResourceProjection, snapshot: RuntimeResourceSnapshot,
    ) -> tuple[bool, tuple[str, ...]]:
        reasons: list[str] = []
        if projection.cpu_percent > snapshot.cpu_available_percent:
            reasons.append("projected_cpu_exceeds_available_capacity")
        if projection.gpu_percent > 0 and projection.gpu_percent > snapshot.gpu_available_percent:
            reasons.append("projected_gpu_exceeds_available_capacity")
        ram = evaluate_ram_pressure(RamPressureObservation(
            total_physical_bytes=snapshot.ram_total_bytes,
            available_physical_bytes=snapshot.ram_available_bytes,
            commit_total_bytes=None,
            commit_limit_bytes=None,
            commit_headroom_bytes=snapshot.commit_headroom_bytes,
            adaptive_headroom=snapshot.adaptive_headroom,
            projected_next_allocation_bytes=projection.ram_bytes,
            pages_per_second=2048.0 if snapshot.paging_severe else 0.0,
            # Boolean severity is a conservative fit signal, not a physical
            # rate or a measured duration. Keep denial without inventing time.
            severe_paging_seconds=None,
        ))
        if ram.state is not RamPressureState.NORMAL or not ram.new_allocation_allowed:
            reasons.extend(f"ram:{reason}" for reason in ram.reason_codes)
        if projection.vram_bytes:
            vram = evaluate_vram_pressure(VramPressureObservation(
                total_vram_bytes=snapshot.vram_total_bytes if snapshot.gpu_available else None,
                free_vram_bytes=snapshot.vram_free_bytes if snapshot.gpu_available else None,
                used_vram_bytes=(snapshot.vram_total_bytes - snapshot.vram_free_bytes) if snapshot.gpu_available else None,
                projected_next_allocation_bytes=projection.vram_bytes,
                telemetry_fresh=snapshot.provider_fresh,
                device_lost=not snapshot.device_healthy,
                control_responsive=snapshot.provider_healthy,
            ))
            if vram.state is not VramPressureState.NORMAL or not vram.new_allocation_allowed:
                reasons.extend(f"vram:{reason}" for reason in vram.reason_codes)
        return not reasons, tuple(reasons)

    @staticmethod
    def _path_order(
        model: ModelResourceEnvelope, request: ModelSelectionRequest,
        snapshot: RuntimeResourceSnapshot, effective: EffectiveRuntimeEnvelope,
    ) -> tuple[ExecutionPath, ...]:
        gpu_ok = effective.gpu_new_load_allowed and snapshot.gpu_available
        gpu_first = bool(
            gpu_ok and (
                model.gpu_preferred
                or snapshot.gpu_available_percent > snapshot.cpu_available_percent + 15
                or request.latency_requirement.value == "INTERACTIVE"
                and model.capability_class >= ModelCapabilityClass.MEDIUM
            )
        )
        preferred = (
            (ExecutionPath.GPU_FULL, ExecutionPath.HYBRID, ExecutionPath.GPU_PARTIAL_OFFLOAD, ExecutionPath.CPU_ONLY)
            if gpu_first else
            (ExecutionPath.CPU_ONLY, ExecutionPath.GPU_FULL, ExecutionPath.HYBRID, ExecutionPath.GPU_PARTIAL_OFFLOAD)
        )
        result: list[ExecutionPath] = []
        for path in preferred:
            if path not in model.supported_paths:
                continue
            if path in _GPU_PATHS and not gpu_ok:
                continue
            if path is ExecutionPath.CPU_ONLY and not request.allow_cpu_fallback:
                continue
            if path in {ExecutionPath.HYBRID, ExecutionPath.GPU_PARTIAL_OFFLOAD} and not request.allow_hybrid:
                continue
            result.append(path)
        return tuple(result)

    def _resident_reuse(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
        target: ModelCapabilityClass, effective: EffectiveRuntimeEnvelope,
    ) -> ModelSelectionDecision | None:
        compatible = [
            item for item in snapshot.resident_models
            if item.task_owned and item.role is request.role
            and item.capability_class >= max(request.minimum_quality, min(target, effective.effective_capability_class))
            and (not request.candidate_model_ids or item.model_id in request.candidate_model_ids)
            and item.lifecycle_state in {
                ModelResidencyState.MODEL_RESIDENT_IDLE,
                ModelResidencyState.MODEL_ACTIVE_INFERENCE,
                ModelResidencyState.MODEL_CONTEXT_GROWTH,
            }
            and item.fresh
            and item.provider_generation in {None, snapshot.generation}
            and (
                item.observed_sequence is None
                or item.observed_sequence <= snapshot.sample_sequence
            )
        ]
        if not compatible:
            return None
        eligible = []
        for item in compatible:
            try:
                descriptor = self.registry.get(item.model_id)
            except KeyError:
                continue
            if (descriptor.role is not item.role or descriptor.capability_class is not item.capability_class
                    or item.path not in self._path_order(descriptor, request, snapshot, effective)):
                continue
            safety_cap_applies = (
                snapshot.thermal_state not in {ThermalState.NORMAL, ThermalState.WARM_OBSERVE}
                or not snapshot.provider_healthy or not snapshot.provider_fresh or not snapshot.device_healthy
            )
            if safety_cap_applies and descriptor.capability_class > effective.effective_capability_class:
                continue
            eligible.append((item, descriptor))
        if not eligible:
            return None
        for resident, model in sorted(eligible, key=lambda pair: (pair[0].active, pair[0].capability_class), reverse=True):
            context = min(request.requested_context_tokens, model.context_range_tokens[1])
            full = model.project(
                context_tokens=context, batch_size=request.batch_size, path=resident.path,
                uncertainty_override_fraction=request.uncertainty_override_fraction,
            )
            new_context = model.project_new_context(
                context_tokens=context, batch_size=request.batch_size, path=resident.path,
                uncertainty_override_fraction=request.uncertainty_override_fraction,
            )
            incremental = replace(
                full,
                ram_bytes=max(new_context.ram_bytes, full.ram_bytes - resident.ram_bytes),
                vram_bytes=max(new_context.vram_bytes, full.vram_bytes - resident.vram_bytes),
            )
            combined = self._combined(incremental, request.concurrent_projections)
            fits, reasons = self._fits(combined, snapshot)
            if not fits:
                continue
            actions = [SelectionAction.REUSE_ALREADY_LOADED_MODEL, self._tier_action(resident.capability_class), SelectionAction.PRE_ADMISSION_ONLY]
            if context < request.requested_context_tokens:
                actions.append(SelectionAction.REDUCE_CONTEXT)
            return ModelSelectionDecision(
                request_id=request.request_id, status=SelectionStatus.ADMIT,
                actions=tuple(actions), selected_model_id=resident.model_id,
                selected_capability_class=resident.capability_class, execution_path=resident.path,
                projected_resources=incremental, nominal_profile=snapshot.nominal_profile,
                effective_capability_class=effective.effective_capability_class,
                reason_codes=("compatible_resident_model_reused", "new_context_allocations_reserved", *reasons), safe_pre_admission=True,
                snapshot_generation=snapshot.generation, snapshot_sequence=snapshot.sample_sequence,
                decision_revision=self._next_revision(),
            )
        return None

    def _propose(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
    ) -> ModelSelectionDecision:
        if request.expected_generation is not None and request.expected_generation != snapshot.generation:
            return ModelSelectionDecision(
                request.request_id, SelectionStatus.QUEUE, (SelectionAction.QUEUE, SelectionAction.PRE_ADMISSION_ONLY),
                None, None, None, None, snapshot.nominal_profile, ModelCapabilityClass.TINY,
                ("stale_provider_generation",), False, snapshot.generation, snapshot.sample_sequence,
                self._next_revision(),
            )
        external = snapshot.external_contention
        if external is not None and (
            not external.fresh
            or external.provider_generation not in {None, snapshot.generation}
            or (
                external.sample_sequence is not None
                and external.sample_sequence > snapshot.sample_sequence
            )
        ):
            return ModelSelectionDecision(
                request.request_id, SelectionStatus.QUEUE,
                (SelectionAction.QUEUE, SelectionAction.PRE_ADMISSION_ONLY),
                None, None, None, None, snapshot.nominal_profile,
                ModelCapabilityClass.TINY,
                ("stale_external_contention_reobserve_required",), False,
                snapshot.generation, snapshot.sample_sequence,
                self._next_revision(),
            )
        stale_resident = any(
            item.task_owned and item.role is request.role and (
                not item.fresh
                or item.provider_generation not in {None, snapshot.generation}
                or (
                    item.observed_sequence is not None
                    and item.observed_sequence > snapshot.sample_sequence
                )
            )
            for item in snapshot.resident_models
        )
        if stale_resident:
            return ModelSelectionDecision(
                request.request_id, SelectionStatus.QUEUE,
                (SelectionAction.QUEUE, SelectionAction.PRE_ADMISSION_ONLY),
                None, None, None, None, snapshot.nominal_profile,
                ModelCapabilityClass.TINY,
                ("stale_model_residency_reobserve_required",), False,
                snapshot.generation, snapshot.sample_sequence,
                self._next_revision(),
            )
        profile = self.profiles[snapshot.nominal_profile]
        effective = self.effective_envelope(snapshot)
        target = self._target_tier(request, profile)
        resident = self._resident_reuse(request, snapshot, target, effective)
        if resident is not None:
            return resident

        candidates = list(self.registry.models_for_role(request.role))
        transitioning = {
            item.model_id for item in snapshot.resident_models
            if item.task_owned and item.role is request.role
            and item.lifecycle_state in {ModelResidencyState.MODEL_LOADING, ModelResidencyState.MODEL_UNLOAD}
        }
        candidates = [item for item in candidates if item.model_id not in transitioning]
        if request.candidate_model_ids:
            allowed = set(request.candidate_model_ids)
            candidates = [item for item in candidates if item.model_id in allowed]
        candidates = [item for item in candidates if item.capability_class <= profile.maximum_burst_model_class]
        candidates.sort(
            key=lambda item: (
                item.capability_class <= target,
                min(item.capability_class, target),
                item.quality_class,
                _QUANT_QUALITY[item.quantization],
            ),
            reverse=True,
        )
        failures: list[str] = list(effective.reason_codes)
        if transitioning:
            failures.append("owned_model_transition_in_progress")
        for model in candidates:
            if model.capability_class > target:
                continue
            if model.capability_class > effective.effective_capability_class:
                failures.append(f"effective_cap_blocks:{model.model_id}")
                continue
            context = min(request.requested_context_tokens, model.context_range_tokens[1])
            contexts = [context]
            reduced = max(model.context_range_tokens[0], min(context, max(1024, context // 2)))
            if reduced < context:
                contexts.append(reduced)
            batches = [request.batch_size] + ([1] if request.batch_size > 1 else [])
            for path in self._path_order(model, request, snapshot, effective):
                for selected_context in contexts:
                    for batch in batches:
                        projection = model.project(
                            context_tokens=selected_context, batch_size=batch, path=path,
                            uncertainty_override_fraction=request.uncertainty_override_fraction,
                        )
                        combined = self._combined(projection, request.concurrent_projections)
                        fits, fit_reasons = self._fits(combined, snapshot)
                        if not fits:
                            failures.extend(fit_reasons)
                            continue
                        degraded = bool(
                            model.capability_class < target
                            or model.capability_class < request.minimum_quality
                            or selected_context < request.requested_context_tokens
                            or batch < request.batch_size
                        )
                        actions = [self._tier_action(model.capability_class)]
                        if path is ExecutionPath.CPU_ONLY:
                            actions.append(SelectionAction.USE_CPU_FALLBACK)
                        elif path is ExecutionPath.GPU_FULL:
                            actions.append(SelectionAction.USE_GPU_PATH)
                        else:
                            actions.append(SelectionAction.USE_HYBRID_PATH)
                        if selected_context < request.requested_context_tokens:
                            actions.append(SelectionAction.REDUCE_CONTEXT)
                        if batch < request.batch_size:
                            actions.append(SelectionAction.REDUCE_BATCH)
                        actions.append(SelectionAction.PRE_ADMISSION_ONLY)
                        reasons = ["projected_combined_demand_within_canonical_reserves"]
                        # Preserve the rejected stronger-path evidence.  It is
                        # needed by hysteresis to distinguish an aesthetic tier
                        # change from an immediate safety downgrade.
                        reasons.extend(tuple(dict.fromkeys(failures[-12:])))
                        if model.capability_class < target:
                            reasons.append("resource_driven_quality_tier_reduction")
                        if path is ExecutionPath.CPU_ONLY and model.gpu_preferred:
                            reasons.append("gpu_constrained_cpu_fallback")
                        return ModelSelectionDecision(
                            request.request_id,
                            SelectionStatus.REDUCE if degraded else SelectionStatus.ADMIT,
                            tuple(dict.fromkeys(actions)), model.model_id, model.capability_class,
                            path, projection, snapshot.nominal_profile,
                            effective.effective_capability_class, tuple(reasons), True,
                            snapshot.generation, snapshot.sample_sequence, self._next_revision(),
                        )

        local_unloadable = [
            item for item in snapshot.resident_models
            if item.task_owned and item.optional_background and not item.active
            and item.lifecycle_state is ModelResidencyState.MODEL_RESIDENT_IDLE
        ]
        if local_unloadable:
            adjusted = replace(
                snapshot,
                ram_available_bytes=min(
                    snapshot.ram_total_bytes,
                    snapshot.ram_available_bytes + sum(item.ram_bytes for item in local_unloadable),
                ),
                commit_headroom_bytes=min(
                    max(snapshot.ram_total_bytes * 2, snapshot.commit_headroom_bytes),
                    snapshot.commit_headroom_bytes + sum(item.ram_bytes for item in local_unloadable),
                ),
                vram_free_bytes=min(
                    snapshot.vram_total_bytes,
                    snapshot.vram_free_bytes + sum(item.vram_bytes for item in local_unloadable),
                ),
                resident_models=tuple(item for item in snapshot.resident_models if item not in local_unloadable),
            )
            retry_request = replace(request, session_key=f"{request.session_key}:after_local_unload")
            retry = self._propose_without_unload_retry(retry_request, adjusted)
            if retry.selected_model_id is not None:
                return replace(
                    retry,
                    request_id=request.request_id,
                    actions=(SelectionAction.UNLOAD_BACKGROUND_MODEL, *retry.actions),
                    reason_codes=("task_owned_optional_background_unload_required", *retry.reason_codes),
                    status=SelectionStatus.QUEUE if request.allow_queue else SelectionStatus.REJECT,
                    safe_pre_admission=False,  # Hypothetical release is not observed capacity.
                )

        failure_reasons = tuple(dict.fromkeys(failures[-20:] or ["no_registered_candidate_fits"]))
        if request.optional:
            return ModelSelectionDecision(
                request.request_id, SelectionStatus.REJECT,
                (SelectionAction.DISABLE_OPTIONAL_MODEL, SelectionAction.PRE_ADMISSION_ONLY),
                None, None, None, None, snapshot.nominal_profile,
                effective.effective_capability_class, failure_reasons, False,
                snapshot.generation, snapshot.sample_sequence, self._next_revision(),
            )
        if request.allow_queue:
            return ModelSelectionDecision(
                request.request_id, SelectionStatus.QUEUE,
                (SelectionAction.QUEUE, SelectionAction.DEFER, SelectionAction.PRE_ADMISSION_ONLY),
                None, None, None, None, snapshot.nominal_profile,
                effective.effective_capability_class, failure_reasons, False,
                snapshot.generation, snapshot.sample_sequence, self._next_revision(),
            )
        return ModelSelectionDecision(
            request.request_id, SelectionStatus.REJECT, (SelectionAction.PRE_ADMISSION_ONLY,),
            None, None, None, None, snapshot.nominal_profile,
            effective.effective_capability_class, failure_reasons, False,
            snapshot.generation, snapshot.sample_sequence, self._next_revision(),
        )

    def _propose_without_unload_retry(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
    ) -> ModelSelectionDecision:
        # The retry snapshot contains no unloadable residents, so recursion is bounded.
        return self._propose(request, snapshot)

    @staticmethod
    def _immediate_safety(decision: ModelSelectionDecision, snapshot: RuntimeResourceSnapshot) -> bool:
        safety_tokens = (
            "ram:", "vram:", "thermal_", "severe_paging", "provider_or_device",
            "stale_provider", "reserve_consumes", "headroom_critical",
            "projected_cpu", "projected_gpu",
        )
        return bool(
            decision.status in {SelectionStatus.QUEUE, SelectionStatus.REJECT}
            or snapshot.thermal_state in {
                ThermalState.SOFT_DERAMP, ThermalState.PROTECTIVE_SHEDDING,
                ThermalState.ABORT, ThermalState.TELEMETRY_DEGRADED,
                ThermalState.TELEMETRY_UNAVAILABLE,
            }
            or any(token in reason for reason in decision.reason_codes for token in safety_tokens)
        )

    def _apply_hysteresis(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
        proposed: ModelSelectionDecision,
    ) -> ModelSelectionDecision:
        state = self._hysteresis.setdefault(request.session_key, _HysteresisState())
        current = state.current
        if not proposed.safe_pre_admission:
            state.current = proposed
            state.degradation_streak = state.recovery_streak = 0
            return proposed  # A prior safe plan cannot satisfy pending release/currentness.
        if proposed.selected_capability_class is None:
            if self._immediate_safety(proposed, snapshot):
                state.current = proposed
            return proposed
        if current is None or current.selected_capability_class is None:
            state.current = proposed
            state.residency_samples = 1
            return proposed
        state.residency_samples += 1
        if state.cooldown_samples > 0:
            state.cooldown_samples -= 1
        current_tier = current.selected_capability_class
        proposed_tier = proposed.selected_capability_class
        if proposed_tier == current_tier:
            state.degradation_streak = 0
            state.recovery_streak = 0
            state.current = proposed
            return proposed
        if proposed_tier < current_tier:
            state.recovery_streak = 0
            state.degradation_streak += 1
            immediate = self._immediate_safety(proposed, snapshot)
            if immediate or state.degradation_streak >= self.degradation_samples:
                state.current = proposed
                state.degradation_streak = 0
                state.residency_samples = 1
                state.cooldown_samples = self.cooldown_samples
                return proposed
            return replace(
                current, request_id=request.request_id,
                actions=(SelectionAction.HOLD_CURRENT_MODEL, SelectionAction.DOWNGRADE_PENDING_HYSTERESIS, SelectionAction.PRE_ADMISSION_ONLY),
                reason_codes=("transient_degradation_waiting_for_hysteresis",),
                snapshot_generation=snapshot.generation, snapshot_sequence=snapshot.sample_sequence,
                decision_revision=self._next_revision(),
            )
        state.degradation_streak = 0
        if not self.effective_envelope(snapshot).promotion_headroom_stable:
            state.recovery_streak = 0
        else:
            state.recovery_streak += 1
        if (
            state.recovery_streak >= self.promotion_samples
            and state.residency_samples >= self.minimum_residency_samples
            and state.cooldown_samples == 0
        ):
            state.current = proposed
            state.recovery_streak = 0
            state.residency_samples = 1
            state.cooldown_samples = self.cooldown_samples
            return proposed
        return replace(
            current, request_id=request.request_id,
            actions=(SelectionAction.HOLD_CURRENT_MODEL, SelectionAction.PROMOTION_PENDING_HYSTERESIS, SelectionAction.PRE_ADMISSION_ONLY),
            reason_codes=("sustained_recovery_required_before_promotion",),
            snapshot_generation=snapshot.generation, snapshot_sequence=snapshot.sample_sequence,
            decision_revision=self._next_revision(),
        )

    def select(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
        *, apply_hysteresis: bool = True,
    ) -> ModelSelectionDecision:
        with self._lock:
            proposed = self._propose(request, snapshot)
            if not apply_hysteresis:
                return proposed
            return self._apply_hysteresis(request, snapshot, proposed)


@dataclass(frozen=True)
class AdmissionReservation:
    reservation_id: str
    owner_request_id: str
    projection: ResourceProjection
    generation: int
    sequence: int


class ModelAdmissionCoordinator:
    """Atomic combined-demand reservations with exactly-once finality."""

    def __init__(self, selector: ResourceEnvelopeSelector) -> None:
        self.selector = selector
        self._lock = threading.RLock()
        self._counter = 0
        self._reservations: dict[str, AdmissionReservation] = {}
        self._terminal: dict[str, str] = {}
        self._cancelled_owners: set[str] = set()
        self._latest_snapshot: tuple[int, int] = (0, 0)

    def active_reservations(self) -> tuple[AdmissionReservation, ...]:
        with self._lock:
            return tuple(self._reservations.values())

    def admit(
        self, request: ModelSelectionRequest, snapshot: RuntimeResourceSnapshot,
    ) -> tuple[ModelSelectionDecision, AdmissionReservation | None]:
        with self._lock:
            if request.request_id in self._cancelled_owners:
                decision = ModelSelectionDecision(
                    request.request_id, SelectionStatus.REJECT,
                    (SelectionAction.DEFER, SelectionAction.PRE_ADMISSION_ONLY),
                    None, None, None, None, snapshot.nominal_profile,
                    ModelCapabilityClass.TINY,
                    ("request_cancelled_before_or_during_admission",), False,
                    snapshot.generation, snapshot.sample_sequence,
                    self.selector._next_revision(),
                )
                return decision, None
            observed = (snapshot.generation, snapshot.sample_sequence)
            if observed < self._latest_snapshot:
                decision = ModelSelectionDecision(
                    request.request_id, SelectionStatus.QUEUE,
                    (SelectionAction.QUEUE, SelectionAction.PRE_ADMISSION_ONLY),
                    None, None, None, None, snapshot.nominal_profile, ModelCapabilityClass.TINY,
                    ("stale_resource_snapshot",), False, snapshot.generation,
                    snapshot.sample_sequence, self.selector._next_revision(),
                )
                return decision, None
            if self._latest_snapshot != (0, 0) and observed[0] > self._latest_snapshot[0]:
                for reservation_id, reservation in tuple(self._reservations.items()):
                    if reservation.generation < observed[0]:
                        self.finalize(
                            reservation_id,
                            outcome="PROVIDER_GENERATION_CHANGED",
                        )
            self._latest_snapshot = max(self._latest_snapshot, observed)
            pending = tuple(item.projection for item in self._reservations.values())
            coordinated = replace(
                request,
                concurrent_projections=(*request.concurrent_projections, *pending),
                session_key=f"coordinator:{request.request_id}",
            )
            decision = self.selector.select(coordinated, snapshot, apply_hysteresis=False)
            if decision.selected_model_id is None or decision.projected_resources is None:
                return replace(decision, request_id=request.request_id), None
            if (not decision.safe_pre_admission
                    or SelectionAction.UNLOAD_BACKGROUND_MODEL in decision.actions):
                return replace(decision, request_id=request.request_id,
                    status=SelectionStatus.QUEUE if request.allow_queue else SelectionStatus.REJECT,
                    safe_pre_admission=False,
                    reason_codes=(*decision.reason_codes,
                        "reclamation_confirmation_required_before_reservation")), None
            self._counter += 1
            reservation = AdmissionReservation(
                f"model_reservation_{self._counter:08d}", request.request_id,
                decision.projected_resources, snapshot.generation, snapshot.sample_sequence,
            )
            self._reservations[reservation.reservation_id] = reservation
            return replace(decision, request_id=request.request_id), reservation

    def finalize(self, reservation_id: str, *, outcome: str) -> bool:
        with self._lock:
            if reservation_id in self._terminal:
                return False
            reservation = self._reservations.pop(reservation_id, None)
            if reservation is None:
                return False
            self._terminal[reservation_id] = outcome
            return True

    def cancel_owner_once(self, owner_request_id: str) -> int:
        with self._lock:
            self._cancelled_owners.add(owner_request_id)
            targets = [
                reservation.reservation_id for reservation in self._reservations.values()
                if reservation.owner_request_id == owner_request_id
            ]
            completed = 0
            for reservation_id in targets:
                if self.finalize(reservation_id, outcome="CANCELLED"):
                    completed += 1
            return completed

    def cancel_all_once(self) -> int:
        """Cancel every reservation and fence each owner against late admission."""

        with self._lock:
            owners = {item.owner_request_id for item in self._reservations.values()}
            self._cancelled_owners.update(owners)
            completed = 0
            for reservation_id in tuple(self._reservations):
                if self.finalize(reservation_id, outcome="CANCELLED"):
                    completed += 1
            return completed

    def terminal_outcome(self, reservation_id: str) -> str | None:
        with self._lock:
            return self._terminal.get(reservation_id)
