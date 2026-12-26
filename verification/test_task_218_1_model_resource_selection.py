# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import inspect
from pathlib import Path

import pytest

from core.model_resource_catalog import (
    classify_nominal_profile,
    default_contention_overlays,
    default_hardware_profiles,
    default_portfolio_templates,
    representative_model_catalog,
)
from core.model_resource_selection import (
    ModelAdmissionCoordinator,
    ModelRegistry,
    ResourceEnvelopeSelector,
)
from schemas.model_resource_schema import (
    ResidentModel,
    ContentionVolatility,
    ExecutionPath,
    GIB,
    GpuThermalState,
    LatencyRequirement,
    ModelAdapterRegistration,
    ModelCapabilityClass,
    ModelResidencyState,
    ModelRole,
    ModelSelectionRequest,
    ResourceProvenance,
    ResidentModel,
    RuntimeResourceSnapshot,
    SelectionAction,
    SelectionStatus,
    TaskComplexity,
    ThermalState,
    WorkloadPriority,
)


PROFILE_CAPACITY = {
    "PROFILE_1_MINIMUM": (4, .20, 12, False, 0.0, 0),
    "PROFILE_2_LOW_BALANCED": (8, .35, 20, True, .30, 6),
    "PROFILE_3_MID_BALANCED": (12, .52, 32, True, .52, 10),
    "PROFILE_4_CPU_HEAVY_GPU_LIGHT": (24, .90, 64, True, .30, 6),
    "PROFILE_5_GPU_HEAVY_CPU_LIGHT": (8, .42, 48, True, .90, 18),
    "PROFILE_6_HIGH_BALANCED": (24, .92, 64, True, .90, 18),
    "PROFILE_7_WORKSTATION": (48, 1.20, 128, True, 1.30, 48),
}


def runtime(
    profile: str = "PROFILE_6_HIGH_BALANCED", *, mode: str = "idle",
    sequence: int = 1,
) -> RuntimeResourceSnapshot:
    cpu_count, throughput, ram_gib, has_gpu, gpu_class, vram_gib = PROFILE_CAPACITY[profile]
    if mode == "idle":
        cpu_available, gpu_available = 92.0, 94.0
        ram_available = int(ram_gib * .86 * GIB)
        vram_free = int(vram_gib * .90 * GIB)
        thermal = ThermalState.NORMAL
        gpu_thermal = GpuThermalState.NORMAL
        overlay = default_contention_overlays()["NO_EXTERNAL_LOAD"].materialize()
    elif mode == "moderate":
        cpu_available, gpu_available = 52.0, 48.0
        ram_available = int(ram_gib * .58 * GIB)
        vram_free = int(vram_gib * .52 * GIB)
        thermal = ThermalState.WARM_OBSERVE
        gpu_thermal = GpuThermalState.WARM_OBSERVE
        overlay = default_contention_overlays()["BACKGROUND_MULTITASKING"].materialize(level="typical")
    else:
        cpu_available, gpu_available = 18.0, 12.0
        ram_available = int(ram_gib * .28 * GIB)
        vram_free = int(vram_gib * .20 * GIB)
        thermal = ThermalState.SOFT_DERAMP
        gpu_thermal = GpuThermalState.SOFT_DERAMP
        overlay = default_contention_overlays()["GAME_HEAVY_GPU_VRAM"].materialize(
            level="high", volatility=ContentionVolatility.RISING
        )
    return RuntimeResourceSnapshot(
        nominal_profile=profile,
        logical_cpu_count=cpu_count,
        cpu_relative_throughput=throughput,
        cpu_available_percent=cpu_available,
        ram_total_bytes=ram_gib * GIB,
        ram_available_bytes=ram_available,
        commit_headroom_bytes=ram_available,
        gpu_available=has_gpu,
        gpu_compute_class=gpu_class,
        gpu_available_percent=gpu_available if has_gpu else 0.0,
        vram_total_bytes=vram_gib * GIB,
        vram_free_bytes=vram_free if has_gpu else 0,
        shared_memory_bytes=8 * GIB if has_gpu else 0,
        thermal_state=thermal,
        gpu_thermal_state=gpu_thermal,
        provider_healthy=True,
        provider_fresh=True,
        device_healthy=True,
        sample_sequence=sequence,
        external_contention=overlay,
    )


