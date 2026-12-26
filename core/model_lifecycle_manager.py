# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.model_registry import ModelRegistry
from schemas.model_state_schema import (
    LifecycleAction,
    LifecycleDecision,
    ModelRecord,
    ModelState,
)


LOADED_STATES = {ModelState.READY, ModelState.ACTIVE, ModelState.IDLE}


class ModelLifecycleManager:
    """Produces deterministic lifecycle decisions without executing them."""

    def __init__(self, registry: ModelRegistry) -> None:
        self.registry = registry

    def request_load(
        self,
        model_id: str,
        *,
        allow_smaller: bool = False,
        quality_mode: str | None = None,
        device: str | None = None,
        max_ram_mb: int | None = None,
        max_vram_mb: int | None = None,
    ) -> LifecycleDecision:
        requested = self.registry.get_model(model_id)
        if requested is None:
            return self._decision(LifecycleAction.NONE, model_id, None, "Model is not registered.")

        selected = self._select_model(
            requested,
            allow_smaller=allow_smaller,
            quality_mode=quality_mode,
            device=device,
            max_ram_mb=max_ram_mb,
            max_vram_mb=max_vram_mb,
        )
        if selected is None:
            return self._decision(
                LifecycleAction.NONE, model_id, None, "No compatible model satisfies the request."
            )
        if not selected.backend_available:
            return self._decision(
                LifecycleAction.BACKEND_UNAVAILABLE,
                model_id,
                selected,
                f"Backend '{selected.provider}' is unavailable; no runtime action was attempted.",
            )
        if selected.current_state in LOADED_STATES:
            return self._decision(
                LifecycleAction.REUSE, model_id, selected, "Model is already loaded; reuse it."
            )
        if selected.current_state in {ModelState.LOADING, ModelState.UNLOADING}:
            return self._decision(
                LifecycleAction.WAIT,
                model_id,
                selected,
                f"Model is already {selected.current_state.value.lower()}; duplicate load prevented.",
            )
        return self._decision(
            LifecycleAction.LOAD,
            model_id,
            selected,
            "Load is recommended; the caller is responsible for backend execution.",
        )

    def record_load_started(self, model_id: str) -> None:
        self.registry.update_state(model_id, ModelState.LOADING)

    def record_load_succeeded(self, model_id: str, *, at: datetime | str | None = None) -> None:
        timestamp = at or datetime.now(timezone.utc)
        self.registry.update_state(model_id, ModelState.READY)
        self.registry.update_timestamps(model_id, last_loaded=timestamp, last_used=timestamp)

    def record_load_failed(self, model_id: str) -> None:
        self.registry.update_state(model_id, ModelState.FAILED)

    def record_unload_succeeded(self, model_id: str) -> None:
        """Record backend-confirmed unload completion without touching a backend."""
        self.registry.update_state(model_id, ModelState.UNLOADED)

    def recommend_unloads(
        self,
        *,
        now: datetime | str | None = None,
        voice_enabled: bool = True,
        voice_purposes: tuple[str, ...] = ("speech-to-text", "text-to-speech", "voice"),
    ) -> list[LifecycleDecision]:
        evaluated_at = _datetime(now or datetime.now(timezone.utc))
        decisions: list[LifecycleDecision] = []
        for model in self.registry.list_models():
            if model.active_reference_count > 0 or model.current_state is ModelState.ACTIVE:
                decisions.append(self._decision(
                    LifecycleAction.NONE, model.model_id, model, "Active model is protected from unload."
                ))
                continue
            if model.current_state is not ModelState.IDLE:
                continue
            if not model.unload_supported:
                decisions.append(self._decision(
                    LifecycleAction.NONE, model.model_id, model, "Backend does not support unload."
                ))
                continue
            if not model.backend_available:
                decisions.append(self._decision(
                    LifecycleAction.BACKEND_UNAVAILABLE,
                    model.model_id,
                    model,
                    "Backend is unavailable; no unload action was attempted.",
                ))
                continue
            last_activity = _optional_datetime(model.last_used) or _optional_datetime(model.last_loaded)
            idle_seconds = (evaluated_at - last_activity).total_seconds() if last_activity else 0
            voice_disabled = not voice_enabled and model.purpose.lower() in voice_purposes
            if idle_seconds >= model.warm_timeout_seconds:
                reason = "Idle timeout elapsed; unload is recommended."
                if voice_disabled:
                    reason = "Voice mode is disabled and idle timeout elapsed; unload is recommended."
                decisions.append(self._decision(LifecycleAction.UNLOAD, model.model_id, model, reason))
        return decisions

    def recommend_memory_pressure_unloads(
        self, *, now: datetime | str | None = None,
        optional_model_ids: tuple[str, ...] | list[str] = (),
    ) -> list[LifecycleDecision]:
        """Order safe eviction candidates without executing backend unloads."""
        evaluated_at = _datetime(now or datetime.now(timezone.utc))
        optional = set(optional_model_ids)
        candidates: list[tuple[int, float, int, str, ModelRecord]] = []
        for model in self.registry.list_models():
            if (model.active_reference_count > 0 or model.current_state is ModelState.ACTIVE
                    or model.current_state is not ModelState.IDLE or not model.unload_supported
                    or not model.backend_available):
                continue
            last = _optional_datetime(model.last_used) or _optional_datetime(model.last_loaded)
            idle_seconds = (evaluated_at - last).total_seconds() if last else 0.0
            expired = idle_seconds >= model.warm_timeout_seconds
            if not expired and model.model_id not in optional:
                continue
            candidates.append((0 if expired else 1, -idle_seconds,
                               -(model.estimated_ram_mb + model.estimated_vram_mb), model.model_id, model))
        return [self._decision(
            LifecycleAction.UNLOAD, model.model_id, model,
            "Expired warm idle model selected for memory-pressure eviction."
            if priority == 0 else "Optional idle model selected for memory-pressure eviction.",
        ) for priority, _, _, _, model in sorted(candidates)]

    def _select_model(
        self,
        requested: ModelRecord,
        *,
        allow_smaller: bool,
        quality_mode: str | None,
        device: str | None,
        max_ram_mb: int | None,
        max_vram_mb: int | None,
    ) -> ModelRecord | None:
        def compatible(model: ModelRecord) -> bool:
            return (
                model.purpose == requested.purpose
                and (quality_mode is None or quality_mode in model.quality_modes)
                and (device != "cpu" or model.supports_cpu)
                and (device != "gpu" or model.supports_gpu)
                and (max_ram_mb is None or model.estimated_ram_mb <= max_ram_mb)
                and (max_vram_mb is None or model.estimated_vram_mb <= max_vram_mb)
            )

        if compatible(requested):
            return requested
        if not allow_smaller:
            return None
        candidates = [
            model for model in self.registry.list_models()
            if compatible(model) and model.estimated_ram_mb <= requested.estimated_ram_mb
        ]
        return min(candidates, key=lambda model: (model.estimated_ram_mb, model.estimated_vram_mb, model.model_id), default=None)

    @staticmethod
    def _decision(
        action: LifecycleAction,
        requested_model_id: str | None,
        selected: ModelRecord | str | None,
        reason: str,
    ) -> LifecycleDecision:
        model = selected if isinstance(selected, ModelRecord) else None
        selected_id = model.model_id if model else selected
        return LifecycleDecision(
            action=action,
            requested_model_id=requested_model_id,
            selected_model_id=selected_id,
            reason=reason,
            backend_available=model.backend_available if model else False,
            state=model.current_state if model else ModelState.UNKNOWN,
        )


