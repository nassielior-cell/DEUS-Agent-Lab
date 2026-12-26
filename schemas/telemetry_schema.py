# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import copy
import json
import math
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from schemas.thermal_resource_schema import ThermalThrottlingStatus


class PollingMode(str, Enum):
    IDLE = "IDLE"
    NORMAL = "NORMAL"
    PRESSURE = "PRESSURE"
    CRITICAL = "CRITICAL"


class MetricStatus(str, Enum):
    OK = "OK"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    UNSUPPORTED = "UNSUPPORTED"
    ERROR = "ERROR"
    STALE = "STALE"
    WARMING_UP = "WARMING_UP"


@dataclass
class MetricProvenance:
    """Provider, semantic, physical-source, unit, and freshness facts."""

    source: str = "unknown"
    scope: str = "unknown"
    units: dict[str, str] = field(default_factory=dict)
    observed_at: str | None = None
    age_seconds: float | None = None
    freshness_threshold_seconds: float | None = None
    fallback_status: str | None = None
    fallback_source: str | None = None
    collection_duration_ms: float | None = None
    attempted_source: str | None = None
    cached_observation_collection_duration_ms: float | None = None
    semantic_id: str | None = None
    physical_device_ref: str | None = None
    device_class: str | None = None
    device_vendor: str | None = None
    device_model: str | None = None
    provider_id: str | None = None
    provider_instance_ref: str | None = None
    provider_sensor_ref: str | None = None
    provider_sensor_class: str | None = None
    aggregation_semantics: str | None = None
    binding_confidence: str | None = None
    availability_reason: str | None = None
    provider_generation: str | int | None = None
    truth_class: str | None = None

    def __post_init__(self) -> None:
        self.source = str(self.source or "unknown")
        self.scope = str(self.scope or "unknown")
        self.units = {str(key): str(value) for key, value in (self.units or {}).items()}
        self.age_seconds = _finite_non_negative_or_none(self.age_seconds)
        self.freshness_threshold_seconds = _finite_non_negative_or_none(
            self.freshness_threshold_seconds
        )
        self.collection_duration_ms = _finite_non_negative_or_none(
            self.collection_duration_ms
        )
        self.attempted_source = (
            str(self.attempted_source) if self.attempted_source is not None else None
        )
        self.cached_observation_collection_duration_ms = _finite_non_negative_or_none(
            self.cached_observation_collection_duration_ms
        )
        for name in (
            "semantic_id",
            "physical_device_ref",
            "device_class",
            "device_vendor",
            "device_model",
            "provider_id",
            "provider_instance_ref",
            "provider_sensor_ref",
            "provider_sensor_class",
            "aggregation_semantics",
            "binding_confidence",
            "availability_reason",
            "truth_class",
        ):
            value = getattr(self, name)
            setattr(self, name, str(value).strip() if value is not None else None)
        if self.provider_generation is not None:
            self.provider_generation = str(self.provider_generation)


@dataclass
class CpuTelemetry:
    total_percent: float | None = None
    per_core_percent: list[float] | None = None
    physical_cores: int | None = None
    logical_cores: int | None = None
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)


@dataclass
class CpuThermalTelemetry:
    device_identity: str | None = None
    physical_device_ref: str | None = None
    device_vendor: str | None = None
    device_model: str | None = None
    provider_instance_ref: str | None = None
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
    throttling_active: bool | None = None
    throttling_status: ThermalThrottlingStatus = ThermalThrottlingStatus.UNAVAILABLE
    critical_thermal_state: bool | None = None
    throttling_reasons: list[str] = field(default_factory=list)
    package_power_watts: float | None = None
    maximum_clock_mhz: float | None = None
    provider_generation: str | None = None
    provider_sequence: int | None = None
    sensor_identities: list[str] = field(default_factory=list)
    source: str = "unknown"
    status: MetricStatus = MetricStatus.UNKNOWN
    error: str | None = None
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    field_status: dict[str, MetricStatus] = field(default_factory=dict)
    field_provenance: dict[str, MetricProvenance] = field(default_factory=dict)
    field_reason: dict[str, str] = field(default_factory=dict)
    # These are distinct observations, never aliases for CPU Package.
    die_temperature_celsius: float | None = None
    tctl_tdie_temperature_celsius: float | None = None
    tctl_temperature_celsius: float | None = None