def request(
    request_id: str = "request", *, role: ModelRole = ModelRole.TEXT_PLANNER,
    complexity: TaskComplexity = TaskComplexity.NORMAL,
    minimum: ModelCapabilityClass = ModelCapabilityClass.TINY,
    context: int = 2048, batch: int = 1, session: str | None = None,
) -> ModelSelectionRequest:
    return ModelSelectionRequest(
        request_id=request_id,
        role=role,
        task_complexity=complexity,
        minimum_quality=minimum,
        requested_context_tokens=context,
        batch_size=batch,
        latency_requirement=LatencyRequirement.INTERACTIVE,
        priority=WorkloadPriority.FOREGROUND_INTERACTIVE,
        session_key=session or request_id,
    )


@pytest.fixture
def selector() -> ResourceEnvelopeSelector:
    return ResourceEnvelopeSelector(ModelRegistry(representative_model_catalog()))




def test_profile_catalog_has_exact_required_capability_families() -> None:
    profiles = default_hardware_profiles()
    assert tuple(profiles) == tuple(PROFILE_CAPACITY)
    assert len(profiles) == 7
    for profile in profiles.values():
        assert profile.minimum_supported_model_class <= profile.preferred_model_class
        assert profile.preferred_model_class <= profile.maximum_burst_model_class
        assert profile.multi_model_concurrency_range[0] >= 1


def test_catalog_covers_roles_quantization_and_uncertainty() -> None:
    catalog = representative_model_catalog()
    assert len(catalog) == 44
    assert set(item.role for item in catalog) == set(ModelRole)
    planner_quants = {item.quantization for item in catalog if item.role is ModelRole.TEXT_PLANNER}
    assert len(planner_quants) == 4
    for model in catalog:
        assert model.uncertainty_margin_fraction >= .20
        assert ResourceProvenance.ESTIMATED_RANGE in model.provenance
        assert model.weight_storage_bytes.minimum < model.weight_storage_bytes.peak


def test_future_adapter_registration_and_residency_lifecycle_are_explicit() -> None:
    configs = tuple(
        item for item in representative_model_catalog()
        if item.role is ModelRole.TEXT_PLANNER
        and item.capability_class is ModelCapabilityClass.SMALL
    )[:2]
    registration = ModelAdapterRegistration(
        model_id="future-adapter-small-planner",
        role=ModelRole.TEXT_PLANNER,
        capability_class=ModelCapabilityClass.SMALL,
        quality_class=ModelCapabilityClass.SMALL,
        supported_quantizations=tuple(item.quantization for item in configs),
        supported_contexts=(1024, 2048, 4096),
        cpu_support=True,
        gpu_support=True,
        hybrid_support=True,
        resource_envelopes=configs,
        load_cost_class="MEDIUM",
        unload_cost_class="LOW",
    )
    registry = ModelRegistry()
    assert registry.register_adapter(registration) == tuple(item.model_id for item in configs)
    assert set(ModelResidencyState) == {
        ModelResidencyState.MODEL_LOADING,
        ModelResidencyState.MODEL_RESIDENT_IDLE,
        ModelResidencyState.MODEL_ACTIVE_INFERENCE,
        ModelResidencyState.MODEL_CONTEXT_GROWTH,
        ModelResidencyState.MODEL_UNLOAD,
    }


def test_generic_policy_contains_no_model_or_device_vendor_identity() -> None:
    root = Path(__file__).resolve().parents[1]
    text = "\n".join(
        (root / name).read_text(encoding="utf-8").lower()
        for name in ("core/model_resource_catalog.py", "core/model_resource_selection.py")
    )
    for forbidden in ("qwen", "mistral", "whisper", "paddle", "bge", "rtx", "nvidia", "amd"):
        assert forbidden not in text


def test_overlays_and_portfolios_cover_required_matrix() -> None:
    overlays = default_contention_overlays()
    portfolios = default_portfolio_templates()
    assert len(overlays) >= 15
    assert len(portfolios) >= 8
    assert all(item.materialize().externally_owned for item in overlays.values())
    assert max(item.simultaneous_model_demands for item in portfolios.values()) >= 4


