# SPDX-License-Identifier: MPL-2.0
"""Immutable contracts for the future trusted agent registry.

This module defines metadata and diagnostic values only.  It is not an agent
registry and has no authority to register, construct, resolve, invoke, or clean
up an agent.  Importing it performs no I/O and starts no runtime services.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import math
import re
from types import MappingProxyType
from typing import Callable, Mapping, Protocol, TypeAlias, runtime_checkable


_IDENTIFIER_LIMIT = 128
_DISPLAY_NAME_LIMIT = 160
_DIAGNOSTIC_LIMIT = 512
_ROUTE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_NAMESPACED_RE = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)
_MODULE_RE = re.compile(
    r"^[a-z][a-z0-9_]*(?:[.-][a-z0-9][a-z0-9_-]*)*$"
)
_ALIAS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_WINDOWS_ABSOLUTE_PATH_RE = re.compile(r"(?:^|\s)[A-Za-z]:[\\/]")
_POSIX_ABSOLUTE_PATH_RE = re.compile(r"(?:^|\s)/(?!\s)")
_SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"\b(?:api[_-]?key|authorization|password|secret|token)\s*[:=]",
    re.IGNORECASE,
)


class AgentLifetime(str, Enum):
    """Registry-owned construction and cleanup scope metadata."""

    SINGLETON = "singleton"
    PER_REQUEST = "per_request"
    PER_WORKFLOW = "per_workflow"
    MANUAL_MODE_ONLY = "manual_mode_only"


class AgentAvailability(str, Enum):
    """Safe, externally reportable availability state for a route."""

    AVAILABLE = "available"
    DISABLED_BY_MODULE = "disabled_by_module"
    DISABLED_BY_EDITION = "disabled_by_edition"
    UNSUPPORTED_HARDWARE = "unsupported_hardware"
    MISSING_DEPENDENCY = "missing_dependency"
    CONSTRUCTION_FAILED = "construction_failed"
    INITIALIZATION_TIMEOUT = "initialization_timeout"
    SHUT_DOWN = "shut_down"


class ValidationSeverity(str, Enum):
    """Severity of a JSON-safe registry validation issue."""

    FATAL = "fatal"
    WARNING = "warning"
    INFORMATION = "information"


class AgentRegistryError(Exception):
    """Base failure carrying only bounded registry-owned diagnostic fields."""

    error_code = "agent_registry_error"
    default_message = "Agent registry operation failed."

    def __init__(
        self,
        *,
        route_key: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        self.route_key = _optional_route_key("route_key", route_key)
        self.reason_code = _optional_code("reason_code", reason_code)
        parts = [self.default_message, f"code={self.error_code}"]
        if self.route_key is not None:
            parts.append(f"route_key={self.route_key}")
        if self.reason_code is not None:
            parts.append(f"reason_code={self.reason_code}")
        super().__init__("; ".join(parts))


class InvalidAgentDescriptorError(AgentRegistryError):
    """A descriptor violates its local immutable contract."""

    error_code = "invalid_agent_descriptor"
    default_message = "Agent descriptor is invalid."


class DuplicateAgentRegistrationError(AgentRegistryError):
    """A registration conflicts with a registry-owned identity."""

    error_code = "duplicate_agent_registration"
    default_message = "Agent registration duplicates an existing identity."


class RegistryFrozenError(AgentRegistryError):
    """Mutation was attempted after registry freeze."""

    error_code = "registry_frozen"
    default_message = "Agent registry is frozen."


class RegistryNotFrozenError(AgentRegistryError):
    """Resolution was attempted before registration was frozen and validated."""

    error_code = "registry_not_frozen"
    default_message = "Agent registry is not frozen."


class UnknownAgentRouteError(AgentRegistryError):
    """No trusted descriptor owns the requested route."""

    error_code = "unknown_agent_route"
    default_message = "Agent route is unknown."


class AgentUnavailableError(AgentRegistryError):
    """A known route cannot safely provide a live handler."""

    error_code = "agent_unavailable"
    default_message = "Agent handler is unavailable."

    def __init__(
        self,
        *,
        route_key: str | None = None,
        availability: AgentAvailability | str | None = None,
        reason_code: str | None = None,
    ) -> None:
        self.availability = (
            None if availability is None else AgentAvailability(availability)
        )
        super().__init__(route_key=route_key, reason_code=reason_code)
        if self.availability is not None:
            Exception.__init__(
                self,
                f"{self.args[0]}; availability={self.availability.value}",
            )


class AgentConstructionError(AgentUnavailableError):
    """A trusted factory failed without exposing its exception contents."""

    error_code = "agent_construction_failed"
    default_message = "Agent construction failed."


class AgentInitializationTimeoutError(AgentConstructionError):
    """Agent initialization exceeded its trusted bounded timeout."""

    error_code = "agent_initialization_timeout"
    default_message = "Agent initialization timed out."


class AgentConstructionCycleError(AgentConstructionError):
    """Factory resolution encountered a dependency construction cycle."""

    error_code = "agent_construction_cycle"
    default_message = "Agent construction cycle detected."


class InvalidAgentScopeError(AgentRegistryError):
    """A scoped lifetime lacks a valid request, workflow, or manual scope."""

    error_code = "invalid_agent_scope"
    default_message = "Agent scope is invalid."


class RegistryShutdownError(AgentRegistryError):
    """A live registry operation was attempted after shutdown."""

    error_code = "registry_shutdown"
    default_message = "Agent registry has shut down."


class RegistryValidationError(AgentRegistryError):
    """Startup validation contains fatal issues, summarized without messages."""

    error_code = "registry_validation_failed"
    default_message = "Agent registry validation failed."

    def __init__(self, *, fatal_count: int, codes: tuple[str, ...]) -> None:
        if isinstance(fatal_count, bool) or not isinstance(fatal_count, int):
            raise TypeError("fatal_count must be an integer")
        if fatal_count <= 0:
            raise ValueError("fatal_count must be positive")
        normalized_codes = _normalized_collection(
            "codes", codes, validator=_code, allow_empty=False
        )
        self.fatal_count = fatal_count
        self.codes = normalized_codes
        super().__init__(reason_code="fatal_validation_issues")
        Exception.__init__(
            self,
            f"{self.args[0]}; fatal_count={fatal_count}; "
            f"issue_codes={','.join(normalized_codes)}",
        )


class AgentCleanupError(AgentRegistryError):
    """A cleanup hook failed; raw hook exceptions are deliberately excluded."""

    error_code = "agent_cleanup_failed"
    default_message = "Agent cleanup failed."


_HardwareEligibilityHook: TypeAlias = Callable[[object | None], tuple[bool, str]]
_CleanupHook: TypeAlias = Callable[[object], None]


@runtime_checkable
class AgentFactory(Protocol):
    """Typing-only contract for a trusted lazy agent factory."""

    def __call__(self, context: AgentFactoryContext, /) -> object:
        """Construct one handler; execution policy belongs to the registry."""


@dataclass(frozen=True)
class AgentFactoryContext:
    """Runtime-only inputs supplied to a trusted factory.

    The value is never automatically serialized.  The services mapping is a
    shallow snapshot: keys cannot be changed and service object identity is
    intentionally retained.
    """

    settings: object | None = None
    shared_services: Mapping[str, object] = field(default_factory=dict)
    request_id: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    correlation_id: str | None = None
    manual_mode: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.shared_services, Mapping):
            raise TypeError("shared_services must be a mapping")
        services: dict[str, object] = {}
        for key, value in self.shared_services.items():
            normalized_key = _identifier_token(
                "shared_services key", key, allow_dots=True
            )
            if normalized_key in services:
                raise ValueError("shared_services contains duplicate keys")
            services[normalized_key] = value
        object.__setattr__(
            self, "shared_services", MappingProxyType(services)
        )
        for name in (
            "request_id",
            "task_id",
            "workflow_id",
            "correlation_id",
        ):
            object.__setattr__(
                self,
                name,
                _optional_identifier(name, getattr(self, name)),
            )
        if not isinstance(self.manual_mode, bool):
            raise TypeError("manual_mode must be a bool")


@dataclass(frozen=True)
class AgentDescriptor:
    """Trusted immutable route metadata; it grants no execution authority."""

    route_key: str
    display_name: str
    supported_intents: tuple[str, ...]
    supported_capabilities: tuple[str, ...]
    factory: AgentFactory
    lifetime: AgentLifetime
    optional_dependencies: tuple[str, ...] = ()
    module_id: str = "builtin"
    eligible_editions: frozenset[str] | None = None
    hardware_eligibility: _HardwareEligibilityHook | None = None
    required: bool = False
    stateful: bool = False
    cleanup_hook: _CleanupHook | None = None
    diagnostic_modes: tuple[str, ...] = ()
    legacy_aliases: tuple[str, ...] = ()
    registration_order: int = 0
    initialization_timeout_seconds: float | None = None
    runtime_key: str | None = None
    manual_only: bool = False

    def __post_init__(self) -> None:
        try:
            route_key = _route_key("route_key", self.route_key)
            display_name = _display_name("display_name", self.display_name)
            module_id = _module_identifier("module_id", self.module_id)
            lifetime = AgentLifetime(self.lifetime)
            supported_intents = _normalized_collection(
                "supported_intents",
                self.supported_intents,
                validator=lambda name, value: _route_key(name, value),
            )
            supported_capabilities = _normalized_collection(
                "supported_capabilities",
                self.supported_capabilities,
                validator=_namespaced_identifier,
            )
            optional_dependencies = _normalized_collection(
                "optional_dependencies",
                self.optional_dependencies,
                validator=_module_identifier,
            )
            diagnostic_modes = _normalized_collection(
                "diagnostic_modes",
                self.diagnostic_modes,
                validator=lambda name, value: _route_key(name, value),
            )
            legacy_aliases = _normalized_collection(
                "legacy_aliases",
                self.legacy_aliases,
                validator=_alias,
            )
            runtime_key = (
                None
                if self.runtime_key is None
                else _route_key("runtime_key", self.runtime_key)
            )
            eligible_editions = (
                None
                if self.eligible_editions is None
                else frozenset(
                    _normalized_collection(
                        "eligible_editions",
                        self.eligible_editions,
                        validator=_module_identifier,
                        allow_empty=False,
                    )
                )
            )
        except (TypeError, ValueError) as exc:
            raise InvalidAgentDescriptorError(
                reason_code="invalid_descriptor_metadata"
            ) from exc

        if not callable(self.factory):
            raise InvalidAgentDescriptorError(
                route_key=route_key, reason_code="factory_not_callable"
            )
        if self.hardware_eligibility is not None and not callable(
            self.hardware_eligibility
        ):
            raise InvalidAgentDescriptorError(
                route_key=route_key,
                reason_code="hardware_eligibility_not_callable",
            )
        if self.cleanup_hook is not None and not callable(self.cleanup_hook):
            raise InvalidAgentDescriptorError(
                route_key=route_key, reason_code="cleanup_hook_not_callable"
            )
        if (
            not isinstance(self.required, bool)
            or not isinstance(self.stateful, bool)
            or not isinstance(self.manual_only, bool)
        ):
            raise InvalidAgentDescriptorError(
                route_key=route_key, reason_code="invalid_boolean_metadata"
            )
        if (
            isinstance(self.registration_order, bool)
            or not isinstance(self.registration_order, int)
            or self.registration_order < 0
        ):
            raise InvalidAgentDescriptorError(
                route_key=route_key, reason_code="invalid_registration_order"
            )
        timeout = self.initialization_timeout_seconds
        if timeout is not None:
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout)
                or timeout <= 0
            ):
                raise InvalidAgentDescriptorError(
                    route_key=route_key,
                    reason_code="invalid_initialization_timeout",
                )
            timeout = float(timeout)
        if route_key in legacy_aliases:
            raise InvalidAgentDescriptorError(
                route_key=route_key, reason_code="alias_matches_route_key"
            )
        if lifetime is AgentLifetime.MANUAL_MODE_ONLY and supported_intents:
            raise InvalidAgentDescriptorError(
                route_key=route_key,
                reason_code="manual_descriptor_has_routed_intents",
            )
        if self.manual_only and supported_intents:
            raise InvalidAgentDescriptorError(
                route_key=route_key,
                reason_code="manual_descriptor_has_routed_intents",
            )
        if self.stateful and self.cleanup_hook is None:
            raise InvalidAgentDescriptorError(
                route_key=route_key,
                reason_code="stateful_descriptor_missing_cleanup",
            )

        object.__setattr__(self, "route_key", route_key)
        object.__setattr__(self, "display_name", display_name)
        object.__setattr__(self, "module_id", module_id)
        object.__setattr__(self, "lifetime", lifetime)
        object.__setattr__(self, "supported_intents", supported_intents)
        object.__setattr__(
            self, "supported_capabilities", supported_capabilities
        )
        object.__setattr__(self, "optional_dependencies", optional_dependencies)
        object.__setattr__(self, "eligible_editions", eligible_editions)
        object.__setattr__(self, "diagnostic_modes", diagnostic_modes)
        object.__setattr__(self, "legacy_aliases", legacy_aliases)
        object.__setattr__(self, "initialization_timeout_seconds", timeout)
        object.__setattr__(self, "runtime_key", runtime_key)

    def supports_intent(self, intent: str) -> bool:
        """Return whether an already-normalized intent is advertised."""

        try:
            normalized = _route_key("intent", intent)
        except (TypeError, ValueError):
            return False
        return normalized in self.supported_intents

    def supports_capability(self, capability: str) -> bool:
        """Return whether an already-normalized capability is advertised."""

        try:
            normalized = _namespaced_identifier("capability", capability)
        except (TypeError, ValueError):
            return False
        return normalized in self.supported_capabilities

    def metadata_dict(self) -> dict[str, object]:
        """Return deterministic JSON-safe metadata without executable values."""

        return {
            "route_key": self.route_key,
            "display_name": self.display_name,
            "supported_intents": list(self.supported_intents),
            "supported_capabilities": list(self.supported_capabilities),
            "lifetime": self.lifetime.value,
            "optional_dependencies": list(self.optional_dependencies),
            "module_id": self.module_id,
            "eligible_editions": (
                None
                if self.eligible_editions is None
                else sorted(self.eligible_editions)
            ),
            "has_hardware_eligibility": self.hardware_eligibility is not None,
            "required": self.required,
            "stateful": self.stateful,
            "has_cleanup_hook": self.cleanup_hook is not None,
            "diagnostic_modes": list(self.diagnostic_modes),
            "legacy_aliases": list(self.legacy_aliases),
            "registration_order": self.registration_order,
            "initialization_timeout_seconds": (
                self.initialization_timeout_seconds
            ),
            "runtime_key": self.runtime_key,
            "manual_only": self.manual_only,
        }


@dataclass(frozen=True)
class AgentResolution:
    """Runtime resolution wrapper that does not itself invoke a handler."""

    route_key: str
    display_name: str
    intent: str | None
    capability: str | None
    availability: AgentAvailability
    reason_code: str
    reason: str
    descriptor: AgentDescriptor
    handler: object | None
    created: bool
    lifetime: AgentLifetime
    scope_id: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.descriptor, AgentDescriptor):
            raise TypeError("descriptor must be an AgentDescriptor")
        route_key = _route_key("route_key", self.route_key)
        display_name = _display_name("display_name", self.display_name)
        intent = (
            None
            if self.intent is None
            else _route_key("intent", self.intent)
        )
        capability = (
            None
            if self.capability is None
            else _namespaced_identifier("capability", self.capability)
        )
        availability = AgentAvailability(self.availability)
        lifetime = AgentLifetime(self.lifetime)
        reason_code = _code("reason_code", self.reason_code)
        reason = _safe_diagnostic("reason", self.reason, allow_empty=True)
        scope_id = _optional_identifier("scope_id", self.scope_id)
        if route_key != self.descriptor.route_key:
            raise ValueError("route_key must match descriptor")
        if display_name != self.descriptor.display_name:
            raise ValueError("display_name must match descriptor")
        if lifetime is not self.descriptor.lifetime:
            raise ValueError("lifetime must match descriptor")
        if self.handler is not None and availability is not AgentAvailability.AVAILABLE:
            raise ValueError("unavailable resolution cannot contain a handler")
        if not isinstance(self.created, bool):
            raise TypeError("created must be a bool")
        if self.created and (
            self.handler is None or availability is not AgentAvailability.AVAILABLE
        ):
            raise ValueError("created requires an available live handler")
        scoped_lifetimes = {
            AgentLifetime.PER_REQUEST,
            AgentLifetime.PER_WORKFLOW,
            AgentLifetime.MANUAL_MODE_ONLY,
        }
        if self.handler is not None and lifetime in scoped_lifetimes and scope_id is None:
            raise ValueError("scoped live handler requires scope_id")
        object.__setattr__(self, "route_key", route_key)
        object.__setattr__(self, "display_name", display_name)
        object.__setattr__(self, "intent", intent)
        object.__setattr__(self, "capability", capability)
        object.__setattr__(self, "availability", availability)
        object.__setattr__(self, "reason_code", reason_code)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "lifetime", lifetime)
        object.__setattr__(self, "scope_id", scope_id)

    def metadata_dict(self) -> dict[str, object]:
        """Return bounded resolution metadata without handler or descriptor code."""

        return {
            "route_key": self.route_key,
            "display_name": self.display_name,
            "intent": self.intent,
            "capability": self.capability,
            "availability": self.availability.value,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "created": self.created,
            "lifetime": self.lifetime.value,
            "scope_id": self.scope_id,
        }

    def require_handler(self) -> object:
        """Return a valid live handler or raise a safely summarized failure."""

        if (
            self.availability is not AgentAvailability.AVAILABLE
            or self.handler is None
        ):
            raise AgentUnavailableError(
                route_key=self.route_key,
                availability=self.availability,
                reason_code=self.reason_code,
            )
        return self.handler


@dataclass(frozen=True)
class ValidationIssue:
    """One redacted, immutable startup validation diagnostic."""

    code: str
    severity: ValidationSeverity
    route_key: str | None
    symbol: str | None
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _code("code", self.code))
        object.__setattr__(
            self, "severity", ValidationSeverity(self.severity)
        )
        object.__setattr__(
            self, "route_key", _optional_route_key("route_key", self.route_key)
        )
        object.__setattr__(
            self,
            "symbol",
            (
                None
                if self.symbol is None
                else _safe_diagnostic("symbol", self.symbol)
            ),
        )
        object.__setattr__(
            self, "message", _safe_diagnostic("message", self.message)
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-safe issue value in stable field order."""

        return {
            "code": self.code,
            "severity": self.severity.value,
            "route_key": self.route_key,
            "symbol": self.symbol,
            "message": self.message,
        }


