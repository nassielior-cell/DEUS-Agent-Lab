# SPDX-License-Identifier: MPL-2.0
"""Canonical pre-model registry for component metadata and resource descriptors.

This deterministic foundation stores descriptors only.  It has no provider,
download, connection, load, inference, or backend-execution API.  The legacy
``core.model_registry.ModelRegistry`` and
``core.model_resource_selection.ModelRegistry`` names are compatibility aliases
to this one implementation and therefore cannot diverge into separate truths.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import RLock
from typing import Any, Iterable

from schemas.model_resource_schema import (
    ModelAdapterRegistration,
    ModelResourceEnvelope,
    ModelRole,
    ResourceProjection,
)
from schemas.model_state_schema import ModelRecord, ModelState


@dataclass(slots=True)
class _ObservedLocalEnvelope:
    count: int = 0
    ram_peak_bytes: int = 0
    vram_peak_bytes: int = 0
    cpu_peak_percent: float = 0.0
    gpu_peak_percent: float = 0.0
    ram_typical_ema: float = 0.0
    vram_typical_ema: float = 0.0

    def add(self, projection: ResourceProjection) -> None:
        self.count += 1
        self.ram_peak_bytes = max(self.ram_peak_bytes, projection.ram_bytes)
        self.vram_peak_bytes = max(self.vram_peak_bytes, projection.vram_bytes)
        self.cpu_peak_percent = max(self.cpu_peak_percent, projection.cpu_percent)
        self.gpu_peak_percent = max(self.gpu_peak_percent, projection.gpu_percent)
        alpha = min(0.2, 1.0 / self.count)
        if self.count == 1:
            self.ram_typical_ema = float(projection.ram_bytes)
            self.vram_typical_ema = float(projection.vram_bytes)
        else:
            self.ram_typical_ema = (
                (1 - alpha) * self.ram_typical_ema + alpha * projection.ram_bytes
            )
            self.vram_typical_ema = (
                (1 - alpha) * self.vram_typical_ema + alpha * projection.vram_bytes
            )


class ModelComponentRegistry:
    """One lock and identity boundary for all disconnected pre-model descriptors."""

    def __init__(
        self,
        components: Iterable[
            ModelRecord | ModelResourceEnvelope | dict[str, Any]
        ] = (),
    ) -> None:
        self._lock = RLock()
        self._model_records: dict[str, ModelRecord] = {}
        self._resource_envelopes: dict[str, ModelResourceEnvelope] = {}
        self._observations: dict[tuple[str, str, str], _ObservedLocalEnvelope] = {}
        for component in components:
            if isinstance(component, ModelResourceEnvelope):
                self.register(component)
            else:
                self.register_model(component)

    @classmethod
    def from_json_file(cls, path: str | Path) -> "ModelComponentRegistry":
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ValueError("model registry JSON must contain a models array")
        return cls(data["models"])

    # Lifecycle metadata facade -------------------------------------------------
    def register_model(
        self, model: ModelRecord | dict[str, Any], *, replace: bool = False
    ) -> ModelRecord:
        record = model if isinstance(model, ModelRecord) else ModelRecord.from_dict(model)
        with self._lock:
            if record.model_id in self._model_records and not replace:
                raise ValueError(f"model already registered: {record.model_id}")
            self._model_records[record.model_id] = record
            return record

    def unregister_model(self, model_id: str) -> ModelRecord:
        with self._lock:
            record = self._require_model(model_id)
            if record.active_reference_count:
                raise ValueError("cannot unregister a model with active references")
            return self._model_records.pop(model_id)

    def get_model(self, model_id: str) -> ModelRecord | None:
        with self._lock:
            return self._model_records.get(model_id)

    def list_models(self) -> list[ModelRecord]:
        with self._lock:
            return [self._model_records[key] for key in sorted(self._model_records)]

    def update_state(self, model_id: str, state: ModelState | str) -> ModelRecord:
        with self._lock:
            record = self._require_model(model_id)
            record.current_state = (
                state if isinstance(state, ModelState) else ModelState(str(state).upper())
            )
            return record

    def update_timestamps(
        self,
        model_id: str,
        *,
        last_loaded: datetime | str | None = None,
        last_used: datetime | str | None = None,
    ) -> ModelRecord:
        with self._lock:
            record = self._require_model(model_id)
            if last_loaded is not None:
                record.last_loaded = _timestamp(last_loaded)
            if last_used is not None:
                record.last_used = _timestamp(last_used)
            return record

    def increment_active_references(
        self, model_id: str, *, used_at: datetime | str | None = None
    ) -> int:
        with self._lock:
            record = self._require_model(model_id)
            record.active_reference_count += 1
            record.current_state = ModelState.ACTIVE
            record.last_used = _timestamp(used_at or datetime.now(timezone.utc))
            return record.active_reference_count

    increment_active_reference = increment_active_references

    def decrement_active_references(
        self, model_id: str, *, used_at: datetime | str | None = None
    ) -> int:
        with self._lock:
            record = self._require_model(model_id)
            if record.active_reference_count == 0:
                raise ValueError("active reference count cannot be negative")
            record.active_reference_count -= 1
            record.last_used = _timestamp(used_at or datetime.now(timezone.utc))
            if record.active_reference_count == 0:
                record.current_state = ModelState.IDLE
            return record.active_reference_count

    decrement_active_reference = decrement_active_references

    def export_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema_version": 1,
                "models": [
                    self._model_records[key].to_dict()
                    for key in sorted(self._model_records)
                ],
            }

    def _require_model(self, model_id: str) -> ModelRecord:
        try:
            return self._model_records[model_id]
        except KeyError as exc:
            raise KeyError(f"unknown model: {model_id}") from exc

    # Resource descriptor facade ------------------------------------------------
    def register(self, model: ModelResourceEnvelope) -> None:
        if not isinstance(model, ModelResourceEnvelope):
            raise TypeError("resource registration requires ModelResourceEnvelope")
        with self._lock:
            if model.model_id in self._resource_envelopes:
                raise ValueError(f"duplicate model registration: {model.model_id}")
            self._resource_envelopes[model.model_id] = model

    def register_adapter(self, registration: ModelAdapterRegistration) -> tuple[str, ...]:
        model_ids = tuple(item.model_id for item in registration.resource_envelopes)
        if len(model_ids) != len(set(model_ids)):
            raise ValueError("duplicate model configuration inside adapter registration")
        with self._lock:
            duplicates = tuple(
                model_id for model_id in model_ids if model_id in self._resource_envelopes
            )
            if duplicates:
                raise ValueError(f"duplicate model registration: {duplicates[0]}")
            for envelope in registration.resource_envelopes:
                self._resource_envelopes[envelope.model_id] = envelope
        return model_ids

    def get(self, model_id: str) -> ModelResourceEnvelope:
        with self._lock:
            return self._resource_envelopes[model_id]

    def models_for_role(self, role: ModelRole) -> tuple[ModelResourceEnvelope, ...]:
        with self._lock:
            return tuple(
                model for model in self._resource_envelopes.values() if model.role is role
            )

    def all_models(self) -> tuple[ModelResourceEnvelope, ...]:
        with self._lock:
            return tuple(self._resource_envelopes.values())

    def record_local_observation(
        self,
        *,
        model_id: str,
        machine_fingerprint: str,
        runtime_id: str,
        projection: ResourceProjection,
    ) -> dict[str, int | float | bool]:
        if not machine_fingerprint or not runtime_id:
            raise ValueError("exact machine and runtime identity are required")
        with self._lock:
            if model_id not in self._resource_envelopes:
                raise KeyError(model_id)
            key = (model_id, machine_fingerprint, runtime_id)
            observed = self._observations.setdefault(key, _ObservedLocalEnvelope())
            observed.add(projection)
            return {
                "observation_count": observed.count,
                "eligible_to_refine_typical": observed.count >= 5,
                "ram_peak_bytes": observed.ram_peak_bytes,
                "vram_peak_bytes": observed.vram_peak_bytes,
                "conservative_margin_preserved": True,
            }

    def conservative_local_projection(
        self,
        *,
        model_id: str,
        machine_fingerprint: str,
        runtime_id: str,
        generic: ResourceProjection,
    ) -> ResourceProjection:
        with self._lock:
            observed = self._observations.get(
                (model_id, machine_fingerprint, runtime_id)
            )
            if observed is None or observed.count < 5:
                return generic
            ram_floor = int(generic.ram_bytes * 0.90)
            vram_floor = int(generic.vram_bytes * 0.90)
            ram = max(
                ram_floor,
                int(observed.ram_peak_bytes * 1.15),
                int(observed.ram_typical_ema * 1.25),
            )
            vram = max(
                vram_floor,
                int(observed.vram_peak_bytes * 1.15),
                int(observed.vram_typical_ema * 1.25),
            )
            return replace(
                generic,
                ram_bytes=ram,
                vram_bytes=vram,
                cpu_percent=max(
                    generic.cpu_percent * 0.90,
                    min(100.0, observed.cpu_peak_percent * 1.10),
                ),
                gpu_percent=max(
                    generic.gpu_percent * 0.90,
                    min(100.0, observed.gpu_peak_percent * 1.10),
                ),
            )


def _timestamp(value: datetime | str) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat()


__all__ = ["ModelComponentRegistry"]