@pytest.mark.parametrize("profile", tuple(PROFILE_CAPACITY))
def test_every_profile_has_same_profile_min_preferred_max_behavior(
    selector: ResourceEnvelopeSelector, profile: str,
) -> None:
    idle = selector.select(
        request(f"{profile}:idle", complexity=TaskComplexity.HIGH_QUALITY),
        runtime(profile, mode="idle"), apply_hysteresis=False,
    )
    moderate = selector.select(
        request(f"{profile}:moderate", complexity=TaskComplexity.HIGH_QUALITY),
        runtime(profile, mode="moderate"), apply_hysteresis=False,
    )
    heavy = selector.select(
        request(f"{profile}:heavy", complexity=TaskComplexity.HIGH_QUALITY),
        runtime(profile, mode="heavy"), apply_hysteresis=False,
    )
    maximum = default_hardware_profiles()[profile].maximum_burst_model_class
    if idle.selected_capability_class is not None:
        assert idle.selected_capability_class <= maximum
    if moderate.selected_capability_class is not None and idle.selected_capability_class is not None:
        assert moderate.selected_capability_class <= idle.selected_capability_class
    if heavy.selected_capability_class is not None and moderate.selected_capability_class is not None:
        assert heavy.selected_capability_class <= moderate.selected_capability_class
    assert heavy.status in {SelectionStatus.REDUCE, SelectionStatus.QUEUE, SelectionStatus.REJECT}
    assert SelectionAction.PRE_ADMISSION_ONLY in heavy.actions