@dataclass(frozen=True)
class AgentRegistryValidationReport:
    """Immutable validation snapshot; it does not perform validation itself."""

    valid: bool
    fatal_errors: tuple[ValidationIssue, ...]
    warnings: tuple[ValidationIssue, ...]
    information: tuple[ValidationIssue, ...]
    descriptor_count: int
    route_keys: tuple[str, ...]
    checked_at: str
    edition_id: str
    enabled_modules: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.valid, bool):
            raise TypeError("valid must be a bool")
        fatal_errors = _issue_collection(
            "fatal_errors", self.fatal_errors, ValidationSeverity.FATAL
        )
        warnings = _issue_collection(
            "warnings", self.warnings, ValidationSeverity.WARNING
        )
        information = _issue_collection(
            "information", self.information, ValidationSeverity.INFORMATION
        )
        if self.valid != (not fatal_errors):
            raise ValueError("valid must equal whether fatal_errors is empty")
        if (
            isinstance(self.descriptor_count, bool)
            or not isinstance(self.descriptor_count, int)
            or self.descriptor_count < 0
        ):
            raise ValueError("descriptor_count must be a non-negative integer")
        route_keys = _normalized_collection(
            "route_keys",
            self.route_keys,
            validator=lambda name, value: _route_key(name, value),
        )
        enabled_modules = _normalized_collection(
            "enabled_modules",
            self.enabled_modules,
            validator=_module_identifier,
        )
        checked_at = _timestamp("checked_at", self.checked_at)
        edition_id = _module_identifier("edition_id", self.edition_id)
        object.__setattr__(self, "fatal_errors", fatal_errors)
        object.__setattr__(self, "warnings", warnings)
        object.__setattr__(self, "information", information)
        object.__setattr__(self, "route_keys", route_keys)
        object.__setattr__(self, "checked_at", checked_at)
        object.__setattr__(self, "edition_id", edition_id)
        object.__setattr__(self, "enabled_modules", enabled_modules)

    def to_dict(self) -> dict[str, object]:
        """Return the complete report as deterministic JSON primitives."""

        return {
            "valid": self.valid,
            "fatal_errors": [issue.to_dict() for issue in self.fatal_errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
            "information": [issue.to_dict() for issue in self.information],
            "descriptor_count": self.descriptor_count,
            "route_keys": list(self.route_keys),
            "checked_at": self.checked_at,
            "edition_id": self.edition_id,
            "enabled_modules": list(self.enabled_modules),
        }

    def has_code(self, code: str) -> bool:
        """Return whether any severity collection contains ``code``."""

        try:
            normalized = _code("code", code)
        except (TypeError, ValueError):
            return False
        return any(
            issue.code == normalized
            for issues in (self.fatal_errors, self.warnings, self.information)
            for issue in issues
        )

    def raise_for_fatal(self) -> None:
        """Raise only a safe count/code summary when fatal issues exist."""

        if self.fatal_errors:
            raise RegistryValidationError(
                fatal_count=len(self.fatal_errors),
                codes=tuple(sorted({issue.code for issue in self.fatal_errors})),
            )


@dataclass(frozen=True)
class CleanupOutcome:
    """JSON-safe metadata for one future registry cleanup attempt."""

    route_key: str
    scope_id: str | None
    success: bool
    reason_code: str
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "route_key", _route_key("route_key", self.route_key))
        object.__setattr__(
            self, "scope_id", _optional_identifier("scope_id", self.scope_id)
        )
        if not isinstance(self.success, bool):
            raise TypeError("success must be a bool")
        object.__setattr__(
            self, "reason_code", _code("reason_code", self.reason_code)
        )
        object.__setattr__(
            self,
            "message",
            _safe_diagnostic("message", self.message, allow_empty=True),
        )

    def to_dict(self) -> dict[str, object]:
        """Return the outcome as stable JSON primitives."""

        return {
            "route_key": self.route_key,
            "scope_id": self.scope_id,
            "success": self.success,
            "reason_code": self.reason_code,
            "message": self.message,
        }


