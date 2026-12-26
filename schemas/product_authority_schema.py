# SPDX-License-Identifier: MPL-2.0
"""Strict Stage 09 product authority and operating-policy contracts."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


SCHEMA_VERSION = "1.0"
CAPABILITY_NAMES = (
    "voice",
    "vision",
    "browser",
    "computer_control",
    "memory",
    "automation",
)


class ProductAuthorityValidationError(ValueError):
    pass


class ProductMode(str, Enum):
    PERSONAL_ADMIN_MODE = "PERSONAL_ADMIN_MODE"
    COMMERCIAL_USER_MODE = "COMMERCIAL_USER_MODE"


class AuthenticatedRole(str, Enum):
    LOCAL_DEVELOPER = "LOCAL_DEVELOPER"
    COMMERCIAL_USER = "COMMERCIAL_USER"


class Entitlement(str, Enum):
    PERSONAL_DEVELOPER = "PERSONAL_DEVELOPER"
    COMMERCIAL = "COMMERCIAL"


class PolicyVerdict(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    UNKNOWN = "UNKNOWN"


class OperatingMode(str, Enum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    ASK_BEFORE_ACTION = "ASK_BEFORE_ACTION"
    SAFE_ACTIONS_ONLY = "SAFE_ACTIONS_ONLY"
    GUIDED = "GUIDED"
    AUTONOMOUS = "AUTONOMOUS"


class ProductAction(str, Enum):
    ASSISTANT_ACTIVATION = "ASSISTANT_ACTIVATION"
    VIEW_PUBLIC_STATUS = "VIEW_PUBLIC_STATUS"
    VIEW_ADMIN_DIAGNOSTICS = "VIEW_ADMIN_DIAGNOSTICS"
    CHANGE_OPERATING_POLICY = "CHANGE_OPERATING_POLICY"
    CHANGE_USER_SETTINGS = "CHANGE_USER_SETTINGS"
    UPDATE_INTERACTION_SHELL = "UPDATE_INTERACTION_SHELL"
    MANAGE_CRITICAL_CONFIRMATION = "MANAGE_CRITICAL_CONFIRMATION"
    USE_TRUSTED_CONFIRMATION = "USE_TRUSTED_CONFIRMATION"
    CHANGE_PRODUCT_MODE = "CHANGE_PRODUCT_MODE"
    REVOKE_DEVELOPER_AUTHORIZATION = "REVOKE_DEVELOPER_AUTHORIZATION"
    EMERGENCY_STOP = "EMERGENCY_STOP"


@dataclass(frozen=True, slots=True)
class OperatingPolicy:
    operating_mode: OperatingMode | str = OperatingMode.OBSERVE_ONLY
    capabilities: Mapping[str, bool] = field(
        default_factory=lambda: {name: False for name in CAPABILITY_NAMES}
    )
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ProductAuthorityValidationError("unsupported_policy_schema_version")
        try:
            mode = OperatingMode(self.operating_mode)
        except (TypeError, ValueError):
            raise ProductAuthorityValidationError("unknown_operating_mode") from None
        if not isinstance(self.capabilities, Mapping):
            raise ProductAuthorityValidationError("capabilities_mapping_required")
        if set(self.capabilities) != set(CAPABILITY_NAMES):
            raise ProductAuthorityValidationError("capability_set_invalid")
        normalized: dict[str, bool] = {}
        for name in CAPABILITY_NAMES:
            value = self.capabilities[name]
            if not isinstance(value, bool):
                raise ProductAuthorityValidationError("capability_value_invalid")
            normalized[name] = value
        if mode is OperatingMode.OBSERVE_ONLY and any(normalized.values()):
            raise ProductAuthorityValidationError("observe_only_requires_capabilities_disabled")
        if mode is OperatingMode.AUTONOMOUS and not normalized["automation"]:
            raise ProductAuthorityValidationError("autonomous_requires_automation_enabled")
        object.__setattr__(self, "operating_mode", mode)
        object.__setattr__(self, "capabilities", MappingProxyType(normalized))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operating_mode": self.operating_mode.value,
            "capabilities": dict(self.capabilities),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperatingPolicy":
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "operating_mode",
            "capabilities",
        }:
            raise ProductAuthorityValidationError("policy_fields_invalid")
        return cls(
            schema_version=value["schema_version"],
            operating_mode=value["operating_mode"],
            capabilities=value["capabilities"],
        )

    def updated(
        self,
        *,
        operating_mode: OperatingMode | str | None = None,
        capabilities: Mapping[str, bool] | None = None,
    ) -> "OperatingPolicy":
        return replace(
            self,
            operating_mode=self.operating_mode if operating_mode is None else operating_mode,
            capabilities=self.capabilities if capabilities is None else capabilities,
        )


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    allowed: bool
    action: ProductAction
    reason_code: str
    receipt_id: str
    mode: ProductMode
    session_reference: str


@dataclass(frozen=True, slots=True)
class ProductSession:
    """Observable session handle; backend object identity remains authoritative."""

    session_reference: str
    generation: int
    mode: ProductMode


@dataclass(frozen=True, slots=True)
class ProductShellSnapshot:
    mode: ProductMode
    operating_policy: OperatingPolicy
    runtime_started: bool
    authorization_locked: bool
    public_status: str
    admin_diagnostics: Mapping[str, Any] | None = None


__all__ = [
    "AuthenticatedRole",
    "AuthorizationDecision",
    "CAPABILITY_NAMES",
    "Entitlement",
    "OperatingMode",
    "OperatingPolicy",
    "PolicyVerdict",
    "ProductAction",
    "ProductAuthorityValidationError",
    "ProductMode",
    "ProductSession",
    "ProductShellSnapshot",
    "SCHEMA_VERSION",
]