CPU_TEMPERATURE_FIELDS = (
    "package_temperature_celsius", "die_temperature_celsius",
    "tctl_tdie_temperature_celsius", "maximum_core_temperature_celsius",
    "tctl_temperature_celsius",
)
CPU_TEMPERATURE_METRICS = dict(zip(CPU_TEMPERATURE_FIELDS, (
    "system_cpu_temperature_celsius", "system_cpu_die_temperature_celsius",
    "system_cpu_tctl_tdie_temperature_celsius", "system_cpu_max_core_temperature_celsius",
    "system_cpu_tctl_temperature_celsius",
)))


def cpu_temperature_observation(thermal: CpuThermalTelemetry, name: str, *, at: str):
    """Read a current field without promoting family health or declared age.

    The caller supplies the canonical snapshot time, including its currentness
    refresh. Stable numeric readings remain legitimate; observation time cannot
    be refreshed by projecting/caching a value.
    """
    provenance = thermal.field_provenance.get(name, thermal.provenance)
    status = thermal.field_status.get(name, thermal.status)
    value = getattr(thermal, name)
    if status is not MetricStatus.OK:
        return None, status, provenance
    if value is None:
        return None, MetricStatus.UNAVAILABLE, provenance
    if type(value) not in (int, float) or not math.isfinite(value) or not -20 <= value <= 150:
        return None, MetricStatus.ERROR, provenance
    try:
        observed = datetime.fromisoformat(provenance.observed_at.replace("Z", "+00:00"))
        current = datetime.fromisoformat(at.replace("Z", "+00:00"))
        if observed.utcoffset() is None or current.utcoffset() is None:
            raise ValueError("aware_observation_time_required")
        elapsed = (current - observed).total_seconds()
        age, threshold = provenance.age_seconds, provenance.freshness_threshold_seconds
        if (type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold <= 0
                or (age is not None and (type(age) not in (int, float) or not math.isfinite(age) or age < 0))
                or elapsed < -.25 or max(elapsed, age or 0) > threshold):
            return None, MetricStatus.STALE, provenance
        if (provenance.provider_id == thermal.provenance.provider_id
                and provenance.provider_generation is not None and thermal.provider_generation is not None
                and str(provenance.provider_generation) != str(thermal.provider_generation)):
            return None, MetricStatus.STALE, provenance
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None, MetricStatus.STALE, provenance
    return value, MetricStatus.OK, provenance


def preferred_cpu_temperature(thermal: CpuThermalTelemetry, *, at: str):
    """Deterministic projection preference; preserve the chosen field semantics."""
    for name in CPU_TEMPERATURE_FIELDS:
        value, status, provenance = cpu_temperature_observation(thermal, name, at=at)
        if status is MetricStatus.OK:
            return name, value, provenance
    return None


@dataclass
class RamTelemetry:
    total_bytes: int | None = None
    available_bytes: int | None = None
    used_bytes: int | None = None
    percent: float | None = None
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)


@dataclass
class CommitTelemetry:
    total_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None
    percent: float | None = None
    commit_total_bytes: int | None = None
    commit_limit_bytes: int | None = None
    commit_peak_bytes: int | None = None
    commit_headroom_bytes: int | None = None
    system_cache_bytes: int | None = None
    page_size_bytes: int | None = None
    pages_per_second: float | None = None
    page_reads_per_second: float | None = None
    page_writes_per_second: float | None = None
    source: str = "unknown"
    commit_source: str = "unknown"
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    commit_provenance: MetricProvenance = field(default_factory=MetricProvenance)
    paging_status: MetricStatus = MetricStatus.UNKNOWN
    paging_provenance: MetricProvenance = field(default_factory=MetricProvenance)
    # Optional original local-PDH interval identity. Legacy/protected payloads
    # without these facts cannot establish a sustained monotonic paging duration.
    paging_provider_generation: str | None = None
    paging_sample_sequence: int | None = None
    paging_interval_start_monotonic_seconds: float | None = None
    paging_interval_end_monotonic_seconds: float | None = None
    paging_collection_duration_seconds: float | None = None
    paging_clock_id: str | None = None


@dataclass
class DiskTelemetry:
    path: str | None = None
    total_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None
    percent: float | None = None
    read_bytes: int | None = None
    write_bytes: int | None = None
    read_count: int | None = None
    write_count: int | None = None
    source: str = "psutil"
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    field_status: dict[str, MetricStatus] = field(default_factory=dict)
    field_provenance: dict[str, MetricProvenance] = field(default_factory=dict)
    field_reason: dict[str, str] = field(default_factory=dict)