def test_task_quality_changes_tier_without_always_selecting_largest(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = runtime("PROFILE_7_WORKSTATION")
    light = selector.select(request("light", complexity=TaskComplexity.LIGHT), snap, apply_hysteresis=False)
    complex_decision = selector.select(request("complex", complexity=TaskComplexity.COMPLEX), snap, apply_hysteresis=False)
    assert light.selected_capability_class is not None
    assert complex_decision.selected_capability_class is not None
    assert light.selected_capability_class < complex_decision.selected_capability_class
    assert complex_decision.selected_capability_class <= ModelCapabilityClass.LARGE


def test_background_priority_does_not_outrank_foreground_quality(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = runtime("PROFILE_7_WORKSTATION")
    foreground = selector.select(
        replace(
            request("foreground", complexity=TaskComplexity.HIGH_QUALITY),
            priority=WorkloadPriority.FOREGROUND_INTERACTIVE,
        ),
        snap,
        apply_hysteresis=False,
    )
    background = selector.select(
        replace(
            request("background", complexity=TaskComplexity.HIGH_QUALITY),
            priority=WorkloadPriority.BACKGROUND_RETRIEVAL,
            latency_requirement=LatencyRequirement.BACKGROUND_BATCH,
            optional=True,
        ),
        snap,
        apply_hysteresis=False,
    )
    assert foreground.selected_capability_class is not None
    assert background.selected_capability_class is not None
    assert background.selected_capability_class <= foreground.selected_capability_class


def test_strong_machine_game_contention_changes_path_or_tier(
    selector: ResourceEnvelopeSelector,
) -> None:
    idle = selector.select(request("idle", complexity=TaskComplexity.COMPLEX), runtime(), apply_hysteresis=False)
    game = selector.select(request("game", complexity=TaskComplexity.COMPLEX), runtime(mode="heavy"), apply_hysteresis=False)
    assert idle.selected_model_id is not None
    assert game.selected_capability_class is None or game.selected_capability_class < idle.selected_capability_class
    assert game.execution_path is not ExecutionPath.GPU_FULL


def test_cpu_and_gpu_asymmetry_selects_provider_neutral_paths(
    selector: ResourceEnvelopeSelector,
) -> None:
    gpu_heavy = runtime("PROFILE_5_GPU_HEAVY_CPU_LIGHT")
    gpu_decision = selector.select(request("gpu", complexity=TaskComplexity.COMPLEX), gpu_heavy, apply_hysteresis=False)
    assert gpu_decision.execution_path in {ExecutionPath.GPU_FULL, ExecutionPath.HYBRID, ExecutionPath.GPU_PARTIAL_OFFLOAD}
    cpu_heavy = runtime("PROFILE_4_CPU_HEAVY_GPU_LIGHT")
    cpu_decision = selector.select(request("cpu", complexity=TaskComplexity.COMPLEX), cpu_heavy, apply_hysteresis=False)
    assert cpu_decision.execution_path in {ExecutionPath.CPU_ONLY, ExecutionPath.HYBRID}


def test_low_host_ram_blocks_gpu_model_before_allocation(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = replace(
        runtime("PROFILE_5_GPU_HEAVY_CPU_LIGHT"),
        ram_available_bytes=3 * GIB,
        commit_headroom_bytes=3 * GIB,
    )
    decision = selector.select(
        request("low-ram", role=ModelRole.VISION, complexity=TaskComplexity.COMPLEX,
                minimum=ModelCapabilityClass.STRONG),
        snap, apply_hysteresis=False,
    )
    assert decision.status in {SelectionStatus.REDUCE, SelectionStatus.QUEUE, SelectionStatus.REJECT}
    assert decision.selected_capability_class is None or decision.selected_capability_class < ModelCapabilityClass.STRONG
    assert SelectionAction.PRE_ADMISSION_ONLY in decision.actions


def test_thermal_authority_overrides_workstation_profile(
    selector: ResourceEnvelopeSelector,
) -> None:
    hot = replace(
        runtime("PROFILE_7_WORKSTATION"),
        thermal_state=ThermalState.PROTECTIVE_SHEDDING,
        gpu_thermal_state=GpuThermalState.PROTECTIVE_SHEDDING,
    )
    effective = selector.effective_envelope(hot)
    assert effective.effective_capability_class is ModelCapabilityClass.TINY
    assert not effective.gpu_new_load_allowed
    decision = selector.select(request("hot", complexity=TaskComplexity.HIGH_QUALITY), hot, apply_hysteresis=False)
    assert decision.selected_capability_class in {None, ModelCapabilityClass.TINY}


def test_external_resources_never_become_task_owned_or_killable(
    selector: ResourceEnvelopeSelector,
) -> None:
    decision = selector.select(request("external"), runtime(mode="heavy"), apply_hysteresis=False)
    serialized = str(decision.to_dict()).lower()
    assert "kill" not in serialized and "terminate" not in serialized
    assert all("external" not in action.value.lower() for action in decision.actions)
    assert runtime(mode="heavy").external_contention.externally_owned


def test_context_batch_and_uncertainty_are_admission_inputs(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = runtime("PROFILE_3_MID_BALANCED", mode="moderate")
    small = selector.select(request("small", context=1024, batch=1), snap, apply_hysteresis=False)
    expanded = selector.select(
        replace(request("expanded", context=32768, batch=4), uncertainty_override_fraction=.30),
        snap, apply_hysteresis=False,
    )
    if small.projected_resources and expanded.projected_resources:
        assert expanded.projected_resources.ram_bytes >= small.projected_resources.ram_bytes
    assert expanded.status in {SelectionStatus.ADMIT, SelectionStatus.REDUCE, SelectionStatus.QUEUE}
    if expanded.projected_resources:
        assert expanded.projected_resources.uncertainty_fraction >= .30


def test_resident_model_is_reused_before_duplicate_load(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = runtime("PROFILE_6_HIGH_BALANCED")
    initial = selector.select(request("initial"), snap, apply_hysteresis=False)
    assert initial.projected_resources is not None and initial.selected_model_id is not None
    resident = replace(
        snap,
        resident_models=(
            ResidentModel(
                initial.selected_model_id, ModelRole.TEXT_PLANNER,
                initial.selected_capability_class, initial.execution_path,
                initial.projected_resources.ram_bytes,
                initial.projected_resources.vram_bytes,
                active=True,
            ),
        ),
    )
    reused = selector.select(request("reused"), resident, apply_hysteresis=False)
    assert reused.selected_model_id == initial.selected_model_id
    assert SelectionAction.REUSE_ALREADY_LOADED_MODEL in reused.actions
    assert reused.projected_resources.ram_bytes <= initial.projected_resources.ram_bytes


def test_foreground_vision_can_unload_only_task_owned_optional_verifier(
    selector: ResourceEnvelopeSelector,
) -> None:
    snap = replace(
        runtime("PROFILE_3_MID_BALANCED"),
        ram_available_bytes=5 * GIB,
        commit_headroom_bytes=5 * GIB,
        vram_free_bytes=2 * GIB,
        resident_models=(ResidentModel(
            "verifier_medium_practical_q4",
            ModelRole.VERIFIER_CRITIC,
            ModelCapabilityClass.SMALL,
            ExecutionPath.GPU_FULL,
            12 * GIB,
            8 * GIB,
            task_owned=True,
            optional_background=True,
            active=False,
        ),),
    )
    vision = replace(
        request(
            "foreground-vision",
            role=ModelRole.VISION,
            complexity=TaskComplexity.COMPLEX,
            minimum=ModelCapabilityClass.MEDIUM,
        ),
        candidate_model_ids=("vision_balanced_q4",),
    )
    decision = selector.select(vision, snap, apply_hysteresis=False)
    assert decision.selected_model_id == "vision_balanced_q4"
    assert SelectionAction.UNLOAD_BACKGROUND_MODEL in decision.actions
    assert "task_owned_optional_background_unload_required" in decision.reason_codes


def test_hysteresis_requires_sustained_recovery_and_avoids_thrash(
    selector: ResourceEnvelopeSelector,
) -> None:
    session = "trajectory"
    heavy = runtime("PROFILE_6_HIGH_BALANCED", mode="heavy", sequence=1)
    first = selector.select(request("h1", complexity=TaskComplexity.COMPLEX, session=session), heavy)
    idle_results = [
        selector.select(
            request(f"i{index}", complexity=TaskComplexity.COMPLEX, session=session),
            runtime("PROFILE_6_HIGH_BALANCED", mode="idle", sequence=index + 2),
        )
        for index in range(4)
    ]
    assert SelectionAction.PROMOTION_PENDING_HYSTERESIS in idle_results[0].actions or first.selected_capability_class is None
    if first.selected_capability_class is not None:
        assert idle_results[-1].selected_capability_class >= first.selected_capability_class
    alternating = []
    for index in range(8):
        mode = "moderate" if index % 2 else "idle"
        alternating.append(selector.select(
            request(f"a{index}", complexity=TaskComplexity.COMPLEX, session="anti-thrash"),
            runtime("PROFILE_6_HIGH_BALANCED", mode=mode, sequence=20 + index),
        ).selected_capability_class)
    switches = sum(a != b for a, b in zip(alternating, alternating[1:]))
    assert switches <= 3


def test_local_learning_never_collapses_generic_peak_after_one_sample() -> None:
    registry = ModelRegistry(representative_model_catalog())
    model = registry.get("planner_small_practical_q4")
    generic = model.project(context_tokens=2048, batch_size=1, path=ExecutionPath.CPU_ONLY)
    light = replace(generic, ram_bytes=generic.ram_bytes // 4, cpu_percent=5.0)
    status = registry.record_local_observation(
        model_id=model.model_id, machine_fingerprint="machine-a", runtime_id="runtime-a",
        projection=light,
    )
    assert not status["eligible_to_refine_typical"]
    assert registry.conservative_local_projection(
        model_id=model.model_id, machine_fingerprint="machine-a", runtime_id="runtime-a",
        generic=generic,
    ) == generic
    for _ in range(4):
        registry.record_local_observation(
            model_id=model.model_id, machine_fingerprint="machine-a", runtime_id="runtime-a",
            projection=light,
        )
    refined = registry.conservative_local_projection(
        model_id=model.model_id, machine_fingerprint="machine-a", runtime_id="runtime-a",
        generic=generic,
    )
    assert refined.ram_bytes >= int(generic.ram_bytes * .90)


def test_atomic_coordinator_combines_concurrent_demand_and_exactly_once_finality(
    selector: ResourceEnvelopeSelector,
) -> None:
    coordinator = ModelAdmissionCoordinator(selector)
    snap = runtime("PROFILE_6_HIGH_BALANCED")

    def admit(index: int):
        return coordinator.admit(
            request(f"race-{index}", role=(ModelRole.STT if index == 0 else ModelRole.TEXT_PLANNER)),
            replace(snap, sample_sequence=100),
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(admit, range(4)))
    reservations = [reservation for _, reservation in results if reservation is not None]
    assert 1 <= len(reservations) <= 4
    assert len({item.reservation_id for item in reservations}) == len(reservations)
    for reservation in reservations:
        assert coordinator.finalize(reservation.reservation_id, outcome="COMPLETE")
        assert not coordinator.finalize(reservation.reservation_id, outcome="DUPLICATE")
        assert coordinator.terminal_outcome(reservation.reservation_id) == "COMPLETE"
    assert not coordinator.active_reservations()


def test_coordinator_rejects_stale_snapshot_and_generation() -> None:
    selector = ResourceEnvelopeSelector(ModelRegistry(representative_model_catalog()))
    coordinator = ModelAdmissionCoordinator(selector)
    snap = runtime(sequence=10)
    coordinator.admit(request("new"), snap)
    stale, reservation = coordinator.admit(request("stale"), replace(snap, sample_sequence=9))
    assert reservation is None
    assert "stale_resource_snapshot" in stale.reason_codes
    generation, reservation = coordinator.admit(
        replace(request("generation"), expected_generation=2), snap
    )
    assert reservation is None
    assert "stale_provider_generation" in generation.reason_codes


@pytest.mark.parametrize(
    ("boundary", "below_values", "above_values", "expected_below", "expected_above"),
    (
        ("minimum_to_low", (3, .19, 11.9, False, 0.0, 0), (4, .20, 12, False, 0.0, 0), "PROFILE_1_MINIMUM", "PROFILE_2_LOW_BALANCED"),
        ("low_to_mid", (8, .40, 23.9, True, .50, 8), (8, .40, 24, True, .50, 8), "PROFILE_2_LOW_BALANCED", "PROFILE_3_MID_BALANCED"),
        ("mid_to_cpu_heavy", (11, .61, 40, False, 0.0, 0), (12, .62, 40, False, 0.0, 0), "PROFILE_3_MID_BALANCED", "PROFILE_4_CPU_HEAVY_GPU_LIGHT"),
        ("low_to_gpu_heavy", (6, .30, 23.9, True, .68, 8), (6, .30, 24, True, .68, 8), "PROFILE_2_LOW_BALANCED", "PROFILE_5_GPU_HEAVY_CPU_LIGHT"),
        ("gpu_heavy_to_high", (15, .64, 64, True, .90, 16), (16, .65, 64, True, .90, 16), "PROFILE_5_GPU_HEAVY_CPU_LIGHT", "PROFILE_6_HIGH_BALANCED"),
        ("high_to_workstation", (23, .81, 128, True, .90, 48), (24, .82, 128, True, .90, 48), "PROFILE_6_HIGH_BALANCED", "PROFILE_7_WORKSTATION"),
    ),
)
def test_every_representative_profile_boundary_is_advisory_and_continuous(
    selector: ResourceEnvelopeSelector,
    boundary: str,
    below_values: tuple[int, float, float, bool, float, int],
    above_values: tuple[int, float, float, bool, float, int],
    expected_below: str,
    expected_above: str,
) -> None:
    def snapshot(values, sequence: int) -> RuntimeResourceSnapshot:
        cpu_count, throughput, ram_gib, has_gpu, gpu_class, vram_gib = values
        ram_total = int(ram_gib * GIB)
        vram_total = int(vram_gib * GIB)
        profile = classify_nominal_profile(
            logical_cpu_count=cpu_count,
            cpu_relative_throughput=throughput,
            ram_total_bytes=ram_total,
            gpu_available=has_gpu,
            gpu_compute_class=gpu_class,
            vram_total_bytes=vram_total,
        )
        return RuntimeResourceSnapshot(
            nominal_profile=profile,
            logical_cpu_count=cpu_count,
            cpu_relative_throughput=throughput,
            cpu_available_percent=82.0,
            ram_total_bytes=ram_total,
            ram_available_bytes=int(ram_total * .75),
            commit_headroom_bytes=int(ram_total * .75),
            gpu_available=has_gpu,
            gpu_compute_class=gpu_class,
            gpu_available_percent=85.0 if has_gpu else 0.0,
            vram_total_bytes=vram_total,
            vram_free_bytes=int(vram_total * .78) if has_gpu else 0,
            shared_memory_bytes=8 * GIB if has_gpu else 0,
            thermal_state=ThermalState.NORMAL,
            gpu_thermal_state=GpuThermalState.NORMAL,
            provider_healthy=True,
            provider_fresh=True,
            device_healthy=True,
            sample_sequence=sequence,
            external_contention=default_contention_overlays()["NO_EXTERNAL_LOAD"].materialize(),
        )

    below_snapshot = snapshot(below_values, 1)
    above_snapshot = snapshot(above_values, 2)
    assert below_snapshot.nominal_profile == expected_below, boundary
    assert above_snapshot.nominal_profile == expected_above, boundary
    below_decision = selector.select(
        request(f"{boundary}-below", complexity=TaskComplexity.COMPLEX),
        below_snapshot,
        apply_hysteresis=False,
    )
    above_decision = selector.select(
        request(f"{boundary}-above", complexity=TaskComplexity.COMPLEX),
        above_snapshot,
        apply_hysteresis=False,
    )
    if below_decision.selected_capability_class is not None and above_decision.selected_capability_class is not None:
        assert abs(int(above_decision.selected_capability_class) - int(below_decision.selected_capability_class)) <= 1
