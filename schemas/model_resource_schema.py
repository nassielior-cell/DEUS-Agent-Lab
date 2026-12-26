# SPDX-License-Identifier: MPL-2.0
"""Provider-neutral model resource and dynamic-selection contracts.

The types in this module intentionally describe capabilities, resource ranges,
and current headroom.  They do not name or import a concrete model runtime.
Research anchors belong in validation evidence; future adapters register their
own :class:`ModelResourceEnvelope` instances through this contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any

from schemas.thermal_resource_schema import AdaptiveRamHeadroomObservation, GpuThermalState, ThermalState


MIB = 1024**2
GIB = 1024**3


class ResourceProvenance(str, Enum):
    SOURCE_OBSERVED = "SOURCE_OBSERVED"
    CALCULATED = "CALCULATED"
    NORMALIZED = "NORMALIZED"
    ESTIMATED_RANGE = "ESTIMATED_RANGE"
    SIMULATION_ONLY = "SIMULATION_ONLY"


class ConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ModelRole(str, Enum):
    TEXT_PLANNER = "TEXT_PLANNER"
    INTENT_ROUTER = "INTENT_ROUTER"
    STT = "STT"
    VISION = "VISION"
    EMBEDDING_RETRIEVAL = "EMBEDDING_RETRIEVAL"
    VERIFIER_CRITIC = "VERIFIER_CRITIC"


class ModelCapabilityClass(IntEnum):
    TINY = 0
    SMALL = 1
    MEDIUM = 2
    STRONG = 3
    LARGE = 4


class QuantizationClass(str, Enum):
    AGGRESSIVE_Q2_Q3 = "AGGRESSIVE_Q2_Q3"
    PRACTICAL_Q4 = "PRACTICAL_Q4"
    QUALITY_Q5_Q6 = "QUALITY_Q5_Q6"
    FP16_BF16 = "FP16_BF16"
    RUNTIME_NATIVE = "RUNTIME_NATIVE"


class ExecutionPath(str, Enum):
    CPU_ONLY = "CPU_ONLY"
    GPU_FULL = "GPU_FULL"
    GPU_PARTIAL_OFFLOAD = "GPU_PARTIAL_OFFLOAD"
    HYBRID = "HYBRID"


class TaskComplexity(IntEnum):
    LIGHT = 0
    NORMAL = 1
    COMPLEX = 2
    HIGH_QUALITY = 3


class LatencyRequirement(str, Enum):
    INTERACTIVE = "INTERACTIVE"
    NORMAL = "NORMAL"
    BACKGROUND_BATCH = "BACKGROUND_BATCH"


class WorkloadPriority(IntEnum):
    SPECULATIVE = 0
    DUPLICATE_VERIFICATION = 1
    BACKGROUND_RETRIEVAL = 2
    OPTIONAL_REASONING = 3
    ACTIVE_USER_TASK = 4
    FOREGROUND_INTERACTIVE = 5
    ESSENTIAL_CONTROL = 6


class SelectionStatus(str, Enum):
    ADMIT = "ADMIT"
    REDUCE = "REDUCE"
    QUEUE = "QUEUE"
    REJECT = "REJECT"


class SelectionAction(str, Enum):
    USE_STRONG = "USE_STRONG"
    USE_MEDIUM = "USE_MEDIUM"
    USE_SMALL = "USE_SMALL"
    USE_CPU_FALLBACK = "USE_CPU_FALLBACK"
    USE_GPU_PATH = "USE_GPU_PATH"
    USE_HYBRID_PATH = "USE_HYBRID_PATH"
    DEFER = "DEFER"
    QUEUE = "QUEUE"
    REDUCE_CONTEXT = "REDUCE_CONTEXT"
    REDUCE_BATCH = "REDUCE_BATCH"
    DISABLE_OPTIONAL_MODEL = "DISABLE_OPTIONAL_MODEL"
    REUSE_ALREADY_LOADED_MODEL = "REUSE_ALREADY_LOADED_MODEL"
    UNLOAD_BACKGROUND_MODEL = "UNLOAD_BACKGROUND_MODEL"
    HOLD_CURRENT_MODEL = "HOLD_CURRENT_MODEL"
    PROMOTION_PENDING_HYSTERESIS = "PROMOTION_PENDING_HYSTERESIS"
    DOWNGRADE_PENDING_HYSTERESIS = "DOWNGRADE_PENDING_HYSTERESIS"
    PRE_ADMISSION_ONLY = "PRE_ADMISSION_ONLY"


class ContentionVolatility(str, Enum):
    STEADY = "STEADY"
    BURSTY = "BURSTY"
    RISING = "RISING"
    RECOVERING = "RECOVERING"


class ModelResidencyState(str, Enum):
    MODEL_LOADING = "MODEL_LOADING"
    MODEL_RESIDENT_IDLE = "MODEL_RESIDENT_IDLE"
    MODEL_ACTIVE_INFERENCE = "MODEL_ACTIVE_INFERENCE"
    MODEL_CONTEXT_GROWTH = "MODEL_CONTEXT_GROWTH"
    MODEL_UNLOAD = "MODEL_UNLOAD"


@dataclass(frozen=True)
class ResourceRange:
    minimum: int
    typical: int
    high: int
    peak: int

    def __post_init__(self) -> None:
        values = (self.minimum, self.typical, self.high, self.peak)
        if any(value < 0 for value in values) or tuple(sorted(values)) != values:
            raise ValueError("resource range must be non-negative and monotonic")

    def scaled(self, factor: float) -> "ResourceRange":
        if factor < 0:
            raise ValueError("resource scale must be non-negative")
        return ResourceRange(*(int(value * factor) for value in (
            self.minimum, self.typical, self.high, self.peak
        )))

    def to_dict(self) -> dict[str, int]:
        return {
            "minimum": self.minimum,
            "typical": self.typical,
            "high": self.high,
            "peak": self.peak,
        }


@dataclass(frozen=True)
class PercentRange:
    minimum: float
    maximum: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.minimum <= self.maximum <= 100.0:
            raise ValueError("percent range must be ordered within zero to 100")

    @property
    def typical(self) -> float:
        return (self.minimum + self.maximum) / 2.0

    def to_dict(self) -> dict[str, float]:
        return {"minimum": self.minimum, "maximum": self.maximum}


@dataclass(frozen=True)
class UtilizationEnvelope:
    idle: PercentRange
    normal: PercentRange
    medium: PercentRange
    peak: PercentRange

    def to_dict(self) -> dict[str, dict[str, float]]:
        return {
            "idle": self.idle.to_dict(),
            "normal": self.normal.to_dict(),
            "medium": self.medium.to_dict(),
            "peak": self.peak.to_dict(),
        }


@dataclass(frozen=True)
class ResourceProjection:
    ram_bytes: int
    vram_bytes: int
    cpu_percent: float
    gpu_percent: float
    context_tokens: int
    batch_size: int
    uncertainty_fraction: float
    path: ExecutionPath

    def __post_init__(self) -> None:
        if min(self.ram_bytes, self.vram_bytes, self.context_tokens, self.batch_size) < 0:
            raise ValueError("projected resources must be non-negative")
        if not 0.0 <= self.cpu_percent <= 100.0:
            raise ValueError("projected CPU percent is invalid")
        if not 0.0 <= self.gpu_percent <= 100.0:
            raise ValueError("projected GPU percent is invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ram_bytes": self.ram_bytes,
            "vram_bytes": self.vram_bytes,
            "cpu_percent": self.cpu_percent,
            "gpu_percent": self.gpu_percent,
            "context_tokens": self.context_tokens,
            "batch_size": self.batch_size,
            "uncertainty_fraction": self.uncertainty_fraction,
            "path": self.path.value,
        }


@dataclass(frozen=True)
class ModelResourceEnvelope:
    model_id: str
    role: ModelRole
    capability_class: ModelCapabilityClass
    quality_class: ModelCapabilityClass
    parameter_range_billion: tuple[float, float]
    quantization: QuantizationClass
    context_range_tokens: tuple[int, int]
    weight_storage_bytes: ResourceRange
    ram_load_bytes: ResourceRange
    ram_steady_bytes: ResourceRange
    vram_load_bytes: ResourceRange
    vram_steady_bytes: ResourceRange
    cpu_utilization: UtilizationEnvelope
    gpu_utilization: UtilizationEnvelope
    load_spike_bytes: ResourceRange
    steady_state_bytes: ResourceRange
    context_growth_bytes_per_1k_tokens: ResourceRange
    kv_cache_growth_bytes_per_1k_tokens: ResourceRange
    batch_growth_bytes_per_extra_item: ResourceRange
    estimated_first_response_class: str
    estimated_sustained_latency_class: str
    supported_paths: tuple[ExecutionPath, ...]
    offload_capability: bool
    cpu_only_capability: bool
    gpu_preferred: bool
    hybrid_capability: bool
    uncertainty_margin_fraction: float
    confidence_level: ConfidenceLevel
    provenance: tuple[ResourceProvenance, ...]
    source_anchor_ids: tuple[str, ...] = field(default_factory=tuple)
    load_cost_class: str = "MEDIUM"
    unload_cost_class: str = "LOW"

    def __post_init__(self) -> None:
        if not self.model_id or not self.supported_paths:
            raise ValueError("model identity and at least one execution path are required")
        if not 0.0 <= self.parameter_range_billion[0] <= self.parameter_range_billion[1]:
            raise ValueError("parameter range is invalid")
        if not 0 < self.context_range_tokens[0] <= self.context_range_tokens[1]:
            raise ValueError("context range is invalid")
        if not 0.0 <= self.uncertainty_margin_fraction <= 1.0:
            raise ValueError("uncertainty margin is invalid")
        if ExecutionPath.CPU_ONLY in self.supported_paths and not self.cpu_only_capability:
            raise ValueError("CPU path requires CPU-only capability")
        if any(path in self.supported_paths for path in (
            ExecutionPath.HYBRID, ExecutionPath.GPU_PARTIAL_OFFLOAD
        )) and not self.hybrid_capability:
            raise ValueError("hybrid paths require hybrid capability")

    def supports_context(self, tokens: int) -> bool:
        return self.context_range_tokens[0] <= tokens <= self.context_range_tokens[1]

    def project(
        self,
        *,
        context_tokens: int,
        batch_size: int,
        path: ExecutionPath,
        uncertainty_override_fraction: float | None = None,
    ) -> ResourceProjection:
        return self._project(
            context_tokens=context_tokens, batch_size=batch_size, path=path,
            uncertainty_override_fraction=uncertainty_override_fraction,
            include_model_load=True,
        )

    def project_new_context(
        self,
        *,
        context_tokens: int,
        batch_size: int,
        path: ExecutionPath,
        uncertainty_override_fraction: float | None = None,
    ) -> ResourceProjection:
        """New request allocations when model weights are already resident.

        Residency alone supplies no evidence that a request owns an existing
        context, KV cache or inference buffer. Only the model load is reusable.
        """
        return self._project(
            context_tokens=context_tokens, batch_size=batch_size, path=path,
            uncertainty_override_fraction=uncertainty_override_fraction,
            include_model_load=False,
        )

    def _project(
        self,
        *,
        context_tokens: int,
        batch_size: int,
        path: ExecutionPath,
        uncertainty_override_fraction: float | None,
        include_model_load: bool,
    ) -> ResourceProjection:
        if path not in self.supported_paths:
            raise ValueError(f"unsupported execution path: {path.value}")
        if context_tokens <= 0 or batch_size <= 0:
            raise ValueError("context and batch must be positive")
        if context_tokens > self.context_range_tokens[1]:
            raise ValueError("requested context exceeds registered maximum")
        context_units = max(1.0, context_tokens / 1000.0)
        extra_batch = max(0, batch_size - 1)
        kv = int(self.kv_cache_growth_bytes_per_1k_tokens.high * context_units)
        context = int(self.context_growth_bytes_per_1k_tokens.high * context_units)
        batch = self.batch_growth_bytes_per_extra_item.high * extra_batch

        if path is ExecutionPath.CPU_ONLY:
            ram_load, vram_load = self.ram_load_bytes.high, 0
            ram = kv + context + batch
            vram = 0
            cpu = self.cpu_utilization.medium.maximum
            gpu = 0.0
        elif path is ExecutionPath.GPU_FULL:
            ram_load = max(512 * MIB, self.ram_load_bytes.minimum)
            vram_load = self.vram_load_bytes.high
            ram = context + batch // 4
            vram = kv + batch
            cpu = self.cpu_utilization.normal.maximum
            gpu = self.gpu_utilization.medium.maximum
        elif path is ExecutionPath.GPU_PARTIAL_OFFLOAD:
            ram_load = int(self.ram_load_bytes.typical * 0.70)
            vram_load = int(self.vram_load_bytes.typical * 0.45)
            ram = context + int(kv * 0.45) + batch
            vram = int(kv * 0.65) + batch // 2
            cpu = self.cpu_utilization.medium.maximum
            gpu = self.gpu_utilization.normal.maximum
        else:
            ram_load = int(self.ram_load_bytes.typical * 0.60)
            vram_load = int(self.vram_load_bytes.typical * 0.60)
            ram = context + int(kv * 0.50) + batch
            vram = int(kv * 0.70) + batch // 2
            cpu = self.cpu_utilization.medium.maximum
            gpu = self.gpu_utilization.medium.minimum

        if include_model_load:
            ram += ram_load
            vram += vram_load

        uncertainty = (
            self.uncertainty_margin_fraction
            if uncertainty_override_fraction is None
            else max(self.uncertainty_margin_fraction, uncertainty_override_fraction)
        )
        factor = 1.0 + uncertainty
        return ResourceProjection(
            ram_bytes=int(ram * factor),
            vram_bytes=int(vram * factor),
            cpu_percent=min(100.0, cpu * factor),
            gpu_percent=min(100.0, gpu * factor),
            context_tokens=context_tokens,
            batch_size=batch_size,
            uncertainty_fraction=uncertainty,
            path=path,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model_class": self.capability_class.name,
            "model_role": self.role.value,
            "quality_class": self.quality_class.name,
            "parameter_range_billion": list(self.parameter_range_billion),
            "quantization": self.quantization.value,
            "context_range_tokens": list(self.context_range_tokens),
            "weight_storage_bytes": self.weight_storage_bytes.to_dict(),
            "ram_load_bytes": self.ram_load_bytes.to_dict(),
            "ram_steady_bytes": self.ram_steady_bytes.to_dict(),
            "vram_load_bytes": self.vram_load_bytes.to_dict(),
            "vram_steady_bytes": self.vram_steady_bytes.to_dict(),
            "cpu_utilization": self.cpu_utilization.to_dict(),
            "gpu_utilization": self.gpu_utilization.to_dict(),
            "load_spike_bytes": self.load_spike_bytes.to_dict(),
            "steady_state_bytes": self.steady_state_bytes.to_dict(),
            "context_growth_cost": self.context_growth_bytes_per_1k_tokens.to_dict(),
            "kv_cache_growth": self.kv_cache_growth_bytes_per_1k_tokens.to_dict(),
            "batch_growth_effect": self.batch_growth_bytes_per_extra_item.to_dict(),
            "estimated_first_response_class": self.estimated_first_response_class,
            "estimated_sustained_latency_class": self.estimated_sustained_latency_class,
            "offload_capability": self.offload_capability,
            "cpu_only_capability": self.cpu_only_capability,
            "gpu_preferred": self.gpu_preferred,
            "hybrid_capability": self.hybrid_capability,
            "supported_paths": [path.value for path in self.supported_paths],
            "uncertainty_margin_fraction": self.uncertainty_margin_fraction,
            "confidence_level": self.confidence_level.value,
            "source_provenance": [item.value for item in self.provenance],
            "source_anchor_ids": list(self.source_anchor_ids),
            "load_cost_class": self.load_cost_class,
            "unload_cost_class": self.unload_cost_class,
        }


@dataclass(frozen=True)
class ModelAdapterRegistration:
    """Future runtime-adapter registration independent of scheduler policy."""

    model_id: str
    role: ModelRole
    capability_class: ModelCapabilityClass
    quality_class: ModelCapabilityClass
    supported_quantizations: tuple[QuantizationClass, ...]
    supported_contexts: tuple[int, ...]
    cpu_support: bool
    gpu_support: bool
    hybrid_support: bool
    resource_envelopes: tuple[ModelResourceEnvelope, ...]
    load_cost_class: str
    unload_cost_class: str

    def __post_init__(self) -> None:
        if not self.model_id or not self.resource_envelopes:
            raise ValueError("adapter identity and resource envelopes are required")
        if not self.supported_quantizations or not self.supported_contexts:
            raise ValueError("adapter quantization and context support are required")
        if any(value <= 0 for value in self.supported_contexts):
            raise ValueError("supported contexts must be positive")
        if tuple(sorted(set(self.supported_contexts))) != self.supported_contexts:
            raise ValueError("supported contexts must be unique and ordered")
        for envelope in self.resource_envelopes:
            if envelope.role is not self.role:
                raise ValueError("adapter envelope role mismatch")
            if envelope.capability_class is not self.capability_class:
                raise ValueError("adapter envelope capability mismatch")
            if envelope.quantization not in self.supported_quantizations:
                raise ValueError("adapter envelope quantization not declared")
            if envelope.cpu_only_capability and not self.cpu_support:
                raise ValueError("adapter envelope fabricates CPU support")
            if envelope.hybrid_capability and not self.hybrid_support:
                raise ValueError("adapter envelope fabricates hybrid support")
            if any(path in envelope.supported_paths for path in (
                ExecutionPath.GPU_FULL,
                ExecutionPath.GPU_PARTIAL_OFFLOAD,
                ExecutionPath.HYBRID,
            )) and not self.gpu_support:
                raise ValueError("adapter envelope fabricates GPU support")

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "role": self.role.value,
            "capability_class": self.capability_class.name,
            "quality_class": self.quality_class.name,
            "supported_quantizations": [item.value for item in self.supported_quantizations],
            "supported_contexts": list(self.supported_contexts),
            "cpu_support": self.cpu_support,
            "gpu_support": self.gpu_support,
            "hybrid_support": self.hybrid_support,
            "resource_envelope_ids": [item.model_id for item in self.resource_envelopes],
            "load_cost_class": self.load_cost_class,
            "unload_cost_class": self.unload_cost_class,
        }


@dataclass(frozen=True)
class HardwareCapabilityProfile:
    profile_name: str
    logical_cpu_range: tuple[int, int]
    cpu_relative_throughput_range: tuple[float, float]
    ram_total_range_bytes: tuple[int, int]
    gpu_compute_range: tuple[float, float]
    dedicated_vram_range_bytes: tuple[int, int]
    shared_memory_supported: bool
    thermal_capability: str
    provider_capability: str
    minimum_supported_model_class: ModelCapabilityClass
    low_resource_model_class: ModelCapabilityClass
    preferred_model_class: ModelCapabilityClass
    high_quality_model_class: ModelCapabilityClass
    maximum_burst_model_class: ModelCapabilityClass
    forbidden_or_unsafe_above: ModelCapabilityClass | None
    cpu_fallback_range: tuple[ModelCapabilityClass, ModelCapabilityClass]
    gpu_preferred_range: tuple[ModelCapabilityClass, ModelCapabilityClass] | None
    multi_model_concurrency_range: tuple[int, int]
    known_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        tiers = (
            self.minimum_supported_model_class,
            self.low_resource_model_class,
            self.preferred_model_class,
            self.high_quality_model_class,
            self.maximum_burst_model_class,
        )
        if tuple(sorted(tiers)) != tiers:
            raise ValueError("profile model range must be monotonic")
        if self.logical_cpu_range[0] <= 0 or self.logical_cpu_range[0] > self.logical_cpu_range[1]:
            raise ValueError("logical CPU range is invalid")
        if self.ram_total_range_bytes[0] <= 0 or self.ram_total_range_bytes[0] > self.ram_total_range_bytes[1]:
            raise ValueError("RAM range is invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile_name,
            "logical_cpu_range": list(self.logical_cpu_range),
            "cpu_relative_throughput_range": list(self.cpu_relative_throughput_range),
            "ram_total_range_bytes": list(self.ram_total_range_bytes),
            "gpu_compute_range": list(self.gpu_compute_range),
            "dedicated_vram_range_bytes": list(self.dedicated_vram_range_bytes),
            "shared_memory_supported": self.shared_memory_supported,
            "thermal_capability": self.thermal_capability,
            "provider_capability": self.provider_capability,
            "minimum_supported_model_class": self.minimum_supported_model_class.name,
            "low_resource_model_class": self.low_resource_model_class.name,
            "preferred_model_class": self.preferred_model_class.name,
            "high_quality_model_class": self.high_quality_model_class.name,
            "maximum_burst_model_class": self.maximum_burst_model_class.name,
            "forbidden_or_unsafe_above": (
                self.forbidden_or_unsafe_above.name
                if self.forbidden_or_unsafe_above is not None else None
            ),
            "cpu_fallback_range": [tier.name for tier in self.cpu_fallback_range],
            "gpu_preferred_range": (
                [tier.name for tier in self.gpu_preferred_range]
                if self.gpu_preferred_range is not None else None
            ),
            "multi_model_concurrency_range": list(self.multi_model_concurrency_range),
            "known_limitations": list(self.known_limitations),
        }


@dataclass(frozen=True)
class ExternalContentionSnapshot:
    overlay_name: str
    cpu_used_percent: float
    ram_used_bytes: int
    gpu_used_percent: float
    vram_used_bytes: int
    thermal_headroom_reduction_fraction: float
    volatility: ContentionVolatility
    externally_owned: bool = True
    provider_generation: int | None = None
    sample_sequence: int | None = None
    fresh: bool = True

    def __post_init__(self) -> None:
        if not 0 <= self.cpu_used_percent <= 100 or not 0 <= self.gpu_used_percent <= 100:
            raise ValueError("external utilization is invalid")
        if min(self.ram_used_bytes, self.vram_used_bytes) < 0:
            raise ValueError("external memory use is invalid")
        if not 0 <= self.thermal_headroom_reduction_fraction <= 1:
            raise ValueError("thermal reduction is invalid")
        if not self.externally_owned:
            raise ValueError("external contention must remain externally owned")
        if self.provider_generation is not None and self.provider_generation < 0:
            raise ValueError("external contention generation is invalid")
        if self.sample_sequence is not None and self.sample_sequence < 0:
            raise ValueError("external contention sequence is invalid")


@dataclass(frozen=True)
class ExternalContentionOverlay:
    overlay_name: str
    cpu_used_percent: PercentRange
    ram_used_bytes: ResourceRange
    gpu_used_percent: PercentRange
    vram_used_bytes: ResourceRange
    thermal_headroom_reduction: tuple[float, float]
    supported_volatility: tuple[ContentionVolatility, ...]

    def materialize(
        self,
        *,
        level: str = "typical",
        volatility: ContentionVolatility | None = None,
    ) -> ExternalContentionSnapshot:
        if level not in {"minimum", "typical", "high", "peak"}:
            raise ValueError("contention level is invalid")
        fraction = {"minimum": 0.0, "typical": 0.5, "high": 0.8, "peak": 1.0}[level]
        cpu = self.cpu_used_percent.minimum + (
            self.cpu_used_percent.maximum - self.cpu_used_percent.minimum
        ) * fraction
        gpu = self.gpu_used_percent.minimum + (
            self.gpu_used_percent.maximum - self.gpu_used_percent.minimum
        ) * fraction
        thermal = self.thermal_headroom_reduction[0] + (
            self.thermal_headroom_reduction[1] - self.thermal_headroom_reduction[0]
        ) * fraction
        selected_volatility = volatility or self.supported_volatility[0]
        if selected_volatility not in self.supported_volatility:
            raise ValueError("unsupported volatility for overlay")
        return ExternalContentionSnapshot(
            overlay_name=self.overlay_name,
            cpu_used_percent=cpu,
            ram_used_bytes=getattr(self.ram_used_bytes, level),
            gpu_used_percent=gpu,
            vram_used_bytes=getattr(self.vram_used_bytes, level),
            thermal_headroom_reduction_fraction=thermal,
            volatility=selected_volatility,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "overlay_name": self.overlay_name,
            "cpu_used_percent": self.cpu_used_percent.to_dict(),
            "ram_used_bytes": self.ram_used_bytes.to_dict(),
            "gpu_used_percent": self.gpu_used_percent.to_dict(),
            "vram_used_bytes": self.vram_used_bytes.to_dict(),
            "thermal_headroom_reduction": list(self.thermal_headroom_reduction),
            "supported_volatility": [item.value for item in self.supported_volatility],
            "external_ownership": "EXTERNAL_NOT_TASK_OWNED",
        }


@dataclass(frozen=True)
class ResidentModel:
    model_id: str
    role: ModelRole
    capability_class: ModelCapabilityClass
    path: ExecutionPath
    ram_bytes: int
    vram_bytes: int
    task_owned: bool = True
    optional_background: bool = False
    active: bool = False
    lifecycle_state: ModelResidencyState = ModelResidencyState.MODEL_RESIDENT_IDLE
    provider_generation: int | None = None
    observed_sequence: int | None = None
    fresh: bool = True

    def __post_init__(self) -> None:
        if self.active and self.lifecycle_state not in {
            ModelResidencyState.MODEL_RESIDENT_IDLE,
            ModelResidencyState.MODEL_ACTIVE_INFERENCE,
            ModelResidencyState.MODEL_CONTEXT_GROWTH,
        }:
            raise ValueError("active model has incompatible lifecycle state")
        if self.provider_generation is not None and self.provider_generation < 0:
            raise ValueError("resident model generation is invalid")
        if self.observed_sequence is not None and self.observed_sequence < 0:
            raise ValueError("resident model sequence is invalid")


@dataclass(frozen=True)
class RuntimeResourceSnapshot:
    nominal_profile: str
    logical_cpu_count: int
    cpu_relative_throughput: float
    cpu_available_percent: float
    ram_total_bytes: int
    ram_available_bytes: int
    commit_headroom_bytes: int
    gpu_available: bool
    gpu_compute_class: float
    gpu_available_percent: float
    vram_total_bytes: int
    vram_free_bytes: int
    shared_memory_bytes: int
    thermal_state: ThermalState
    gpu_thermal_state: GpuThermalState
    provider_healthy: bool
    provider_fresh: bool
    device_healthy: bool
    paging_severe: bool = False
    generation: int = 1
    sample_sequence: int = 1
    external_contention: ExternalContentionSnapshot | None = None
    resident_models: tuple[ResidentModel, ...] = field(default_factory=tuple)
    adaptive_headroom: AdaptiveRamHeadroomObservation | None = None

    def __post_init__(self) -> None:
        if self.adaptive_headroom is not None and type(self.adaptive_headroom) is not AdaptiveRamHeadroomObservation:
            raise TypeError("original adaptive RAM evidence required")
        if self.logical_cpu_count <= 0:
            raise ValueError("logical CPU count must be positive")
        if not 0 <= self.cpu_available_percent <= 100:
            raise ValueError("CPU availability is invalid")
        if not 0 <= self.gpu_available_percent <= 100:
            raise ValueError("GPU availability is invalid")
        if min(
            self.ram_total_bytes, self.ram_available_bytes, self.commit_headroom_bytes,
            self.vram_total_bytes, self.vram_free_bytes, self.shared_memory_bytes,
        ) < 0:
            raise ValueError("runtime memory values must be non-negative")
        if self.ram_available_bytes > self.ram_total_bytes:
            raise ValueError("available RAM exceeds total RAM")
        if self.vram_free_bytes > self.vram_total_bytes:
            raise ValueError("free VRAM exceeds total VRAM")


@dataclass(frozen=True)
class EffectiveRuntimeEnvelope:
    nominal_profile: str
    effective_capability_class: ModelCapabilityClass
    safe_ram_headroom_bytes: int
    safe_vram_headroom_bytes: int
    cpu_available_percent: float
    gpu_available_percent: float
    ram_reserve_bytes: int
    vram_reserve_bytes: int
    gpu_new_load_allowed: bool
    promotion_headroom_stable: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class AgentPortfolioDemand:
    portfolio_id: str
    concurrent_projections: tuple[ResourceProjection, ...]
    control_ram_bytes: int = 256 * MIB
    control_cpu_percent: float = 3.0

    @property
    def combined_ram_bytes(self) -> int:
        return self.control_ram_bytes + sum(item.ram_bytes for item in self.concurrent_projections)

    @property
    def combined_vram_bytes(self) -> int:
        return sum(item.vram_bytes for item in self.concurrent_projections)


@dataclass(frozen=True)
class AgentPortfolioTemplate:
    portfolio_id: str
    roles: tuple[ModelRole, ...]
    simultaneous_model_demands: int
    foreground_roles: tuple[ModelRole, ...]
    optional_roles: tuple[ModelRole, ...] = field(default_factory=tuple)
    background_agents: int = 0
    control_telemetry_required: bool = True

    def __post_init__(self) -> None:
        if not self.portfolio_id or not self.roles:
            raise ValueError("portfolio identity and roles are required")
        if not 1 <= self.simultaneous_model_demands <= len(self.roles):
            raise ValueError("portfolio concurrency is invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "portfolio_id": self.portfolio_id,
            "roles": [role.value for role in self.roles],
            "simultaneous_model_demands": self.simultaneous_model_demands,
            "foreground_roles": [role.value for role in self.foreground_roles],
            "optional_roles": [role.value for role in self.optional_roles],
            "background_agents": self.background_agents,
            "control_telemetry_required": self.control_telemetry_required,
        }


@dataclass(frozen=True)
class ModelSelectionRequest:
    request_id: str
    role: ModelRole
    task_complexity: TaskComplexity
    minimum_quality: ModelCapabilityClass
    requested_context_tokens: int
    batch_size: int
    latency_requirement: LatencyRequirement
    priority: WorkloadPriority
    optional: bool = False
    allow_cpu_fallback: bool = True
    allow_hybrid: bool = True
    allow_queue: bool = True
    uncertainty_override_fraction: float | None = None
    candidate_model_ids: tuple[str, ...] = field(default_factory=tuple)
    concurrent_projections: tuple[ResourceProjection, ...] = field(default_factory=tuple)
    session_key: str = "default"
    expected_generation: int | None = None

    def __post_init__(self) -> None:
        if not self.request_id or self.requested_context_tokens <= 0 or self.batch_size <= 0:
            raise ValueError("selection request identity, context, and batch are required")


@dataclass(frozen=True)
class ModelSelectionDecision:
    request_id: str
    status: SelectionStatus
    actions: tuple[SelectionAction, ...]
    selected_model_id: str | None
    selected_capability_class: ModelCapabilityClass | None
    execution_path: ExecutionPath | None
    projected_resources: ResourceProjection | None
    nominal_profile: str
    effective_capability_class: ModelCapabilityClass
    reason_codes: tuple[str, ...]
    safe_pre_admission: bool
    snapshot_generation: int
    snapshot_sequence: int
    decision_revision: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "status": self.status.value,
            "actions": [item.value for item in self.actions],
            "selected_model_id": self.selected_model_id,
            "selected_capability_class": (
                self.selected_capability_class.name
                if self.selected_capability_class is not None else None
            ),
            "execution_path": self.execution_path.value if self.execution_path else None,
            "projected_resources": (
                self.projected_resources.to_dict() if self.projected_resources else None
            ),
            "nominal_profile": self.nominal_profile,
            "effective_capability_class": self.effective_capability_class.name,
            "reason_codes": list(self.reason_codes),
            "safe_pre_admission": self.safe_pre_admission,
            "snapshot_generation": self.snapshot_generation,
            "snapshot_sequence": self.snapshot_sequence,
            "decision_revision": self.decision_revision,
        }