@dataclass
class NetworkTelemetry:
    receive_bytes: int | None = None
    send_bytes: int | None = None
    receive_bytes_per_second: float | None = None
    send_bytes_per_second: float | None = None
    adapter_count: int | None = None
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    error: str | None = None
    field_status: dict[str, MetricStatus] = field(default_factory=dict)
    field_provenance: dict[str, MetricProvenance] = field(default_factory=dict)
    field_reason: dict[str, str] = field(default_factory=dict)


@dataclass
class ProcessTelemetry:
    pid: int | None = None
    create_time: float | None = None
    name: str | None = None
    executable_identity: str | None = None
    cpu_percent: float | None = None
    cpu_percent_normalized_system: float | None = None
    memory_rss_bytes: int | None = None
    memory_vms_bytes: int | None = None
    private_bytes: int | None = None
    page_fault_count: int | None = None
    memory_percent: float | None = None
    thread_count: int | None = None
    child_process_count: int | None = None
    open_files_count: int | None = None
    status: MetricStatus = MetricStatus.UNKNOWN
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    field_status: dict[str, MetricStatus] = field(default_factory=dict)
    field_provenance: dict[str, MetricProvenance] = field(default_factory=dict)
    field_reason: dict[str, str] = field(default_factory=dict)


@dataclass
class GpuTelemetry:
    name: str | None = None
    physical_device_ref: str | None = None
    device_vendor: str | None = None
    device_model: str | None = None
    provider_instance_ref: str | None = None
    utilization_percent: float | None = None
    memory_utilization_percent: float | None = None
    memory_total_bytes: int | None = None
    memory_used_bytes: int | None = None
    memory_free_bytes: int | None = None
    temperature_celsius: float | None = None
    device_thermal_limit_celsius: float | None = None
    hotspot_temperature_celsius: float | None = None
    memory_temperature_celsius: float | None = None
    fan_speed_percent: float | None = None
    throttling_active: bool | None = None
    power_throttling_active: bool | None = None
    throttling_reasons: list[str] = field(default_factory=list)
    graphics_clock_mhz: float | None = None
    memory_clock_mhz: float | None = None
    power_draw_watts: float | None = None
    power_limit_watts: float | None = None
    device_uuid: str | None = None
    pci_bus_id: str | None = None
    provider_generation: str | int | None = None
    field_status: dict[str, MetricStatus] = field(default_factory=dict)
    field_provenance: dict[str, MetricProvenance] = field(default_factory=dict)
    field_reason: dict[str, str] = field(default_factory=dict)
    source: str = "unknown"
    status: MetricStatus = MetricStatus.UNKNOWN
    error: str | None = None
    provenance: MetricProvenance = field(default_factory=MetricProvenance)


@dataclass
class BatteryTelemetry:
    present: bool | None = None
    percent: float | None = None
    power_plugged: bool | None = None
    seconds_left: int | None = None
    source: str = "psutil"
    status: MetricStatus = MetricStatus.UNKNOWN
    error: str | None = None
    provenance: MetricProvenance = field(default_factory=MetricProvenance)


@dataclass
class AssistantRuntimeTelemetry:
    worker_count: int | None = None
    active_task_count: int | None = None
    loaded_model_state: str = "unknown"
    status: MetricStatus = MetricStatus.UNKNOWN
    worker_count_status: MetricStatus = MetricStatus.UNKNOWN
    worker_count_source: str = "unconfigured"
    worker_count_scope: str = "runtime"
    os_child_process_count: int | None = None
    os_child_process_status: MetricStatus = MetricStatus.UNKNOWN
    os_child_process_source: str = "psutil.Process.children"
    os_child_process_scope: str = "OS_CHILD_PROCESS_COUNT"
    provenance: MetricProvenance = field(default_factory=MetricProvenance)
    worker_count_provenance: MetricProvenance = field(default_factory=MetricProvenance)


METRIC_FIELDS = (
    "cpu",
    "cpu_thermal",
    "ram",
    "commit",
    "disk",
    "network",
    "assistant_process",
    "gpu",
    "battery",
    "assistant_runtime",
)


