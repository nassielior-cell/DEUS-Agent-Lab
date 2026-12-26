# SPDX-License-Identifier: MPL-2.0
"""Generic capability profiles, contention overlays, and resource envelopes.

This module is production-safe reference policy.  It contains no vendor model
names, device identities, benchmark IDs, or current-machine assumptions.  The
validation program records which public sources anchor each normalized class.
"""

from __future__ import annotations

from schemas.model_resource_schema import (
    AgentPortfolioTemplate,
    ConfidenceLevel,
    ContentionVolatility,
    ExecutionPath,
    ExternalContentionOverlay,
    GIB,
    HardwareCapabilityProfile,
    MIB,
    ModelCapabilityClass,
    ModelResourceEnvelope,
    ModelRole,
    PercentRange,
    QuantizationClass,
    ResourceProvenance,
    ResourceRange,
    UtilizationEnvelope,
)


def _rr(typical: int, *, low: float = 0.82, high: float = 1.22, peak: float = 1.42) -> ResourceRange:
    return ResourceRange(
        int(typical * low), typical, int(typical * high), int(typical * peak)
    )


def _util(cpu_or_gpu: str, tier: ModelCapabilityClass) -> UtilizationEnvelope:
    rank = int(tier)
    if cpu_or_gpu == "cpu":
        normal = (4 + 7 * rank, 16 + 10 * rank)
        medium = (15 + 8 * rank, 38 + 12 * rank)
        peak = (30 + 10 * rank, min(100, 66 + 10 * rank))
    else:
        normal = (8 + 7 * rank, 28 + 9 * rank)
        medium = (28 + 8 * rank, 55 + 10 * rank)
        peak = (52 + 7 * rank, min(100, 82 + 5 * rank))
    return UtilizationEnvelope(
        PercentRange(0.0, min(8.0, 2.0 + rank)),
        PercentRange(float(normal[0]), float(min(100, normal[1]))),
        PercentRange(float(medium[0]), float(min(100, medium[1]))),
        PercentRange(float(peak[0]), float(min(100, peak[1]))),
    )


