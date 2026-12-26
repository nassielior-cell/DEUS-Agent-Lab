# SPDX-License-Identifier: MPL-2.0
"""Typed, display-safe contracts for the Stage 09 product experience.

The contracts deliberately keep desired user configuration separate from
availability, effective state, and enforcement coverage.  They describe no
model, speech, vision, or external-effect capability that is not live.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Mapping

from schemas.product_authority_schema import CAPABILITY_NAMES, OperatingMode


EXPERIENCE_SCHEMA_VERSION = "1.0"
SYSTEM_PROTECTION_PERCENT = 65.0
SYSTEM_ABORT_PERCENT = 70.0
MINIMUM_USER_CEILING_PERCENT = 10.0

CRITICAL_ACTION_CLASSES = (
    "DELETE_OR_DESTRUCTIVE_FILE_ACTION",
    "INSTALL_OR_SYSTEM_CHANGE",
    "PUBLISH_OR_EXTERNAL_COMMIT",
    "SEND_EXTERNAL_MESSAGE",
    "FINANCIAL_OR_PAID_ACTION",
    "CREDENTIAL_OR_ACCOUNT_CHANGE",
    "PRIVACY_SENSITIVE_TRANSFER",
)

CAPABILITY_GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "ALL_OPTIONAL_CAPABILITIES": tuple(CAPABILITY_NAMES),
        "ONLINE_EXTERNAL_ACCESS_FAMILY": ("browser",),
        "COMPUTER_ACTION_FAMILY": ("computer_control", "automation"),
    }
)


class ProductExperienceValidationError(ValueError):
    pass


class CapabilityAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    DEGRADED = "DEGRADED"
    NOT_IMPLEMENTED_CURRENT_STAGE = "NOT_IMPLEMENTED_CURRENT_STAGE"


class CriticalActionPermission(str, Enum):
    BLOCKED_GUIDE_ONLY = "BLOCKED_GUIDE_ONLY"
    REQUIRE_CONFIRMATION_SECRET = "REQUIRE_CONFIRMATION_SECRET"
    ALLOWED_WITHIN_POLICY = "ALLOWED_WITHIN_POLICY"


class EyeState(str, Enum):
    OFF_OR_SLEEPING = "OFF_OR_SLEEPING"
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    PARTIAL_UNDERSTANDING = "PARTIAL_UNDERSTANDING"
    PREPARING = "PREPARING"
    ACTING = "ACTING"
    OBSERVING = "OBSERVING"
    VERIFYING = "VERIFYING"
    SPEAKING = "SPEAKING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    CORRECTING = "CORRECTING"
    ROLLING_BACK = "ROLLING_BACK"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    DEGRADED_RESOURCE_MODE = "DEGRADED_RESOURCE_MODE"
    ERROR_RECOVERABLE = "ERROR_RECOVERABLE"
    ERROR_BLOCKED = "ERROR_BLOCKED"


class InteractionPhase(str, Enum):
    READY = "READY"
    PARTIAL_UNSTABLE = "PARTIAL_UNSTABLE"
    STABLE_INPUT = "STABLE_INPUT"
    PREPARING = "PREPARING"
    OUTPUT_IN_PROGRESS = "OUTPUT_IN_PROGRESS"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    CANCELLED_INTERRUPTED = "CANCELLED_INTERRUPTED"
    DEGRADED_UNAVAILABLE = "DEGRADED_UNAVAILABLE"


class SafetyState(str, Enum):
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
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class UserExperiencePolicy:
    """Protected user preference document; it is never effective authority alone."""

    operating_mode: OperatingMode | str = OperatingMode.OBSERVE_ONLY
    desired_capabilities: Mapping[str, bool] = field(
        default_factory=lambda: {name: False for name in CAPABILITY_NAMES}
    )
    critical_action_permissions: Mapping[str, CriticalActionPermission | str] = field(
        default_factory=lambda: {
            name: CriticalActionPermission.BLOCKED_GUIDE_ONLY
            for name in CRITICAL_ACTION_CLASSES
        }
    )
    user_resource_ceiling_percent: float | None = None
    schema_version: str = EXPERIENCE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != EXPERIENCE_SCHEMA_VERSION:
            raise ProductExperienceValidationError("unsupported_experience_schema_version")
        try:
            mode = OperatingMode(self.operating_mode)
        except (TypeError, ValueError):
            raise ProductExperienceValidationError("unknown_operating_mode") from None
        if not isinstance(self.desired_capabilities, Mapping) or set(
            self.desired_capabilities
        ) != set(CAPABILITY_NAMES):
            raise ProductExperienceValidationError("capability_set_invalid")
        capabilities: dict[str, bool] = {}
        for name in CAPABILITY_NAMES:
            value = self.desired_capabilities[name]
            if not isinstance(value, bool):
                raise ProductExperienceValidationError("capability_value_invalid")
            capabilities[name] = value
        if mode is OperatingMode.AUTONOMOUS and not capabilities["automation"]:
            raise ProductExperienceValidationError("autonomous_requires_automation_enabled")
        if not isinstance(self.critical_action_permissions, Mapping) or set(
            self.critical_action_permissions
        ) != set(CRITICAL_ACTION_CLASSES):
            raise ProductExperienceValidationError("critical_action_class_set_invalid")
        permissions: dict[str, CriticalActionPermission] = {}
        for name in CRITICAL_ACTION_CLASSES:
            try:
                permissions[name] = CriticalActionPermission(
                    self.critical_action_permissions[name]
                )
            except (TypeError, ValueError):
                raise ProductExperienceValidationError(
                    "critical_action_permission_invalid"
                ) from None
        ceiling = self.user_resource_ceiling_percent
        if ceiling is not None:
            if isinstance(ceiling, bool) or not isinstance(ceiling, (int, float)):
                raise ProductExperienceValidationError("resource_ceiling_numeric_required")
            ceiling = float(ceiling)
            if not math.isfinite(ceiling):
                raise ProductExperienceValidationError("resource_ceiling_numeric_required")
            if not MINIMUM_USER_CEILING_PERCENT <= ceiling <= SYSTEM_PROTECTION_PERCENT:
                raise ProductExperienceValidationError("resource_ceiling_out_of_bounds")
        object.__setattr__(self, "operating_mode", mode)
        object.__setattr__(self, "desired_capabilities", MappingProxyType(capabilities))
        object.__setattr__(self, "critical_action_permissions", MappingProxyType(permissions))
        object.__setattr__(self, "user_resource_ceiling_percent", ceiling)

    def updated(self, **changes: Any) -> "UserExperiencePolicy":
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operating_mode": self.operating_mode.value,
            "desired_capabilities": dict(self.desired_capabilities),
            "critical_action_permissions": {
                name: value.value
                for name, value in self.critical_action_permissions.items()
            },
            "user_resource_ceiling_percent": self.user_resource_ceiling_percent,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "UserExperiencePolicy":
        expected = {
            "schema_version",
            "operating_mode",
            "desired_capabilities",
            "critical_action_permissions",
            "user_resource_ceiling_percent",
        }
        if not isinstance(value, Mapping) or set(value) != expected:
            raise ProductExperienceValidationError("experience_policy_fields_invalid")
        return cls(**dict(value))


@dataclass(frozen=True, slots=True)
class CapabilityTruth:
    name: str
    user_setting: bool
    availability: CapabilityAvailability
    configured_policy: str
    effective_state: str
    enforcement: str
    reason: str
    future_owner: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "user_setting": self.user_setting,
            "availability": self.availability.value,
            "configured_policy": self.configured_policy,
            "effective_state": self.effective_state,
            "enforcement": self.enforcement,
            "reason": self.reason,
            "future_owner": self.future_owner,
        }


@dataclass(frozen=True, slots=True)
class ResourceCeilingTruth:
    configured_limit_percent: float | None
    effective_limit_percent: float
    system_protection_percent: float = SYSTEM_PROTECTION_PERCENT
    system_abort_percent: float = SYSTEM_ABORT_PERCENT
    enforcement_coverage: str = "POLICY_FOUNDATION_TASK_225_RUNTIME_ENFORCEMENT_PENDING"

    def to_dict(self) -> dict[str, Any]:
        return {
            "configured_limit_percent": self.configured_limit_percent,
            "effective_limit_percent": self.effective_limit_percent,
            "system_protection_percent": self.system_protection_percent,
            "system_abort_percent": self.system_abort_percent,
            "enforcement_coverage": self.enforcement_coverage,
        }


@dataclass(frozen=True, slots=True)
class InteractionSnapshot:
    phase: InteractionPhase
    unstable_text: str = ""
    stable_text: str = ""
    output_text: str = ""
    input_source: str = "TEXT_SHELL_ONLY"
    connection_state: str = "NOT_CONNECTED_CURRENT_STAGE"
    semantic_commit: bool = False
    external_effect_committed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase.value,
            "unstable_text": self.unstable_text,
            "stable_text": self.stable_text,
            "output_text": self.output_text,
            "input_source": self.input_source,
            "connection_state": self.connection_state,
            "semantic_commit": self.semantic_commit,
            "external_effect_committed": self.external_effect_committed,
        }


@dataclass(frozen=True, slots=True)
class SafetySnapshot:
    state: SafetyState
    can_pause: bool
    can_resume: bool
    can_stop: bool
    can_emergency_stop: bool
    can_take_over: bool
    enforcement_coverage: str
    active_task_count: int | None = None
    queued_work_count: int | None = None
    checkpoint_available: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "can_pause": self.can_pause,
            "can_resume": self.can_resume,
            "can_stop": self.can_stop,
            "can_emergency_stop": self.can_emergency_stop,
            "can_take_over": self.can_take_over,
            "enforcement_coverage": self.enforcement_coverage,
            "active_task_count": self.active_task_count,
            "queued_work_count": self.queued_work_count,
            "checkpoint_available": self.checkpoint_available,
        }


@dataclass(frozen=True, slots=True)
class CriticalActionGateDecision:
    allowed: bool
    action_class: str
    action_reference: str
    permission: CriticalActionPermission
    reason_code: str
    confirmation_consumed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "action_class": self.action_class,
            "action_reference": self.action_reference,
            "permission": self.permission.value,
            "reason_code": self.reason_code,
            "confirmation_consumed": self.confirmation_consumed,
        }


@dataclass(frozen=True, slots=True)
class ProductExperienceSnapshot:
    policy_revision: int
    policy: UserExperiencePolicy
    capabilities: Mapping[str, CapabilityTruth]
    critical_permissions: Mapping[str, Mapping[str, Any]]
    resource_ceiling: ResourceCeilingTruth
    interaction: InteractionSnapshot
    safety: SafetySnapshot
    eye_state: EyeState
    degraded_reasons: tuple[str, ...]
    confirmation_secret_status: str
    model_portfolio_status: str = "NOT_SELECTED_STAGE_11"

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_revision": self.policy_revision,
            "policy": self.policy.to_dict(),
            "capabilities": {
                name: value.to_dict() for name, value in self.capabilities.items()
            },
            "critical_permissions": {
                name: dict(value) for name, value in self.critical_permissions.items()
            },
            "resource_ceiling": self.resource_ceiling.to_dict(),
            "interaction": self.interaction.to_dict(),
            "safety": self.safety.to_dict(),
            "eye_state": self.eye_state.value,
            "degraded_reasons": list(self.degraded_reasons),
            "confirmation_secret_status": self.confirmation_secret_status,
            "model_portfolio_status": self.model_portfolio_status,
        }


__all__ = [
    "CAPABILITY_GROUPS",
    "CRITICAL_ACTION_CLASSES",
    "CapabilityAvailability",
    "CapabilityTruth",
    "CriticalActionGateDecision",
    "CriticalActionPermission",
    "EXPERIENCE_SCHEMA_VERSION",
    "EyeState",
    "InteractionPhase",
    "InteractionSnapshot",
    "MINIMUM_USER_CEILING_PERCENT",
    "ProductExperienceSnapshot",
    "ProductExperienceValidationError",
    "ResourceCeilingTruth",
    "SYSTEM_ABORT_PERCENT",
    "SYSTEM_PROTECTION_PERCENT",
    "SafetySnapshot",
    "SafetyState",
    "UserExperiencePolicy",
]