@dataclass
class TelemetrySnapshot:
    timestamp: str
    polling_mode: PollingMode
    polling_interval_seconds: float
    running: bool
    cpu: CpuTelemetry = field(default_factory=CpuTelemetry)
    cpu_thermal: CpuThermalTelemetry = field(default_factory=CpuThermalTelemetry)
    ram: RamTelemetry = field(default_factory=RamTelemetry)
    commit: CommitTelemetry = field(default_factory=CommitTelemetry)
    disk: DiskTelemetry = field(default_factory=DiskTelemetry)
    network: NetworkTelemetry = field(default_factory=NetworkTelemetry)
    assistant_process: ProcessTelemetry = field(default_factory=ProcessTelemetry)
    gpu: GpuTelemetry = field(default_factory=GpuTelemetry)
    cpu_thermal_devices: list[CpuThermalTelemetry] = field(default_factory=list)
    gpu_devices: list[GpuTelemetry] = field(default_factory=list)
    hardware_provider_states: list[dict[str, Any]] = field(default_factory=list)
    hardware_provider_discovery: dict[str, Any] = field(default_factory=dict)
    hardware_metric_observations: list[dict[str, Any]] = field(default_factory=list)
    hardware_selected_metric_adapters: list[list[str]] = field(default_factory=list)
    hardware_provider_consistency: list[dict[str, Any]] = field(default_factory=list)
    hardware_provider_conflicts: list[str] = field(default_factory=list)
    removed_hardware_device_identities: list[str] = field(default_factory=list)
    hardware_provider_selection_changes: list[str] = field(default_factory=list)
    battery: BatteryTelemetry = field(default_factory=BatteryTelemetry)
    assistant_runtime: AssistantRuntimeTelemetry = field(default_factory=AssistantRuntimeTelemetry)
    warnings: list[str] = field(default_factory=list)
    status: MetricStatus = MetricStatus.UNKNOWN
    sample_sequence: int = 0
    collection_duration_ms: float | None = None
    freshness_threshold_seconds: float | None = None
    schema_version: int = 3
    # Reference clock for currentness checks, distinct from observation time.
    currentness_checked_at: str | None = None

    def __post_init__(self) -> None:
        self.polling_mode = _enum_value(PollingMode, self.polling_mode)
        self.status = _enum_value(MetricStatus, self.status)
        self.polling_interval_seconds = _finite_non_negative(
            self.polling_interval_seconds, "polling_interval_seconds"
        )
        self.collection_duration_ms = _finite_non_negative_or_none(
            self.collection_duration_ms
        )
        self.freshness_threshold_seconds = _finite_non_negative_or_none(
            self.freshness_threshold_seconds
        )
        self.sample_sequence = max(0, int(self.sample_sequence))
        for name in METRIC_FIELDS:
            metric = getattr(self, name)
            metric.status = _enum_value(MetricStatus, metric.status)
            if isinstance(metric.provenance, dict):
                metric.provenance = MetricProvenance(**metric.provenance)
        for metric in (
            self.cpu_thermal,
            self.disk,
            self.network,
            self.assistant_process,
            self.gpu,
        ):
            metric.field_status = {
                str(key): _enum_value(MetricStatus, value)
                for key, value in metric.field_status.items()
            }
            metric.field_reason = {
                str(key): str(value)
                for key, value in metric.field_reason.items()
                if str(value).strip()
            }
            metric.field_provenance = {
                str(key): (
                    value
                    if isinstance(value, MetricProvenance)
                    else MetricProvenance(**value)
                )
                for key, value in metric.field_provenance.items()
            }
        if isinstance(self.commit.commit_provenance, dict):
            self.commit.commit_provenance = MetricProvenance(
                **self.commit.commit_provenance
            )
        self.commit.paging_status = _enum_value(MetricStatus, self.commit.paging_status)
        if isinstance(self.commit.paging_provenance, dict):
            self.commit.paging_provenance = MetricProvenance(**self.commit.paging_provenance)
        self.cpu_thermal_devices = [
            _coerce_cpu_thermal_device(value) for value in self.cpu_thermal_devices
        ]
        self.gpu_devices = [_coerce_gpu_device(value) for value in self.gpu_devices]
        self.assistant_runtime.worker_count_status = _enum_value(
            MetricStatus, self.assistant_runtime.worker_count_status
        )
        self.assistant_runtime.os_child_process_status = _enum_value(
            MetricStatus, self.assistant_runtime.os_child_process_status
        )
        if isinstance(self.assistant_runtime.worker_count_provenance, dict):
            self.assistant_runtime.worker_count_provenance = MetricProvenance(
                **self.assistant_runtime.worker_count_provenance
            )
        runtime = self.assistant_runtime
        if (
            runtime.worker_count_source != "unconfigured"
            and runtime.worker_count_status
            in {MetricStatus.OK, MetricStatus.WARMING_UP}
        ):
            provenance_status = worker_count_provenance_status(
                runtime.worker_count_provenance
            )
            if provenance_status != MetricStatus.OK:
                runtime.worker_count_status = provenance_status
                runtime.status = provenance_status

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    def refreshed(
        self,
        *,
        now: datetime | str | None = None,
        future_tolerance_seconds: float = 1.0,
    ) -> "TelemetrySnapshot":
        """Return a copy whose OK/WARMING_UP metric states reflect current age."""
        result = copy.deepcopy(self)
        now_value = _coerce_utc(now) if now is not None else datetime.now(timezone.utc)
        result.currentness_checked_at = now_value.isoformat()
        result.status = classify_observation_status(
            result.status,
            result.timestamp,
            now=now_value,
            freshness_threshold_seconds=result.freshness_threshold_seconds,
            future_tolerance_seconds=future_tolerance_seconds,
        )
        for name in METRIC_FIELDS:
            metric = getattr(result, name)
            provenance = metric.provenance
            observed_at = provenance.observed_at or result.timestamp
            threshold = (
                provenance.freshness_threshold_seconds
                if provenance.freshness_threshold_seconds is not None
                else result.freshness_threshold_seconds
            )
            metric.status = classify_observation_status(
                metric.status,
                observed_at,
                now=now_value,
                freshness_threshold_seconds=threshold,
                future_tolerance_seconds=future_tolerance_seconds,
            )
            provenance.age_seconds = observation_age_seconds(
                observed_at,
                now=now_value,
                future_tolerance_seconds=future_tolerance_seconds,
            )
        paging = result.commit.paging_provenance
        result.commit.paging_status = classify_observation_status(
            result.commit.paging_status, paging.observed_at, now=now_value,
            freshness_threshold_seconds=paging.freshness_threshold_seconds,
            future_tolerance_seconds=future_tolerance_seconds,
        )
        paging.age_seconds = observation_age_seconds(
            paging.observed_at, now=now_value,
            future_tolerance_seconds=future_tolerance_seconds,
        )
        for metric in (*result.cpu_thermal_devices, *result.gpu_devices):
            provenance = metric.provenance
            observed_at = provenance.observed_at or result.timestamp
            threshold = (
                provenance.freshness_threshold_seconds
                if provenance.freshness_threshold_seconds is not None
                else result.freshness_threshold_seconds
            )
            metric.status = classify_observation_status(
                metric.status,
                observed_at,
                now=now_value,
                freshness_threshold_seconds=threshold,
                future_tolerance_seconds=future_tolerance_seconds,
            )
            provenance.age_seconds = observation_age_seconds(
                observed_at,
                now=now_value,
                future_tolerance_seconds=future_tolerance_seconds,
            )
        for metric in (
            result.cpu_thermal,
            result.disk,
            result.network,
            result.gpu,
            *result.cpu_thermal_devices,
            *result.gpu_devices,
        ):
            for field_name, field_provenance in metric.field_provenance.items():
                observed_at = field_provenance.observed_at or result.timestamp
                threshold = (
                    field_provenance.freshness_threshold_seconds
                    if field_provenance.freshness_threshold_seconds is not None
                    else result.freshness_threshold_seconds
                )
                prior_status = metric.field_status.get(field_name, metric.status)
                metric.field_status[field_name] = classify_observation_status(
                    prior_status,
                    observed_at,
                    now=now_value,
                    freshness_threshold_seconds=threshold,
                    future_tolerance_seconds=future_tolerance_seconds,
                )
                field_provenance.age_seconds = observation_age_seconds(
                    observed_at,
                    now=now_value,
                    future_tolerance_seconds=future_tolerance_seconds,
                )
        runtime = result.assistant_runtime
        worker_provenance = runtime.worker_count_provenance
        if runtime.worker_count_source != "unconfigured":
            provenance_status = worker_count_provenance_status(worker_provenance)
            if provenance_status == MetricStatus.OK:
                runtime.worker_count_status = classify_observation_status(
                    runtime.worker_count_status,
                    worker_provenance.observed_at,
                    now=now_value,
                    freshness_threshold_seconds=(
                        worker_provenance.freshness_threshold_seconds
                    ),
                    future_tolerance_seconds=future_tolerance_seconds,
                )
                worker_provenance.age_seconds = observation_age_seconds(
                    worker_provenance.observed_at,
                    now=now_value,
                    future_tolerance_seconds=future_tolerance_seconds,
                )
            elif runtime.worker_count_status in {
                MetricStatus.OK,
                MetricStatus.WARMING_UP,
            }:
                runtime.worker_count_status = provenance_status
                worker_provenance.age_seconds = None
            runtime.status = runtime.worker_count_status
        return result

    def control_safe(self, *, now: datetime | str | None = None) -> bool:
        refreshed = self.refreshed(now=now)
        required = (
            refreshed.cpu.status,
            refreshed.ram.status,
            refreshed.assistant_process.status,
        )
        runtime = refreshed.assistant_runtime
        worker_safe = (
            runtime.worker_count_source == "unconfigured"
            or runtime.worker_count_status == MetricStatus.OK
        )
        return refreshed.status == MetricStatus.OK and all(
            status == MetricStatus.OK for status in required
        ) and worker_safe

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TelemetrySnapshot":
        known_fields = {item.name for item in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known_fields}
        for key, value_type in (
            ("cpu", CpuTelemetry),
            ("cpu_thermal", CpuThermalTelemetry),
            ("ram", RamTelemetry),
            ("commit", CommitTelemetry),
            ("disk", DiskTelemetry),
            ("network", NetworkTelemetry),
            ("assistant_process", ProcessTelemetry),
            ("gpu", GpuTelemetry),
            ("battery", BatteryTelemetry),
            ("assistant_runtime", AssistantRuntimeTelemetry),
        ):
            value = filtered.get(key)
            if isinstance(value, dict):
                payload = dict(value)
                if isinstance(payload.get("provenance"), dict):
                    payload["provenance"] = MetricProvenance(**payload["provenance"])
                if "status" in payload:
                    payload["status"] = _enum_value(MetricStatus, payload["status"])
                if key in {"cpu_thermal", "disk", "network", "gpu"}:
                    payload["field_status"] = {
                        str(name): _enum_value(MetricStatus, status)
                        for name, status in (payload.get("field_status") or {}).items()
                    }
                    payload["field_provenance"] = {
                        str(name): (
                            provenance
                            if isinstance(provenance, MetricProvenance)
                            else MetricProvenance(**provenance)
                        )
                        for name, provenance in (
                            payload.get("field_provenance") or {}
                        ).items()
                    }
                    payload["field_reason"] = {
                        str(name): str(reason)
                        for name, reason in (payload.get("field_reason") or {}).items()
                        if str(reason).strip()
                    }
                if key == "commit" and isinstance(
                    payload.get("commit_provenance"), dict
                ):
                    payload["commit_provenance"] = MetricProvenance(
                        **payload["commit_provenance"]
                    )
                if key == "assistant_runtime":
                    for status_key in ("worker_count_status", "os_child_process_status"):
                        if status_key in payload:
                            payload[status_key] = _enum_value(
                                MetricStatus, payload[status_key]
                            )
                    if isinstance(payload.get("worker_count_provenance"), dict):
                        payload["worker_count_provenance"] = MetricProvenance(
                            **payload["worker_count_provenance"]
                        )
                filtered[key] = value_type(**payload)
        filtered["cpu_thermal_devices"] = [
            _coerce_cpu_thermal_device(value)
            for value in filtered.get("cpu_thermal_devices", [])
        ]
        filtered["gpu_devices"] = [
            _coerce_gpu_device(value) for value in filtered.get("gpu_devices", [])
        ]
        # Schema-v1 snapshots had no aggregate status or freshness contract.
        if "status" not in filtered:
            filtered["status"] = MetricStatus.UNKNOWN
        if "schema_version" not in filtered:
            filtered["schema_version"] = 2
        return cls(**filtered)