def default_hardware_profiles() -> dict[str, HardwareCapabilityProfile]:
    profiles = (
        HardwareCapabilityProfile(
            "PROFILE_1_MINIMUM", (2, 8), (0.10, 0.35), (8 * GIB, 16 * GIB),
            (0.0, 0.25), (0, 4 * GIB), True, "LIMITED_OR_PASSIVE",
            "BASIC_OR_PARTIAL", ModelCapabilityClass.TINY, ModelCapabilityClass.TINY,
            ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.MEDIUM, (ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL),
            None, (1, 1),
            ("tight RAM reserve", "GPU may be absent", "large contexts require reduction"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_2_LOW_BALANCED", (4, 12), (0.20, 0.48), (12 * GIB, 28 * GIB),
            (0.0, 0.45), (0, 8 * GIB), True, "BASIC_ACTIVE",
            "PARTIAL_TO_NORMAL", ModelCapabilityClass.TINY, ModelCapabilityClass.TINY,
            ModelCapabilityClass.SMALL, ModelCapabilityClass.MEDIUM, ModelCapabilityClass.MEDIUM,
            ModelCapabilityClass.STRONG, (ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL),
            (ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL), (1, 2),
            ("moderate models usually need Q4 or aggressive quantization", "limited concurrency"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_3_MID_BALANCED", (8, 20), (0.35, 0.70), (24 * GIB, 56 * GIB),
            (0.25, 0.70), (4 * GIB, 14 * GIB), True, "ACTIVE_COOLING",
            "NORMAL", ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.MEDIUM, ModelCapabilityClass.STRONG, ModelCapabilityClass.STRONG,
            ModelCapabilityClass.LARGE, (ModelCapabilityClass.TINY, ModelCapabilityClass.MEDIUM),
            (ModelCapabilityClass.SMALL, ModelCapabilityClass.STRONG), (1, 3),
            ("strong tiers are burst-only at lower range", "multi-model VRAM pressure likely"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_4_CPU_HEAVY_GPU_LIGHT", (12, 40), (0.62, 1.20), (32 * GIB, 128 * GIB),
            (0.0, 0.48), (0, 10 * GIB), True, "STRONG_ACTIVE_COOLING",
            "NORMAL_TO_STRONG", ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.MEDIUM, ModelCapabilityClass.STRONG, ModelCapabilityClass.STRONG,
            ModelCapabilityClass.LARGE, (ModelCapabilityClass.TINY, ModelCapabilityClass.STRONG),
            (ModelCapabilityClass.TINY, ModelCapabilityClass.MEDIUM), (1, 3),
            ("GPU-full paths constrained", "large CPU inference can be latency-heavy"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_5_GPU_HEAVY_CPU_LIGHT", (4, 16), (0.25, 0.62), (24 * GIB, 72 * GIB),
            (0.68, 1.25), (8 * GIB, 32 * GIB), True, "ACTIVE_GPU_COOLING",
            "NORMAL_TO_STRONG", ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.MEDIUM, ModelCapabilityClass.STRONG, ModelCapabilityClass.LARGE,
            None, (ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL),
            (ModelCapabilityClass.SMALL, ModelCapabilityClass.LARGE), (1, 4),
            ("CPU fallback is quality/latency limited", "host RAM loading floor remains authoritative"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_6_HIGH_BALANCED", (16, 40), (0.65, 1.25), (48 * GIB, 128 * GIB),
            (0.65, 1.30), (12 * GIB, 32 * GIB), True, "STRONG_ACTIVE_COOLING",
            "STRONG", ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.STRONG, ModelCapabilityClass.LARGE, ModelCapabilityClass.LARGE,
            None, (ModelCapabilityClass.TINY, ModelCapabilityClass.STRONG),
            (ModelCapabilityClass.SMALL, ModelCapabilityClass.LARGE), (2, 5),
            ("large models still depend on live VRAM", "external games can collapse effective GPU tier"),
        ),
        HardwareCapabilityProfile(
            "PROFILE_7_WORKSTATION", (24, 128), (0.82, 2.50), (96 * GIB, 512 * GIB),
            (0.82, 3.0), (24 * GIB, 128 * GIB), True, "WORKSTATION_SUSTAINED",
            "STRONG_REDUNDANT", ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL,
            ModelCapabilityClass.STRONG, ModelCapabilityClass.LARGE, ModelCapabilityClass.LARGE,
            None, (ModelCapabilityClass.TINY, ModelCapabilityClass.LARGE),
            (ModelCapabilityClass.SMALL, ModelCapabilityClass.LARGE), (2, 8),
            ("profile does not override reserves", "thermal/device health can still force minimum operation"),
        ),
    )
    return {profile.profile_name: profile for profile in profiles}


def classify_nominal_profile(
    *, logical_cpu_count: int, cpu_relative_throughput: float, ram_total_bytes: int,
    gpu_available: bool, gpu_compute_class: float, vram_total_bytes: int,
) -> str:
    """Classify independent capabilities; no single scalar strength score is used."""
    if (
        logical_cpu_count >= 24 and cpu_relative_throughput >= 0.82
        and ram_total_bytes >= 96 * GIB and gpu_available
        and gpu_compute_class >= 0.82 and vram_total_bytes >= 24 * GIB
    ):
        return "PROFILE_7_WORKSTATION"
    if (
        logical_cpu_count >= 16 and cpu_relative_throughput >= 0.65
        and ram_total_bytes >= 48 * GIB and gpu_available
        and gpu_compute_class >= 0.65 and vram_total_bytes >= 12 * GIB
    ):
        return "PROFILE_6_HIGH_BALANCED"
    if (
        gpu_available and gpu_compute_class >= 0.68 and vram_total_bytes >= 8 * GIB
        and ram_total_bytes >= 24 * GIB
        and (cpu_relative_throughput < 0.65 or logical_cpu_count < 16)
    ):
        return "PROFILE_5_GPU_HEAVY_CPU_LIGHT"
    if (
        cpu_relative_throughput >= 0.62 and logical_cpu_count >= 12
        and ram_total_bytes >= 32 * GIB
        and (not gpu_available or gpu_compute_class < 0.55 or vram_total_bytes < 10 * GIB)
    ):
        return "PROFILE_4_CPU_HEAVY_GPU_LIGHT"
    if logical_cpu_count >= 8 and cpu_relative_throughput >= 0.35 and ram_total_bytes >= 24 * GIB:
        return "PROFILE_3_MID_BALANCED"
    if logical_cpu_count >= 4 and cpu_relative_throughput >= 0.20 and ram_total_bytes >= 12 * GIB:
        return "PROFILE_2_LOW_BALANCED"
    return "PROFILE_1_MINIMUM"


def default_contention_overlays() -> dict[str, ExternalContentionOverlay]:
    steady = (ContentionVolatility.STEADY,)
    variable = tuple(ContentionVolatility)

    def overlay(
        name: str, cpu: tuple[float, float], ram_gib: tuple[float, float, float, float],
        gpu: tuple[float, float], vram_gib: tuple[float, float, float, float],
        thermal: tuple[float, float], volatility: tuple[ContentionVolatility, ...] = variable,
    ) -> ExternalContentionOverlay:
        return ExternalContentionOverlay(
            name, PercentRange(*cpu),
            ResourceRange(*(int(value * GIB) for value in ram_gib)),
            PercentRange(*gpu),
            ResourceRange(*(int(value * GIB) for value in vram_gib)),
            thermal, volatility,
        )

    values = (
        overlay("NO_EXTERNAL_LOAD", (0, 4), (0, 0, 0, 0), (0, 3), (0, 0, 0, 0), (0, 0), steady),
        overlay("BROWSER_OFFICE_LIGHT", (3, 16), (1, 2, 3, 4), (0, 10), (0, .25, .5, 1), (0, .05)),
        overlay("BROWSER_OFFICE_HEAVY", (8, 32), (4, 8, 12, 18), (2, 18), (.25, 1, 2, 3), (.02, .12)),
        overlay("GAME_LIGHT", (8, 30), (2, 4, 6, 8), (20, 55), (1, 2, 4, 6), (.04, .18)),
        overlay("GAME_MEDIUM", (15, 48), (3, 6, 10, 14), (40, 78), (3, 6, 9, 12), (.08, .30)),
        overlay("GAME_HEAVY_GPU_VRAM", (18, 55), (4, 8, 12, 18), (65, 98), (6, 10, 14, 20), (.12, .45)),
        overlay("CPU_COMPILE_OR_RENDER", (45, 96), (2, 5, 9, 16), (0, 20), (0, .5, 1, 2), (.08, .40)),
        overlay("GPU_RENDER_OR_VIDEO", (12, 45), (3, 7, 12, 20), (55, 98), (4, 8, 14, 24), (.10, .45)),
        overlay("RAM_HEAVY_APPLICATION", (5, 35), (8, 18, 30, 48), (0, 20), (0, 1, 2, 4), (.02, .15)),
        overlay("VRAM_HEAVY_APPLICATION", (4, 28), (2, 5, 8, 14), (20, 75), (5, 10, 16, 28), (.05, .30)),
        overlay("CPU_GPU_MIXED_EXTERNAL", (30, 85), (4, 10, 18, 28), (35, 90), (3, 8, 14, 22), (.10, .48)),
        overlay("BACKGROUND_MULTITASKING", (10, 42), (3, 8, 14, 24), (5, 35), (1, 3, 6, 10), (.04, .20)),
        overlay("THERMALLY_WARM_MACHINE", (5, 35), (1, 3, 5, 8), (5, 40), (0, 2, 4, 7), (.25, .60)),
        overlay("LOW_AVAILABLE_RAM", (5, 28), (8, 18, 32, 56), (0, 20), (0, 1, 2, 4), (.02, .18)),
        overlay("LOW_AVAILABLE_VRAM", (3, 25), (1, 4, 8, 12), (12, 55), (5, 10, 18, 32), (.03, .24)),
    )
    return {item.overlay_name: item for item in values}


def default_portfolio_templates() -> dict[str, AgentPortfolioTemplate]:
    planner = ModelRole.TEXT_PLANNER
    values = (
        AgentPortfolioTemplate("PORTFOLIO_A_MINIMAL_VOICE", (ModelRole.STT, ModelRole.INTENT_ROUTER, planner), 2, (ModelRole.STT, planner)),
        AgentPortfolioTemplate("PORTFOLIO_B_STANDARD_ASSISTANT", (ModelRole.STT, ModelRole.INTENT_ROUTER, planner, ModelRole.EMBEDDING_RETRIEVAL), 2, (ModelRole.STT, planner)),
        AgentPortfolioTemplate("PORTFOLIO_C_VISION_ASSISTANT", (ModelRole.STT, ModelRole.INTENT_ROUTER, planner, ModelRole.VISION, ModelRole.EMBEDDING_RETRIEVAL), 3, (ModelRole.STT, planner, ModelRole.VISION)),
        AgentPortfolioTemplate("PORTFOLIO_D_REASONING_AND_VERIFY", (planner, ModelRole.VERIFIER_CRITIC, ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VISION), 3, (planner,), (ModelRole.VERIFIER_CRITIC, ModelRole.VISION)),
        AgentPortfolioTemplate("PORTFOLIO_E_FULL_INTERACTIVE", (ModelRole.STT, ModelRole.INTENT_ROUTER, planner, ModelRole.VISION, ModelRole.VERIFIER_CRITIC, ModelRole.EMBEDDING_RETRIEVAL), 4, (ModelRole.STT, planner, ModelRole.VISION), (ModelRole.VERIFIER_CRITIC,)),
        AgentPortfolioTemplate("PORTFOLIO_F_BACKGROUND_PLUS_USER", (planner, ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VERIFIER_CRITIC), 2, (planner,), (ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VERIFIER_CRITIC), 2),
        AgentPortfolioTemplate("PORTFOLIO_G_MULTI_MODEL_CONCURRENT", (ModelRole.STT, planner, ModelRole.VISION, ModelRole.VERIFIER_CRITIC), 4, (ModelRole.STT, planner, ModelRole.VISION), (ModelRole.VERIFIER_CRITIC,)),
        AgentPortfolioTemplate("PORTFOLIO_H_HEAVY_MULTI_AGENT", (planner, ModelRole.VERIFIER_CRITIC, ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VISION), 4, (planner, ModelRole.VISION), (ModelRole.VERIFIER_CRITIC, ModelRole.EMBEDDING_RETRIEVAL), 4),
        AgentPortfolioTemplate("PORTFOLIO_I_BATCH_INDEXING", (ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VERIFIER_CRITIC), 2, tuple(), (ModelRole.EMBEDDING_RETRIEVAL, ModelRole.VERIFIER_CRITIC), 3),
    )
    return {item.portfolio_id: item for item in values}


_TEXT_SPECS = {
    ModelCapabilityClass.TINY: (2.0, (1.0, 4.0), 18 * MIB),
    ModelCapabilityClass.SMALL: (7.6, (7.0, 8.5), 34 * MIB),
    ModelCapabilityClass.MEDIUM: (14.7, (12.0, 15.0), 58 * MIB),
    ModelCapabilityClass.STRONG: (24.0, (20.0, 25.0), 86 * MIB),
    ModelCapabilityClass.LARGE: (32.5, (30.0, 34.0), 118 * MIB),
}

_QUANT_BYTES_PER_PARAMETER = {
    QuantizationClass.AGGRESSIVE_Q2_Q3: 0.46,
    QuantizationClass.PRACTICAL_Q4: 0.61,
    QuantizationClass.QUALITY_Q5_Q6: 0.84,
    QuantizationClass.FP16_BF16: 2.05,
}


def _text_envelope(
    *, model_id: str, role: ModelRole, tier: ModelCapabilityClass,
    quant: QuantizationClass, confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM,
) -> ModelResourceEnvelope:
    params, parameter_range, kv = _TEXT_SPECS[tier]
    weight = int(params * 1_000_000_000 * _QUANT_BYTES_PER_PARAMETER[quant])
    runtime_overhead = int((0.55 + 0.08 * int(tier)) * GIB)
    ram = weight + runtime_overhead
    vram = weight + int((0.45 + 0.09 * int(tier)) * GIB)
    context_growth = int((5 + 4 * int(tier)) * MIB)
    batch_growth = int((96 + 48 * int(tier)) * MIB)
    return ModelResourceEnvelope(
        model_id=model_id, role=role, capability_class=tier, quality_class=tier,
        parameter_range_billion=parameter_range, quantization=quant,
        context_range_tokens=(1024, 32768), weight_storage_bytes=_rr(weight, low=.90, high=1.10, peak=1.18),
        ram_load_bytes=_rr(ram), ram_steady_bytes=_rr(int(ram * .96), low=.88, high=1.16, peak=1.30),
        vram_load_bytes=_rr(vram), vram_steady_bytes=_rr(int(vram * .96), low=.88, high=1.16, peak=1.30),
        cpu_utilization=_util("cpu", tier), gpu_utilization=_util("gpu", tier),
        load_spike_bytes=_rr(int(runtime_overhead * 1.4)), steady_state_bytes=_rr(int(runtime_overhead * .8)),
        context_growth_bytes_per_1k_tokens=_rr(context_growth),
        kv_cache_growth_bytes_per_1k_tokens=_rr(kv),
        batch_growth_bytes_per_extra_item=_rr(batch_growth),
        estimated_first_response_class=("LOW" if tier <= ModelCapabilityClass.SMALL else "MEDIUM" if tier <= ModelCapabilityClass.MEDIUM else "HIGH"),
        estimated_sustained_latency_class=("LOW" if tier is ModelCapabilityClass.TINY else "MEDIUM" if tier <= ModelCapabilityClass.MEDIUM else "HIGH"),
        supported_paths=(ExecutionPath.CPU_ONLY, ExecutionPath.GPU_FULL, ExecutionPath.GPU_PARTIAL_OFFLOAD, ExecutionPath.HYBRID),
        offload_capability=True, cpu_only_capability=True, gpu_preferred=tier >= ModelCapabilityClass.MEDIUM,
        hybrid_capability=True, uncertainty_margin_fraction=.20 if confidence is ConfidenceLevel.MEDIUM else .30,
        confidence_level=confidence,
        provenance=(ResourceProvenance.CALCULATED, ResourceProvenance.NORMALIZED, ResourceProvenance.ESTIMATED_RANGE),
        source_anchor_ids=("SRC_TEXT_PARAMETER_CARDS", "SRC_QUANT_OFFLOAD_RUNTIME_DOC", "SRC_CACHE_RUNTIME_DOC"),
        load_cost_class=("LOW" if tier <= ModelCapabilityClass.SMALL else "MEDIUM" if tier <= ModelCapabilityClass.MEDIUM else "HIGH"),
        unload_cost_class=("LOW" if tier <= ModelCapabilityClass.MEDIUM else "MEDIUM"),
    )


def _special_envelope(
    *, model_id: str, role: ModelRole, tier: ModelCapabilityClass, params_billion: float,
    storage_bytes: int, ram_typical: int, vram_typical: int, context_max: int,
    source_ids: tuple[str, ...], quant: QuantizationClass = QuantizationClass.RUNTIME_NATIVE,
    gpu_preferred: bool = False, uncertainty: float = .25,
) -> ModelResourceEnvelope:
    parameter_low = max(0.001, params_billion * .82)
    parameter_high = max(parameter_low, params_billion * 1.18)
    kv = int((8 + 18 * int(tier)) * MIB)
    paths = (ExecutionPath.CPU_ONLY, ExecutionPath.GPU_FULL, ExecutionPath.HYBRID)
    return ModelResourceEnvelope(
        model_id=model_id, role=role, capability_class=tier, quality_class=tier,
        parameter_range_billion=(parameter_low, parameter_high), quantization=quant,
        context_range_tokens=(256, context_max), weight_storage_bytes=_rr(storage_bytes),
        ram_load_bytes=_rr(ram_typical), ram_steady_bytes=_rr(int(ram_typical * .92)),
        vram_load_bytes=_rr(vram_typical), vram_steady_bytes=_rr(int(vram_typical * .92)),
        cpu_utilization=_util("cpu", tier), gpu_utilization=_util("gpu", tier),
        load_spike_bytes=_rr(max(64 * MIB, int(ram_typical * .18))),
        steady_state_bytes=_rr(max(64 * MIB, int(ram_typical * .12))),
        context_growth_bytes_per_1k_tokens=_rr(max(2 * MIB, kv // 3)),
        kv_cache_growth_bytes_per_1k_tokens=_rr(kv),
        batch_growth_bytes_per_extra_item=_rr(max(16 * MIB, int(ram_typical * .08))),
        estimated_first_response_class=("LOW" if tier <= ModelCapabilityClass.SMALL else "MEDIUM" if tier <= ModelCapabilityClass.MEDIUM else "HIGH"),
        estimated_sustained_latency_class=("LOW" if tier is ModelCapabilityClass.TINY else "MEDIUM" if tier <= ModelCapabilityClass.MEDIUM else "HIGH"),
        supported_paths=paths, offload_capability=True, cpu_only_capability=True,
        gpu_preferred=gpu_preferred, hybrid_capability=True,
        uncertainty_margin_fraction=uncertainty, confidence_level=ConfidenceLevel.MEDIUM,
        provenance=(ResourceProvenance.SOURCE_OBSERVED, ResourceProvenance.NORMALIZED, ResourceProvenance.ESTIMATED_RANGE),
        source_anchor_ids=source_ids,
    )


def representative_model_catalog() -> tuple[ModelResourceEnvelope, ...]:
    """Return 44 generic configurations spanning all required local-agent roles."""
    items: list[ModelResourceEnvelope] = []
    for tier in ModelCapabilityClass:
        for quant in (
            QuantizationClass.AGGRESSIVE_Q2_Q3, QuantizationClass.PRACTICAL_Q4,
            QuantizationClass.QUALITY_Q5_Q6, QuantizationClass.FP16_BF16,
        ):
            items.append(_text_envelope(
                model_id=f"planner_{tier.name.lower()}_{quant.value.lower()}",
                role=ModelRole.TEXT_PLANNER, tier=tier, quant=quant,
            ))
    for tier in (ModelCapabilityClass.TINY, ModelCapabilityClass.SMALL):
        for quant in (QuantizationClass.PRACTICAL_Q4, QuantizationClass.QUALITY_Q5_Q6):
            items.append(_text_envelope(
                model_id=f"intent_{tier.name.lower()}_{quant.value.lower()}",
                role=ModelRole.INTENT_ROUTER, tier=tier, quant=quant,
            ))
    items.extend((
        _special_envelope(model_id="stt_lightweight", role=ModelRole.STT, tier=ModelCapabilityClass.TINY, params_billion=.074, storage_bytes=150 * MIB, ram_typical=700 * MIB, vram_typical=1 * GIB, context_max=4096, source_ids=("SRC_STT_OFFICIAL_TABLE",), uncertainty=.22),
        _special_envelope(model_id="stt_balanced", role=ModelRole.STT, tier=ModelCapabilityClass.SMALL, params_billion=.244, storage_bytes=500 * MIB, ram_typical=2 * GIB, vram_typical=2 * GIB, context_max=4096, source_ids=("SRC_STT_OFFICIAL_TABLE",), gpu_preferred=True, uncertainty=.25),
        _special_envelope(model_id="stt_high_accuracy", role=ModelRole.STT, tier=ModelCapabilityClass.STRONG, params_billion=1.55, storage_bytes=3100 * MIB, ram_typical=8 * GIB, vram_typical=10 * GIB, context_max=4096, source_ids=("SRC_STT_OFFICIAL_TABLE",), gpu_preferred=True, uncertainty=.30),
        _special_envelope(model_id="vision_ocr_light", role=ModelRole.VISION, tier=ModelCapabilityClass.TINY, params_billion=.05, storage_bytes=80 * MIB, ram_typical=900 * MIB, vram_typical=700 * MIB, context_max=4096, source_ids=("SRC_OCR_OFFICIAL_TABLE",), uncertainty=.28),
        _special_envelope(model_id="vision_balanced_q4", role=ModelRole.VISION, tier=ModelCapabilityClass.MEDIUM, params_billion=2.0, storage_bytes=1400 * MIB, ram_typical=4 * GIB, vram_typical=4 * GIB, context_max=16384, source_ids=("SRC_MULTIMODAL_OFFICIAL_CARDS", "SRC_CACHE_RUNTIME_DOC"), quant=QuantizationClass.PRACTICAL_Q4, gpu_preferred=True, uncertainty=.30),
        _special_envelope(model_id="vision_balanced_fp16", role=ModelRole.VISION, tier=ModelCapabilityClass.MEDIUM, params_billion=2.0, storage_bytes=4200 * MIB, ram_typical=7 * GIB, vram_typical=7 * GIB, context_max=16384, source_ids=("SRC_MULTIMODAL_OFFICIAL_CARDS", "SRC_CACHE_RUNTIME_DOC"), quant=QuantizationClass.FP16_BF16, gpu_preferred=True, uncertainty=.30),
        _special_envelope(model_id="vision_heavy_q4", role=ModelRole.VISION, tier=ModelCapabilityClass.STRONG, params_billion=7.0, storage_bytes=5 * GIB, ram_typical=9 * GIB, vram_typical=9 * GIB, context_max=16384, source_ids=("SRC_MULTIMODAL_OFFICIAL_CARDS", "SRC_CACHE_RUNTIME_DOC"), quant=QuantizationClass.PRACTICAL_Q4, gpu_preferred=True, uncertainty=.35),
        _special_envelope(model_id="vision_heavy_fp16", role=ModelRole.VISION, tier=ModelCapabilityClass.LARGE, params_billion=7.0, storage_bytes=15 * GIB, ram_typical=20 * GIB, vram_typical=18 * GIB, context_max=16384, source_ids=("SRC_MULTIMODAL_OFFICIAL_CARDS", "SRC_CACHE_RUNTIME_DOC"), quant=QuantizationClass.FP16_BF16, gpu_preferred=True, uncertainty=.35),
    ))
    embedding_specs = (
        ("light", ModelCapabilityClass.TINY, .033, 134 * MIB, 500 * MIB),
        ("normal", ModelCapabilityClass.SMALL, .11, 440 * MIB, 1 * GIB),
        ("heavy_batch", ModelCapabilityClass.MEDIUM, .335, 1350 * MIB, 2500 * MIB),
    )
    for name, tier, params, storage, ram in embedding_specs:
        for quant in (QuantizationClass.RUNTIME_NATIVE, QuantizationClass.FP16_BF16):
            scale = 1.0 if quant is QuantizationClass.RUNTIME_NATIVE else 1.45
            items.append(_special_envelope(
                model_id=f"embedding_{name}_{quant.value.lower()}", role=ModelRole.EMBEDDING_RETRIEVAL,
                tier=tier, params_billion=params, storage_bytes=int(storage * scale),
                ram_typical=int(ram * scale), vram_typical=int(ram * .85 * scale), context_max=8192,
                source_ids=("SRC_EMBEDDING_OFFICIAL_CARDS",), quant=quant, gpu_preferred=tier >= ModelCapabilityClass.MEDIUM,
                uncertainty=.25,
            ))
    for name, tier in (("small", ModelCapabilityClass.TINY), ("medium", ModelCapabilityClass.SMALL), ("strong", ModelCapabilityClass.MEDIUM)):
        for quant in (QuantizationClass.PRACTICAL_Q4, QuantizationClass.QUALITY_Q5_Q6):
            items.append(_text_envelope(
                model_id=f"verifier_{name}_{quant.value.lower()}", role=ModelRole.VERIFIER_CRITIC,
                tier=tier, quant=quant,
            ))
    return tuple(items)