def _normalized_collection(
    name: str,
    values: object,
    *,
    validator: Callable[[str, object], str],
    allow_empty: bool = True,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{name} must be a collection of strings")
    try:
        items = tuple(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise TypeError(f"{name} must be an iterable") from exc
    normalized = tuple(validator(name, item) for item in items)
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{name} must not contain duplicates")
    if not allow_empty and not normalized:
        raise ValueError(f"{name} must not be empty")
    return tuple(sorted(normalized))


def _issue_collection(
    name: str,
    values: object,
    severity: ValidationSeverity,
) -> tuple[ValidationIssue, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{name} must be a collection of ValidationIssue")
    try:
        issues = tuple(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise TypeError(f"{name} must be an iterable") from exc
    if not all(isinstance(issue, ValidationIssue) for issue in issues):
        raise TypeError(f"{name} must contain only ValidationIssue values")
    if any(issue.severity is not severity for issue in issues):
        raise ValueError(f"{name} contains an issue with the wrong severity")
    return tuple(
        sorted(
            issues,
            key=lambda issue: (
                issue.code,
                issue.route_key or "",
                issue.symbol or "",
                issue.message,
            ),
        )
    )


def _bounded_string(
    name: str,
    value: object,
    *,
    limit: int = _IDENTIFIER_LIMIT,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if value != value.strip():
        raise ValueError(f"{name} must not contain surrounding whitespace")
    if not value and not allow_empty:
        raise ValueError(f"{name} must not be empty")
    if len(value) > limit:
        raise ValueError(f"{name} is too long")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{name} must not contain control characters")
    return value


def _route_key(name: str, value: object) -> str:
    text = _bounded_string(name, value)
    if not _ROUTE_RE.fullmatch(text):
        raise ValueError(f"{name} must be normalized lower snake_case")
    return text


def _optional_route_key(name: str, value: object | None) -> str | None:
    return None if value is None else _route_key(name, value)


def _display_name(name: str, value: object) -> str:
    return _bounded_string(name, value, limit=_DISPLAY_NAME_LIMIT)


def _module_identifier(name: str, value: object) -> str:
    text = _bounded_string(name, value)
    if not _MODULE_RE.fullmatch(text):
        raise ValueError(f"{name} must be a normalized module identifier")
    return text


def _namespaced_identifier(name: str, value: object) -> str:
    text = _bounded_string(name, value)
    if not _NAMESPACED_RE.fullmatch(text):
        raise ValueError(f"{name} must be a normalized namespaced identifier")
    return text


def _alias(name: str, value: object) -> str:
    text = _bounded_string(name, value)
    if not _ALIAS_RE.fullmatch(text):
        raise ValueError(f"{name} must be a normalized alias")
    return text


def _code(name: str, value: object) -> str:
    text = _bounded_string(name, value)
    if not _CODE_RE.fullmatch(text):
        raise ValueError(f"{name} must be a normalized reason code")
    return text


def _optional_code(name: str, value: object | None) -> str | None:
    return None if value is None else _code(name, value)


def _identifier_token(name: str, value: object, *, allow_dots: bool = False) -> str:
    text = _bounded_string(name, value)
    pattern = _NAMESPACED_RE if allow_dots else _ALIAS_RE
    if not pattern.fullmatch(text):
        raise ValueError(f"{name} must be a bounded identifier")
    return text


def _optional_identifier(name: str, value: object | None) -> str | None:
    if value is None:
        return None
    text = _bounded_string(name, value)
    if any(character.isspace() for character in text):
        raise ValueError(f"{name} must not contain whitespace")
    return text


def _safe_diagnostic(
    name: str,
    value: object,
    *,
    allow_empty: bool = False,
) -> str:
    text = _bounded_string(
        name, value, limit=_DIAGNOSTIC_LIMIT, allow_empty=allow_empty
    )
    if (
        text.startswith("\\\\")
        or _WINDOWS_ABSOLUTE_PATH_RE.search(text)
        or _POSIX_ABSOLUTE_PATH_RE.search(text)
    ):
        raise ValueError(f"{name} must not contain an absolute path")
    if _SENSITIVE_ASSIGNMENT_RE.search(text):
        raise ValueError(f"{name} must not contain secret assignments")
    return text


def _timestamp(name: str, value: object) -> str:
    text = _safe_diagnostic(name, value)
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO-8601 timestamp") from exc
    return text


__all__ = [
    "AgentAvailability",
    "AgentCleanupError",
    "AgentConstructionCycleError",
    "AgentConstructionError",
    "AgentDescriptor",
    "AgentFactory",
    "AgentFactoryContext",
    "AgentInitializationTimeoutError",
    "AgentLifetime",
    "AgentRegistryError",
    "AgentRegistryValidationReport",
    "AgentResolution",
    "AgentUnavailableError",
    "CleanupOutcome",
    "DuplicateAgentRegistrationError",
    "InvalidAgentDescriptorError",
    "InvalidAgentScopeError",
    "RegistryFrozenError",
    "RegistryNotFrozenError",
    "RegistryShutdownError",
    "RegistryValidationError",
    "UnknownAgentRouteError",
    "ValidationIssue",
    "ValidationSeverity",
]