def _coerce_cpu_thermal_device(
    value: CpuThermalTelemetry | dict[str, Any],
) -> CpuThermalTelemetry:
    if isinstance(value, CpuThermalTelemetry):
        result = value
    else:
        payload = dict(value)
        if isinstance(payload.get("provenance"), dict):
            payload["provenance"] = MetricProvenance(**payload["provenance"])
        payload["field_status"] = {
            str(name): _enum_value(MetricStatus, status)
            for name, status in (payload.get("field_status") or {}).items()
        }
        payload["field_provenance"] = {
            str(name): (
                provenance
                if isinstance(provenance, MetricProvenance)
                else MetricProvenance(**provenance)
            )
            for name, provenance in (payload.get("field_provenance") or {}).items()
        }
        payload["field_reason"] = {
            str(name): str(reason)
            for name, reason in (payload.get("field_reason") or {}).items()
            if str(reason).strip()
        }
        result = CpuThermalTelemetry(**payload)
    result.status = _enum_value(MetricStatus, result.status)
    result.field_status = {
        str(name): _enum_value(MetricStatus, status)
        for name, status in result.field_status.items()
    }
    return result


def _coerce_gpu_device(value: GpuTelemetry | dict[str, Any]) -> GpuTelemetry:
    if isinstance(value, GpuTelemetry):
        result = value
    else:
        payload = dict(value)
        if isinstance(payload.get("provenance"), dict):
            payload["provenance"] = MetricProvenance(**payload["provenance"])
        payload["field_status"] = {
            str(name): _enum_value(MetricStatus, status)
            for name, status in (payload.get("field_status") or {}).items()
        }
        payload["field_provenance"] = {
            str(name): (
                provenance
                if isinstance(provenance, MetricProvenance)
                else MetricProvenance(**provenance)
            )
            for name, provenance in (payload.get("field_provenance") or {}).items()
        }
        payload["field_reason"] = {
            str(name): str(reason)
            for name, reason in (payload.get("field_reason") or {}).items()
            if str(reason).strip()
        }
        result = GpuTelemetry(**payload)
    result.status = _enum_value(MetricStatus, result.status)
    result.field_status = {
        str(name): _enum_value(MetricStatus, status)
        for name, status in result.field_status.items()
    }
    result.field_reason = {
        str(name): str(reason)
        for name, reason in result.field_reason.items()
        if str(reason).strip()
    }
    return result


