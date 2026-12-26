# SPDX-License-Identifier: MPL-2.0
"""Historical schema and interaction functions extracted for the offline shell."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import math
from threading import RLock
from types import MappingProxyType
from typing import Any, Mapping

CAPABILITY_NAMES = (
    "voice",
    "vision",
    "browser",
    "computer_control",
    "memory",
    "automation",
)

class OperatingMode(str, Enum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    ASK_BEFORE_ACTION = "ASK_BEFORE_ACTION"
    SAFE_ACTIONS_ONLY = "SAFE_ACTIONS_ONLY"
    GUIDED = "GUIDED"
    AUTONOMOUS = "AUTONOMOUS"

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

class ProductExperienceValidationError(ValueError):
    pass

class CriticalActionPermission(str, Enum):
    BLOCKED_GUIDE_ONLY = "BLOCKED_GUIDE_ONLY"
    REQUIRE_CONFIRMATION_SECRET = "REQUIRE_CONFIRMATION_SECRET"
    ALLOWED_WITHIN_POLICY = "ALLOWED_WITHIN_POLICY"

class InteractionPhase(str, Enum):
    READY = "READY"
    PARTIAL_UNSTABLE = "PARTIAL_UNSTABLE"
    STABLE_INPUT = "STABLE_INPUT"
    PREPARING = "PREPARING"
    OUTPUT_IN_PROGRESS = "OUTPUT_IN_PROGRESS"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    CANCELLED_INTERRUPTED = "CANCELLED_INTERRUPTED"
    DEGRADED_UNAVAILABLE = "DEGRADED_UNAVAILABLE"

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

MAX_INTERACTION_TEXT = 4096


class OfflineSession:
    """Adapter replacing product startup, authority, persistence and receipts."""

    def __init__(self):
        self._lock = RLock()
        self._interaction = InteractionSnapshot(InteractionPhase.READY)
        self._policy = UserExperiencePolicy()
        self._runtime_safety = None

    def set_user_resource_ceiling(self, value):
        try:
            self._policy = self._policy.updated(user_resource_ceiling_percent=value)
            return LocalResult("Demo preference updated in memory only")
        except ProductExperienceValidationError as exc:
            return LocalResult(str(exc))

    def update_interaction_partial(self, value):
        return self.update_partial_text(value)

    def commit_interaction_text(self, value):
        return self.commit_text(value)

    @property
    def experience(self):
        with self._lock:
            resource = ResourceCeilingTruth(
                self._policy.user_resource_ceiling_percent,
                min(
                    self._policy.user_resource_ceiling_percent
                    or SYSTEM_PROTECTION_PERCENT,
                    SYSTEM_PROTECTION_PERCENT,
                ),
                enforcement_coverage=(
                    "CENTRAL_RUNTIME_WORKLOAD_ADMISSION_ENFORCED"
                    if self._runtime_safety is not None
                    else "RUNTIME_SAFETY_AUTHORITY_UNBOUND_FAIL_CLOSED"
                ),
            )
            return {"resource_ceiling": resource.to_dict(), "interaction": self._interaction.to_dict(),
                    "eye_state": "READY"}

    # Original ProductExperienceService methods
    def update_partial_text(self, text: str) -> str:
        with self._lock:
            if not isinstance(text, str) or len(text) > MAX_INTERACTION_TEXT:
                return "INTERACTION_TEXT_INVALID"
            self._interaction = InteractionSnapshot(
                InteractionPhase.PARTIAL_UNSTABLE if text else InteractionPhase.READY,
                unstable_text=text,
                semantic_commit=False,
                external_effect_committed=False,
            )
            return "PARTIAL_TEXT_UPDATED_NO_EFFECT"

    def commit_text(self, text: str) -> str:
        with self._lock:
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_INTERACTION_TEXT:
                return "INTERACTION_TEXT_INVALID"
            self._interaction = InteractionSnapshot(
                InteractionPhase.WAITING_FOR_USER,
                stable_text=text,
                output_text="Conversational model and streaming STT are not connected in this stage.",
                semantic_commit=True,
                external_effect_committed=False,
            )
            return "STABLE_TEXT_ACCEPTED_MODEL_NOT_CONNECTED_NO_EFFECT"

    def cancel_interaction(self) -> str:
        with self._lock:
            self._interaction = InteractionSnapshot(
                InteractionPhase.CANCELLED_INTERRUPTED,
                output_text="Interaction cancelled. No external effect was committed.",
                semantic_commit=False,
                external_effect_committed=False,
            )
            return "INTERACTION_CANCELLED_NO_EFFECT"


@dataclass(frozen=True)
class LocalResult:
    reason_code: str