def _datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return result.replace(tzinfo=result.tzinfo or timezone.utc)


def _optional_datetime(value: str | None) -> datetime | None:
    return _datetime(value) if value else None


def manual_self_test() -> dict[str, bool]:
    registry = ModelRegistry([
        ModelRecord("fake-large", "Fake Large", "fake", "chat", estimated_ram_mb=4096, warm_timeout_seconds=10),
        ModelRecord("fake-small", "Fake Small", "fake", "chat", estimated_ram_mb=1024),
    ])
    manager = ModelLifecycleManager(registry)
    first = manager.request_load("fake-large")
    manager.record_load_started("fake-large")
    duplicate = manager.request_load("fake-large")
    manager.record_load_succeeded("fake-large", at="2026-01-01T00:00:00+00:00")
    registry.update_state("fake-large", ModelState.IDLE)
    unloads = manager.recommend_unloads(now="2026-01-01T00:00:11+00:00")
    registry.increment_active_references("fake-large", used_at="2026-01-01T00:00:12+00:00")
    protected = manager.recommend_unloads(now="2026-01-01T01:00:00+00:00")
    results = {
        "two_models_registered": len(registry.list_models()) == 2,
        "load_recommended": first.action is LifecycleAction.LOAD,
        "duplicate_prevented": duplicate.action is LifecycleAction.WAIT,
        "idle_unload_recommended": any(item.action is LifecycleAction.UNLOAD for item in unloads),
        "active_model_protected": not any(item.action is LifecycleAction.UNLOAD for item in protected),
    }
    assert all(results.values()), results
    return results


if __name__ == "__main__":
    print(manual_self_test())
