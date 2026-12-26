# SPDX-License-Identifier: MPL-2.0
"""Stage 09 runtime-wide safety and final-admission contracts.

The schema deliberately represents authority, rather than presentation state.
Every controlled publication is tied to one runtime session and one monotonically
advancing safety generation.  A successful preflight is never an effect permit;
only a single-use :class:`RuntimeEffectLease` may cross the final boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from schemas.product_authority_schema import CAPABILITY_NAMES
from schemas.product_experience_schema import CRITICAL_ACTION_CLASSES


RUNTIME_SAFETY_SCHEMA_VERSION = "1.0"

# Capability remains in scope; no current backend proves Windows containment.
CODE_CONTAINMENT_UNAVAILABLE = "CODE_CONTAINMENT_UNAVAILABLE"
CODE_CONTAINMENT_MESSAGE = (
    "Code execution is unavailable because verified Windows containment is not connected. "
    "Approval cannot enable this capability."
)


class CodeContainmentUnavailable(RuntimeError):
    def __init__(self):
        super().__init__(CODE_CONTAINMENT_UNAVAILABLE)



class RuntimeSafetyValidationError(ValueError):
    """Raised when a caller supplies an ambiguous or incomplete admission."""


class RuntimeSafetyState(str, Enum):
    IDLE = "IDLE"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSING = "PAUSING"
    PAUSED = "PAUSED"
    RESUMING = "RESUMING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    USER_TAKEOVER = "USER_TAKEOVER"
    EMERGENCY_STOPPING = "EMERGENCY_STOPPING"
    EMERGENCY_STOPPED = "EMERGENCY_STOPPED"
    SHUTTING_DOWN = "SHUTTING_DOWN"
    TERMINATED = "TERMINATED"


class GovernedActionKind(str, Enum):
    OBSERVATION = "OBSERVATION"
    GUIDE = "GUIDE"
    SAFE_ACTION = "SAFE_ACTION"
    CRITICAL_ACTION = "CRITICAL_ACTION"
    UNTRUSTED_CODE = "UNTRUSTED_CODE"


class AdmissionBoundary(str, Enum):
    DISPATCH = "DISPATCH"
    QUEUE_PUBLICATION = "QUEUE_PUBLICATION"
    EXECUTION_START = "EXECUTION_START"
    FINAL_EFFECT = "FINAL_EFFECT"


@dataclass(frozen=True, slots=True)
class RuntimeAdmissionRequest:
    runtime_session_identifier: str
    action_reference: str
    action_kind: GovernedActionKind | str
    boundary: AdmissionBoundary | str = AdmissionBoundary.FINAL_EFFECT
    required_capability: str | None = None
    critical_action_class: str | None = None
    confirmation_token: str | None = None
    explicit_user_approval: bool = False
    resource_usage_percent: float = 0.0
    work_owner: str = "LOCALAGENT"
    effect_owner: str = "LOCALAGENT"
    task_id: str | None = None
    workflow_id: str | None = None
    queue_item_id: str | None = None
    all_other_policy_allows: bool = False
    expected_safety_generation: int | None = None
    validation_only: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.runtime_session_identifier, str) or not self.runtime_session_identifier:
            raise RuntimeSafetyValidationError("runtime_session_identifier_required")
        if not isinstance(self.action_reference, str) or not self.action_reference.strip():
            raise RuntimeSafetyValidationError("action_reference_required")
        if len(self.action_reference) > 1024:
            raise RuntimeSafetyValidationError("action_reference_too_long")
        try:
            kind = GovernedActionKind(self.action_kind)
            boundary = AdmissionBoundary(self.boundary)
        except (TypeError, ValueError):
            raise RuntimeSafetyValidationError("unknown_action_kind_or_boundary") from None
        if self.required_capability is not None and self.required_capability not in CAPABILITY_NAMES:
            raise RuntimeSafetyValidationError("unknown_required_capability")
        if self.critical_action_class is not None and self.critical_action_class not in CRITICAL_ACTION_CLASSES:
            raise RuntimeSafetyValidationError("unknown_critical_action_class")
        if kind is GovernedActionKind.CRITICAL_ACTION and self.critical_action_class is None:
            raise RuntimeSafetyValidationError("critical_action_class_required")
        if kind is not GovernedActionKind.CRITICAL_ACTION and self.critical_action_class is not None:
            raise RuntimeSafetyValidationError("critical_action_class_forbidden")
        for name in ("explicit_user_approval", "all_other_policy_allows", "validation_only"):
            if not isinstance(getattr(self, name), bool):
                raise RuntimeSafetyValidationError(name + "_boolean_required")
        usage = self.resource_usage_percent
        if isinstance(usage, bool) or not isinstance(usage, (int, float)):
            raise RuntimeSafetyValidationError("resource_usage_numeric_required")
        usage = float(usage)
        if usage != usage or usage in {float("inf"), float("-inf")} or not 0.0 <= usage <= 100.0:
            raise RuntimeSafetyValidationError("resource_usage_out_of_bounds")
        for name in ("work_owner", "effect_owner"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise RuntimeSafetyValidationError(name + "_required")
        if self.expected_safety_generation is not None and (
            isinstance(self.expected_safety_generation, bool)
            or not isinstance(self.expected_safety_generation, int)
            or self.expected_safety_generation < 0
        ):
            raise RuntimeSafetyValidationError("expected_safety_generation_invalid")
        object.__setattr__(self, "action_kind", kind)
        object.__setattr__(self, "boundary", boundary)
        object.__setattr__(self, "resource_usage_percent", usage)


@dataclass(frozen=True, slots=True)
class RuntimeAdmissionDecision:
    allowed: bool
    reason_code: str
    runtime_session_identifier: str
    safety_generation: int
    state: RuntimeSafetyState
    action_reference: str
    boundary: AdmissionBoundary
    lease_id: str | None = None
    confirmation_consumed: bool = False
    effective_resource_ceiling_percent: float = 65.0
    policy_revision: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason_code": self.reason_code,
            "runtime_session_identifier": self.runtime_session_identifier,
            "safety_generation": self.safety_generation,
            "state": self.state.value,
            "action_reference": self.action_reference,
            "boundary": self.boundary.value,
            "lease_id": self.lease_id,
            "confirmation_consumed": self.confirmation_consumed,
            "effective_resource_ceiling_percent": self.effective_resource_ceiling_percent,
            "policy_revision": self.policy_revision,
        }


@dataclass(frozen=True, slots=True)
class RuntimeEffectLease:
    lease_id: str
    runtime_session_identifier: str
    safety_generation: int
    action_reference: str
    boundary: AdmissionBoundary
    task_id: str | None
    workflow_id: str | None
    queue_item_id: str | None
    issued_monotonic: float
    expires_monotonic: float
    # Exact admitted request retained by the existing Safety owner. A lease
    # for an observation or another boundary is not source-code permission.
    admitted_request: RuntimeAdmissionRequest | None = None


@dataclass(frozen=True, slots=True)
class RuntimePausedCheckpoint:
    checkpoint_id: str
    runtime_session_identifier: str
    paused_generation: int
    resumable_generation: int
    task_ids: tuple[str, ...]
    created_monotonic: float


@dataclass(frozen=True, slots=True)
class RuntimeSafetySnapshot:
    runtime_session_identifier: str
    state: RuntimeSafetyState
    safety_generation: int
    admission_open: bool
    active_task_ids: tuple[str, ...]
    queued_work_ids: tuple[str, ...]
    checkpoint_id: str | None
    outstanding_lease_count: int
    post_stop_new_effect_count: int
    post_emergency_new_effect_count: int
    effect_admission_count: int
    latest_reason_code: str
    can_pause: bool
    can_resume: bool
    can_stop: bool
    can_take_over: bool
    can_emergency_stop: bool
    enforcement_coverage: str
    ownership: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "ownership", MappingProxyType(dict(self.ownership)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "runtime_session_identifier": self.runtime_session_identifier,
            "state": self.state.value,
            "safety_generation": self.safety_generation,
            "admission_open": self.admission_open,
            "active_task_ids": list(self.active_task_ids),
            "queued_work_ids": list(self.queued_work_ids),
            "checkpoint_id": self.checkpoint_id,
            "outstanding_lease_count": self.outstanding_lease_count,
            "post_stop_new_effect_count": self.post_stop_new_effect_count,
            "post_emergency_new_effect_count": self.post_emergency_new_effect_count,
            "effect_admission_count": self.effect_admission_count,
            "latest_reason_code": self.latest_reason_code,
            "can_pause": self.can_pause,
            "can_resume": self.can_resume,
            "can_stop": self.can_stop,
            "can_take_over": self.can_take_over,
            "can_emergency_stop": self.can_emergency_stop,
            "enforcement_coverage": self.enforcement_coverage,
            "ownership": dict(self.ownership),
        }


__all__ = [
    "AdmissionBoundary",
    "GovernedActionKind",
    "RUNTIME_SAFETY_SCHEMA_VERSION",
    "RuntimeAdmissionDecision",
    "RuntimeAdmissionRequest",
    "RuntimeEffectLease",
    "RuntimePausedCheckpoint",
    "RuntimeSafetySnapshot",
    "RuntimeSafetyState",
    "RuntimeSafetyValidationError",
]
