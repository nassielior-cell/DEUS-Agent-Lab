# SPDX-License-Identifier: MPL-2.0
"""Task 108 tests for registry contract values and typed failures only."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import importlib
import json
import math
from pathlib import Path
import sys

import pytest

from core.agent_registry_contract import (
    AgentAvailability,
    AgentCleanupError,
    AgentConstructionCycleError,
    AgentConstructionError,
    AgentDescriptor,
    AgentFactory,
    AgentFactoryContext,
    AgentInitializationTimeoutError,
    AgentLifetime,
    AgentRegistryError,
    AgentRegistryValidationReport,
    AgentResolution,
    AgentUnavailableError,
    CleanupOutcome,
    DuplicateAgentRegistrationError,
    InvalidAgentDescriptorError,
    InvalidAgentScopeError,
    RegistryFrozenError,
    RegistryNotFrozenError,
    RegistryShutdownError,
    RegistryValidationError,
    UnknownAgentRouteError,
    ValidationIssue,
    ValidationSeverity,
)


def fake_factory(context: AgentFactoryContext) -> object:
    return object()


def cleanup(_handler: object) -> None:
    return None


def hardware(_profile: object | None) -> tuple[bool, str]:
    return True, "eligible"


def descriptor(**overrides: object) -> AgentDescriptor:
    values: dict[str, object] = {
        "route_key": "browser_agent",
        "display_name": "BrowserAgent",
        "supported_intents": ("browser", "open_url"),
        "supported_capabilities": ("browser.open_url", "browser.search"),
        "factory": fake_factory,
        "lifetime": AgentLifetime.SINGLETON,
        "optional_dependencies": ("playwright",),
        "module_id": "builtin.browser",
        "eligible_editions": frozenset({"pro", "standard"}),
        "hardware_eligibility": hardware,
        "required": True,
        "stateful": True,
        "cleanup_hook": cleanup,
        "diagnostic_modes": ("browser_diagnostics",),
        "legacy_aliases": ("BrowserAgent", "browser"),
        "registration_order": 4,
        "initialization_timeout_seconds": 3.5,
    }
    values.update(overrides)
    return AgentDescriptor(**values)  # type: ignore[arg-type]


def issue(
    code: str = "missing_route",
    severity: ValidationSeverity = ValidationSeverity.FATAL,
    route_key: str | None = "browser_agent",
    message: str = "A required route is unavailable.",
) -> ValidationIssue:
    return ValidationIssue(code, severity, route_key, "BrowserAgent", message)


def report(**overrides: object) -> AgentRegistryValidationReport:
    values: dict[str, object] = {
        "valid": True,
        "fatal_errors": (),
        "warnings": (),
        "information": (),
        "descriptor_count": 2,
        "route_keys": ("browser_agent", "code_agent"),
        "checked_at": "2026-07-13T10:30:00+00:00",
        "edition_id": "standard",
        "enabled_modules": ("builtin.browser", "builtin.code"),
    }
    values.update(overrides)
    return AgentRegistryValidationReport(**values)  # type: ignore[arg-type]


def resolution(**overrides: object) -> AgentResolution:
    desc = overrides.pop("descriptor", descriptor(stateful=False, cleanup_hook=None))
    assert isinstance(desc, AgentDescriptor)
    values: dict[str, object] = {
        "route_key": desc.route_key,
        "display_name": desc.display_name,
        "intent": "browser",
        "capability": "browser.open_url",
        "availability": AgentAvailability.AVAILABLE,
        "reason_code": "resolved",
        "reason": "Route is available.",
        "descriptor": desc,
        "handler": object(),
        "created": True,
        "lifetime": desc.lifetime,
        "scope_id": None,
    }
    values.update(overrides)
    return AgentResolution(**values)  # type: ignore[arg-type]


def test_enum_values_are_exact_and_json_natural() -> None:
    assert [value.value for value in AgentLifetime] == [
        "singleton",
        "per_request",
        "per_workflow",
        "manual_mode_only",
    ]
    assert [value.value for value in AgentAvailability] == [
        "available",
        "disabled_by_module",
        "disabled_by_edition",
        "unsupported_hardware",
        "missing_dependency",
        "construction_failed",
        "initialization_timeout",
        "shut_down",
    ]
    assert [value.value for value in ValidationSeverity] == [
        "fatal",
        "warning",
        "information",
    ]
    assert json.dumps(AgentLifetime.SINGLETON) == '"singleton"'


def test_valid_descriptor_is_normalized_and_factory_matches_protocol() -> None:
    value = descriptor(
        supported_intents=["open_url", "browser"],
        eligible_editions={"standard", "pro"},
    )
    assert value.supported_intents == ("browser", "open_url")
    assert value.eligible_editions == frozenset({"pro", "standard"})
    assert isinstance(fake_factory, AgentFactory)


def test_descriptor_is_frozen_and_nested_collections_are_immutable() -> None:
    value = descriptor()
    with pytest.raises(FrozenInstanceError):
        value.route_key = "changed"  # type: ignore[misc]
    assert isinstance(value.supported_intents, tuple)
    assert isinstance(value.eligible_editions, frozenset)
    with pytest.raises(AttributeError):
        value.supported_intents.append("changed")  # type: ignore[attr-defined]


def test_caller_mutation_does_not_change_descriptor_collections() -> None:
    intents = ["browser"]
    aliases = ["BrowserAgent"]
    editions = {"standard"}
    value = descriptor(
        supported_intents=intents,
        legacy_aliases=aliases,
        eligible_editions=editions,
    )
    intents.append("open_url")
    aliases[0] = "Changed"
    editions.add("pro")
    assert value.supported_intents == ("browser",)
    assert value.legacy_aliases == ("BrowserAgent",)
    assert value.eligible_editions == frozenset({"standard"})


@pytest.mark.parametrize(
    "route_key",
    ["BrowserAgent", "browser-agent", " browser_agent", "browser__agent", ""],
)
def test_invalid_route_key_is_rejected(route_key: str) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(route_key=route_key)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("display_name", ""),
        ("display_name", " BrowserAgent"),
        ("display_name", "x" * 161),
        ("module_id", ""),
        ("module_id", "Builtin.Browser"),
        ("module_id", "module/path"),
    ],
)
def test_invalid_display_or_module_identifier_is_rejected(
    field: str, value: str
) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(**{field: value})


@pytest.mark.parametrize(
    ("field", "values"),
    [
        ("supported_intents", ["browser", "browser"]),
        ("supported_capabilities", ["browser.search", "browser.search"]),
        ("optional_dependencies", ["playwright", "playwright"]),
        ("eligible_editions", ["pro", "pro"]),
        ("diagnostic_modes", ["browser_diagnostics", "browser_diagnostics"]),
        ("legacy_aliases", ["BrowserAgent", "BrowserAgent"]),
    ],
)
def test_duplicate_descriptor_collection_entries_are_rejected(
    field: str, values: list[str]
) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(**{field: values})


def test_alias_cannot_equal_canonical_route() -> None:
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        descriptor(legacy_aliases=("browser_agent",))
    assert caught.value.reason_code == "alias_matches_route_key"


@pytest.mark.parametrize("order", [-1, True, 1.5])
def test_registration_order_must_be_non_negative_integer(order: object) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(registration_order=order)


@pytest.mark.parametrize(
    "timeout", [0, -1, math.nan, math.inf, -math.inf, True]
)
def test_timeout_must_be_positive_and_finite(timeout: object) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(initialization_timeout_seconds=timeout)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("factory", object()),
        ("cleanup_hook", object()),
        ("hardware_eligibility", object()),
    ],
)
def test_factory_and_hooks_must_be_callable(field: str, value: object) -> None:
    with pytest.raises(InvalidAgentDescriptorError):
        descriptor(**{field: value})


def test_manual_only_descriptor_cannot_advertise_routed_intents() -> None:
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        descriptor(lifetime="manual_mode_only")
    assert caught.value.reason_code == "manual_descriptor_has_routed_intents"
    manual = descriptor(
        lifetime="manual_mode_only",
        supported_intents=(),
        stateful=False,
        cleanup_hook=None,
    )
    assert manual.lifetime is AgentLifetime.MANUAL_MODE_ONLY


@pytest.mark.parametrize(
    "lifetime",
    ["singleton", "per_request", "per_workflow", "manual_mode_only"],
)
def test_stateful_descriptor_requires_explicit_cleanup(lifetime: str) -> None:
    intents: tuple[str, ...] = () if lifetime == "manual_mode_only" else ("browser",)
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        descriptor(
            lifetime=lifetime,
            supported_intents=intents,
            stateful=True,
            cleanup_hook=None,
        )
    assert caught.value.reason_code == "stateful_descriptor_missing_cleanup"


def test_descriptor_support_queries_are_pure_and_reject_malformed_queries() -> None:
    value = descriptor()
    assert value.supports_intent("browser")
    assert not value.supports_intent("Browser")
    assert value.supports_capability("browser.open_url")
    assert not value.supports_capability("browser/open_url")


def test_descriptor_metadata_is_json_safe_deterministic_and_callable_free() -> None:
    class SecretCallable:
        def __call__(self, *_args: object) -> object:
            return object()

        def __repr__(self) -> str:
            return "FACTORY_SECRET_REPR"

    value = descriptor(
        factory=SecretCallable(),
        cleanup_hook=SecretCallable(),
        hardware_eligibility=SecretCallable(),
    )
    metadata = value.metadata_dict()
    encoded = json.dumps(metadata, sort_keys=True)
    assert json.dumps(value.metadata_dict(), sort_keys=True) == encoded
    assert "FACTORY_SECRET_REPR" not in encoded
    assert "factory" not in metadata
    assert "cleanup_hook" not in metadata
    assert "hardware_eligibility" not in metadata
    assert metadata["has_cleanup_hook"] is True


def test_factory_context_has_read_only_snapshot_of_shared_services() -> None:
    service = object()
    supplied = {"browser_runtime": service}
    context = AgentFactoryContext(
        settings=object(),
        shared_services=supplied,
        request_id="request-1",
        manual_mode=False,
    )
    supplied["browser_runtime"] = object()
    supplied["new_service"] = object()
    assert context.shared_services["browser_runtime"] is service
    assert "new_service" not in context.shared_services
    with pytest.raises(TypeError):
        context.shared_services["changed"] = object()  # type: ignore[index]


@pytest.mark.parametrize("identifier", ["", " request", "request\n2", "x" * 129])
def test_factory_context_rejects_malformed_supplied_ids(identifier: str) -> None:
    with pytest.raises((TypeError, ValueError)):
        AgentFactoryContext(request_id=identifier)


def test_available_resolution_can_hold_and_return_handler() -> None:
    handler = object()
    value = resolution(handler=handler)
    assert value.require_handler() is handler
    with pytest.raises(FrozenInstanceError):
        value.created = False  # type: ignore[misc]


@pytest.mark.parametrize(
    "availability",
    [
        AgentAvailability.DISABLED_BY_MODULE,
        AgentAvailability.MISSING_DEPENDENCY,
        AgentAvailability.CONSTRUCTION_FAILED,
    ],
)
def test_unavailable_resolution_cannot_expose_handler(
    availability: AgentAvailability,
) -> None:
    with pytest.raises(ValueError):
        resolution(availability=availability, handler=object(), created=False)


def test_created_resolution_requires_live_available_handler() -> None:
    with pytest.raises(ValueError):
        resolution(handler=None, created=True)
    with pytest.raises(ValueError):
        resolution(
            availability=AgentAvailability.MISSING_DEPENDENCY,
            handler=None,
            created=True,
        )


@pytest.mark.parametrize(
    "change",
    [
        {"route_key": "code_agent"},
        {"display_name": "DifferentAgent"},
        {"lifetime": AgentLifetime.PER_REQUEST},
    ],
)
def test_resolution_identity_must_match_descriptor(change: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        resolution(**change)


def test_scoped_live_resolution_requires_scope_id() -> None:
    desc = descriptor(
        lifetime="per_request", stateful=False, cleanup_hook=None
    )
    with pytest.raises(ValueError):
        resolution(descriptor=desc)
    value = resolution(descriptor=desc, scope_id="request-1")
    assert value.scope_id == "request-1"


def test_require_handler_raises_safe_typed_unavailable_error() -> None:
    value = resolution(
        availability=AgentAvailability.DISABLED_BY_EDITION,
        reason_code="disabled_by_edition",
        reason="This capability is unavailable in the selected edition.",
        handler=None,
        created=False,
    )
    with pytest.raises(AgentUnavailableError) as caught:
        value.require_handler()
    assert caught.value.route_key == "browser_agent"
    assert caught.value.availability is AgentAvailability.DISABLED_BY_EDITION
    assert "This capability" not in str(caught.value)


def test_resolution_metadata_excludes_handler_descriptor_and_callables() -> None:
    value = resolution(handler=object())
    metadata = value.metadata_dict()
    encoded = json.dumps(metadata, sort_keys=True)
    assert "handler" not in metadata
    assert "descriptor" not in metadata
    assert "factory" not in encoded
    assert metadata["availability"] == "available"


def test_resolution_diagnostics_reject_control_characters_and_absolute_paths() -> None:
    with pytest.raises(ValueError):
        resolution(reason="unsafe\nmessage")
    with pytest.raises(ValueError):
        resolution(reason=r"Failure at C:\secrets\token.txt")
    with pytest.raises(ValueError):
        resolution(reason="Failure at /home/user/token.txt")
    with pytest.raises(ValueError):
        resolution(reason="token=do-not-serialize")


def test_validation_issue_is_frozen_and_json_safe() -> None:
    value = issue(severity=ValidationSeverity.WARNING)
    assert value.to_dict()["severity"] == "warning"
    json.dumps(value.to_dict())
    with pytest.raises(FrozenInstanceError):
        value.code = "changed"  # type: ignore[misc]


def test_validation_report_validity_must_match_fatal_issues() -> None:
    with pytest.raises(ValueError):
        report(valid=True, fatal_errors=(issue(),))
    with pytest.raises(ValueError):
        report(valid=False, fatal_errors=())
    invalid = report(valid=False, fatal_errors=(issue(),))
    assert not invalid.valid


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("fatal_errors", (issue(severity=ValidationSeverity.WARNING),)),
        ("warnings", (issue(severity=ValidationSeverity.INFORMATION),)),
        ("information", (issue(severity=ValidationSeverity.FATAL),)),
    ],
)
def test_validation_report_rejects_mixed_severity_lists(
    field: str, value: tuple[ValidationIssue, ...]
) -> None:
    overrides: dict[str, object] = {field: value}
    if field == "fatal_errors":
        overrides["valid"] = False
    with pytest.raises(ValueError):
        report(**overrides)


def test_validation_report_has_deterministic_issue_and_identity_ordering() -> None:
    warning_b = issue(
        "route_unavailable",
        ValidationSeverity.WARNING,
        "code_agent",
        "Second warning.",
    )
    warning_a = issue(
        "dependency_missing",
        ValidationSeverity.WARNING,
        "browser_agent",
        "First warning.",
    )
    value = report(
        warnings=[warning_b, warning_a],
        route_keys=["code_agent", "browser_agent"],
        enabled_modules=["builtin.code", "builtin.browser"],
    )
    assert [item.code for item in value.warnings] == [
        "dependency_missing",
        "route_unavailable",
    ]
    assert value.route_keys == ("browser_agent", "code_agent")
    assert value.enabled_modules == ("builtin.browser", "builtin.code")
    assert json.dumps(value.to_dict(), sort_keys=True)


def test_validation_report_has_code_checks_all_severities() -> None:
    value = report(
        warnings=(issue("optional_disabled", ValidationSeverity.WARNING),),
        information=(issue("catalog_checked", ValidationSeverity.INFORMATION),),
    )
    assert value.has_code("optional_disabled")
    assert value.has_code("catalog_checked")
    assert not value.has_code("missing_code")
    assert not value.has_code("INVALID CODE")


def test_raise_for_fatal_uses_safe_summary_not_issue_messages() -> None:
    fatal = issue(message="Safe public validation message.")
    value = report(valid=False, fatal_errors=(fatal,))
    with pytest.raises(RegistryValidationError) as caught:
        value.raise_for_fatal()
    assert caught.value.fatal_count == 1
    assert caught.value.codes == ("missing_route",)
    assert "Safe public validation message" not in str(caught.value)
    report().raise_for_fatal()


def test_cleanup_outcome_is_frozen_and_json_safe() -> None:
    value = CleanupOutcome(
        "browser_agent", "workflow-1", False, "cleanup_failed", "Cleanup failed."
    )
    assert value.to_dict() == {
        "route_key": "browser_agent",
        "scope_id": "workflow-1",
        "success": False,
        "reason_code": "cleanup_failed",
        "message": "Cleanup failed.",
    }
    json.dumps(value.to_dict())
    with pytest.raises(FrozenInstanceError):
        value.success = True  # type: ignore[misc]


def test_exception_hierarchy_is_specific_and_string_representations_are_safe() -> None:
    direct = (
        InvalidAgentDescriptorError,
        DuplicateAgentRegistrationError,
        RegistryFrozenError,
        RegistryNotFrozenError,
        UnknownAgentRouteError,
        InvalidAgentScopeError,
        RegistryShutdownError,
        AgentCleanupError,
    )
    assert all(issubclass(kind, AgentRegistryError) for kind in direct)
    assert issubclass(AgentConstructionError, AgentUnavailableError)
    assert issubclass(AgentInitializationTimeoutError, AgentConstructionError)
    assert issubclass(AgentConstructionCycleError, AgentConstructionError)
    error = AgentConstructionError(
        route_key="browser_agent",
        availability=AgentAvailability.CONSTRUCTION_FAILED,
        reason_code="factory_raised",
    )
    rendered = str(error)
    assert "browser_agent" in rendered
    assert "construction_failed" in rendered
    assert "factory_raised" in rendered
    assert "object at 0x" not in rendered




def test_contract_module_uses_only_standard_library_runtime_imports() -> None:
    module = importlib.import_module("core.agent_registry_contract")
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "pytest" not in source
    assert "pydantic" not in source
    assert "importlib" not in source