def observation_age_seconds(
    observed_at: datetime | str | None,
    *,
    now: datetime | str | None = None,
    future_tolerance_seconds: float = 1.0,
) -> float | None:
    try:
        observed = _coerce_utc(observed_at)
        current = _coerce_utc(now) if now is not None else datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return None
    delta = (current - observed).total_seconds()
    if delta < -abs(float(future_tolerance_seconds)):
        return None
    return round(max(0.0, delta), 6)


def worker_count_provenance_status(
    provenance: MetricProvenance,
) -> MetricStatus:
    """Return whether configured-worker provenance is locally authoritative."""
    if (
        provenance.source != "configured_worker_count_provider"
        or provenance.scope != "localagent_runtime_workers"
        or provenance.units
        not in (
            {"worker_count": "localagent_runtime_worker_count"},
            {"value": "count"},
        )
        or provenance.observed_at is None
        or provenance.freshness_threshold_seconds is None
        or provenance.collection_duration_ms is None
    ):
        return MetricStatus.UNKNOWN
    try:
        _coerce_utc(provenance.observed_at)
    except (TypeError, ValueError):
        return MetricStatus.ERROR
    return MetricStatus.OK


def classify_observation_status(
    status: MetricStatus | str,
    observed_at: datetime | str | None,
    *,
    now: datetime | str | None = None,
    freshness_threshold_seconds: float | None,
    future_tolerance_seconds: float = 1.0,
) -> MetricStatus:
    current_status = _enum_value(MetricStatus, status)
    if current_status not in {MetricStatus.OK, MetricStatus.WARMING_UP}:
        return current_status
    try:
        observed = _coerce_utc(observed_at)
        current = _coerce_utc(now) if now is not None else datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return MetricStatus.ERROR
    delta = (current - observed).total_seconds()
    if delta < -abs(float(future_tolerance_seconds)):
        return MetricStatus.ERROR
    threshold = _finite_non_negative_or_none(freshness_threshold_seconds)
    if threshold is not None and delta > threshold:
        return MetricStatus.STALE
    return current_status


def _coerce_utc(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise TypeError("timestamp is required")
    if parsed.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _enum_value(enum_type: type[Enum], value: Any) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(str(value))
    except ValueError as exc:
        raise ValueError(f"invalid {enum_type.__name__}: {value}") from exc


def _finite_non_negative(value: Any, name: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{name} must be finite and non-negative")
    return parsed


def _finite_non_negative_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return _finite_non_negative(value, "value")
    except (TypeError, ValueError):
        return None


def _json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value
