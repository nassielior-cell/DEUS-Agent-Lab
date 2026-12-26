# SPDX-License-Identifier: MPL-2.0
"""Deterministic, advisory RAM/VRAM memory protection policy."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Mapping, Sequence

from core.model_lifecycle_manager import ModelLifecycleManager
from schemas.memory_pressure_schema import (
    MemoryPressureDecision, MemoryPressureLevel, MemoryPressureMetrics,
    MemoryProtectionAction,
)

MB = 1024 * 1024

_A = MemoryProtectionAction
_ACTIONS = {
    MemoryPressureLevel.NORMAL: (),
    MemoryPressureLevel.ELEVATED: (_A.REDUCE_CACHE,),
    MemoryPressureLevel.HIGH: (
        _A.STOP_OPTIONAL_MAINTENANCE, _A.REDUCE_CACHE, _A.REDUCE_CONTEXT_SIZE,
        _A.UNLOAD_IDLE_MODELS, _A.REDUCE_VISION_QUALITY,
        _A.REDUCE_BROWSER_CONCURRENCY, _A.PAUSE_BACKGROUND_TASKS,
    ),
    MemoryPressureLevel.CRITICAL: (
        _A.STOP_OPTIONAL_MAINTENANCE, _A.REDUCE_CACHE, _A.REDUCE_CONTEXT_SIZE,
        _A.UNLOAD_IDLE_MODELS, _A.REDUCE_VISION_QUALITY,
        _A.REDUCE_BROWSER_CONCURRENCY, _A.PAUSE_BACKGROUND_TASKS,
        _A.REJECT_HEAVY_WORKLOADS, _A.SAVE_CHECKPOINTS,
        _A.ENTER_CRITICAL_RUNTIME_MODE,
    ),
}


class MemoryPressurePolicy:
    """Classifies supplied snapshots; performs no collection or execution."""

    def __init__(self, *, lifecycle_manager: ModelLifecycleManager | None = None) -> None:
        self.lifecycle_manager = lifecycle_manager
        self._previous_level = MemoryPressureLevel.NORMAL

    def evaluate(
        self, *, telemetry_snapshot: Any, runtime_state: Any = None,
        history: Sequence[Any] = (), now: Any = None,
        optional_model_ids: Sequence[str] = (),
    ) -> MemoryPressureDecision:
        current = _payload(telemetry_snapshot)
        metrics = self._metrics(current, runtime_state, history)
        level, reasons = _classify(metrics)
        evictions: tuple[dict[str, Any], ...] = ()
        if level in {MemoryPressureLevel.HIGH, MemoryPressureLevel.CRITICAL} and self.lifecycle_manager:
            decisions = self.lifecycle_manager.recommend_memory_pressure_unloads(
                now=now, optional_model_ids=optional_model_ids,
            )
            evictions = tuple(item.to_dict() for item in decisions if item.action.value == "UNLOAD")
        recovered = _rank(level) < _rank(self._previous_level)
        self._previous_level = level
        if not reasons:
            reasons = ["RAM and available GPU metrics are within deterministic safety margins."]
        return MemoryPressureDecision(level, tuple(reasons), metrics, _ACTIONS[level], evictions, recovered)

    def _metrics(self, current: dict[str, Any], runtime_state: Any, history: Sequence[Any]) -> MemoryPressureMetrics:
        ram, commit, gpu, process = (_section(current, name) for name in ("ram", "commit", "gpu", "assistant_process"))
        old = _payload(history[0]) if history else {}
        old_ram, old_gpu, old_process = (_section(old, name) for name in ("ram", "gpu", "assistant_process"))
        total_ram, available_ram = _mb(ram.get("total_bytes")), _mb(ram.get("available_bytes"))
        total_vram, available_vram = _mb(gpu.get("memory_total_bytes")), _mb(gpu.get("memory_free_bytes"))
        model_ram = model_vram = 0.0
        if self.lifecycle_manager:
            for model in self.lifecycle_manager.registry.list_models():
                if model.current_state.value in {"READY", "ACTIVE", "IDLE"}:
                    model_ram += model.estimated_ram_mb
                    model_vram += model.estimated_vram_mb
        state = _payload(runtime_state)
        return MemoryPressureMetrics(
            total_ram_mb=total_ram, available_ram_mb=available_ram,
            ram_used_percent=_percent(ram.get("percent"), total_ram, available_ram),
            commit_used_percent=_percent(commit.get("percent"), _mb(commit.get("total_bytes")), _mb(commit.get("free_bytes"))),
            page_file_used_percent=_number(commit.get("percent")),
            assistant_memory_mb=_mb(process.get("memory_rss_bytes")), loaded_model_ram_mb=model_ram,
            total_vram_mb=total_vram, available_vram_mb=available_vram,
            vram_used_percent=_percent(None, total_vram, available_vram), loaded_model_vram_mb=model_vram,
            working_set_trend_mb=_delta(_mb(process.get("memory_rss_bytes")), _mb(old_process.get("memory_rss_bytes"))),
            available_ram_trend_mb=_delta(available_ram, _mb(old_ram.get("available_bytes"))),
            available_vram_trend_mb=_delta(available_vram, _mb(old_gpu.get("memory_free_bytes"))),
            runtime_state=str(state.get("primary_state", state.get("state", "UNKNOWN"))).upper(),
            gpu_metrics_available=total_vram is not None and available_vram is not None,
        )


def _classify(m: MemoryPressureMetrics) -> tuple[MemoryPressureLevel, list[str]]:
    scores: list[tuple[MemoryPressureLevel, str]] = []
    def add(level: MemoryPressureLevel, condition: bool, reason: str) -> None:
        if condition: scores.append((level, reason))
    add(MemoryPressureLevel.CRITICAL, m.available_ram_mb is not None and m.available_ram_mb < 512, "Available RAM is below 512 MB.")
    add(MemoryPressureLevel.CRITICAL, (m.commit_used_percent or 0) >= 95, "Commit/page-file usage is at least 95%.")
    add(MemoryPressureLevel.CRITICAL, m.gpu_metrics_available and (m.available_vram_mb or 0) < 256, "Available VRAM is below 256 MB.")
    add(MemoryPressureLevel.CRITICAL, m.runtime_state == "CRITICAL", "Runtime State Analyzer reports CRITICAL.")
    add(MemoryPressureLevel.HIGH, m.available_ram_mb is not None and m.available_ram_mb < 1024, "Available RAM is below 1 GB.")
    add(MemoryPressureLevel.HIGH, (m.commit_used_percent or 0) >= 90, "Commit/page-file usage is at least 90%.")
    add(MemoryPressureLevel.HIGH, m.gpu_metrics_available and (m.available_vram_mb or 0) < 512, "Available VRAM is below 512 MB.")
    add(MemoryPressureLevel.HIGH, m.runtime_state in {"MEMORY_PRESSURE", "GPU_PRESSURE"}, "Runtime State Analyzer reports memory pressure.")
    add(MemoryPressureLevel.ELEVATED, m.available_ram_mb is not None and m.available_ram_mb < 2048, "Available RAM is below 2 GB.")
    add(MemoryPressureLevel.ELEVATED, (m.commit_used_percent or 0) >= 80, "Commit/page-file usage is at least 80%.")
    add(MemoryPressureLevel.ELEVATED, m.gpu_metrics_available and (m.available_vram_mb or 0) < 1024, "Available VRAM is below 1 GB.")
    add(MemoryPressureLevel.ELEVATED, (m.available_ram_trend_mb or 0) <= -512 or (m.working_set_trend_mb or 0) >= 512, "Historical working-set/RAM trend is deteriorating by at least 512 MB.")
    if not scores: return MemoryPressureLevel.NORMAL, []
    level = max((item[0] for item in scores), key=_rank)
    return level, [reason for candidate, reason in scores if _rank(candidate) <= _rank(level)]


def _rank(level: MemoryPressureLevel) -> int:
    return list(MemoryPressureLevel).index(level)
def _payload(value: Any) -> dict[str, Any]:
    if value is None: return {}
    if hasattr(value, "to_dict"): value = value.to_dict()
    elif is_dataclass(value): value = asdict(value)
    return dict(value) if isinstance(value, Mapping) else {}
def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    return dict(value) if isinstance(value, Mapping) else {}
def _number(value: Any) -> float | None:
    try: return float(value) if value is not None else None
    except (TypeError, ValueError): return None
def _mb(value: Any) -> float | None:
    number = _number(value)
    return round(number / MB, 2) if number is not None else None
def _percent(explicit: Any, total: float | None, available: float | None) -> float | None:
    value = _number(explicit)
    if value is not None: return value
    if total and available is not None: return round((total - available) / total * 100, 2)
    return None
def _delta(current: float | None, old: float | None) -> float | None:
    return round(current - old, 2) if current is not None and old is not None else None
