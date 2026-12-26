# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import ast
import importlib
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic
from typing import Callable

import pytest

from core.agent_registry import AgentRegistry
from core.agent_registry_contract import (
    AgentAvailability,
    AgentConstructionCycleError,
    AgentConstructionError,
    AgentDescriptor,
    AgentFactoryContext,
    AgentInitializationTimeoutError,
    AgentLifetime,
    AgentUnavailableError,
    DuplicateAgentRegistrationError,
    InvalidAgentDescriptorError,
    InvalidAgentScopeError,
    RegistryFrozenError,
    RegistryNotFrozenError,
    RegistryShutdownError,
    UnknownAgentRouteError,
)


def _factory(_context: AgentFactoryContext) -> object:
    return object()


def make_descriptor(
    route_key: str = "alpha_agent",
    *,
    order: int = 1,
    factory: Callable[[AgentFactoryContext], object] = _factory,
    lifetime: AgentLifetime = AgentLifetime.SINGLETON,
    display_name: str | None = None,
    intents: tuple[str, ...] | None = None,
    capabilities: tuple[str, ...] | None = None,
    aliases: tuple[str, ...] = (),
    module_id: str = "module.alpha",
    editions: frozenset[str] | None = None,
    dependencies: tuple[str, ...] = (),
    hardware: Callable[[object | None], tuple[bool, str]] | None = None,
    cleanup: Callable[[object], None] | None = None,
    stateful: bool = False,
    timeout: float | None = None,
) -> AgentDescriptor:
    stem = route_key.removesuffix("_agent")
    return AgentDescriptor(
        route_key=route_key,
        display_name=display_name or "".join(part.title() for part in route_key.split("_")),
        supported_intents=(stem,) if intents is None else intents,
        supported_capabilities=(f"{stem}.run",) if capabilities is None else capabilities,
        factory=factory,
        lifetime=lifetime,
        optional_dependencies=dependencies,
        module_id=module_id,
        eligible_editions=editions,
        hardware_eligibility=hardware,
        stateful=stateful,
        cleanup_hook=cleanup,
        legacy_aliases=aliases,
        registration_order=order,
        initialization_timeout_seconds=timeout,
    )


def make_registry(
    *modules: str,
    probe: Callable[[str], bool] | dict[str, bool] | None = None,
    hardware_profile: object | None = None,
    allow_overrides: bool = False,
    clock: Callable[[], datetime] | None = None,
    monotonic_clock: Callable[[], float] | None = None,
) -> AgentRegistry:
    return AgentRegistry(
        edition_id="standard",
        enabled_modules=modules or ("module.alpha", "module.beta", "module.gamma"),
        dependency_probe=probe,
        hardware_profile=hardware_profile,
        allow_test_overrides=allow_overrides,
        clock=clock,
        monotonic_clock=monotonic_clock,
    )


def freeze_with(registry: AgentRegistry, *descriptors: AgentDescriptor) -> None:
    for descriptor in descriptors:
        registry.register(descriptor)
    registry.freeze()


def _wait_for_waiters(registry: AgentRegistry, count: int = 1) -> None:
    deadline = monotonic() + 2.0
    with registry._lock:  # type: ignore[attr-defined]
        while sum(
            marker.waiters
            for marker in registry._inflight.values()  # type: ignore[attr-defined]
        ) < count:
            remaining = deadline - monotonic()
            assert remaining > 0, "construction waiter did not block"
            registry._state_changed.wait(remaining)  # type: ignore[attr-defined]


def _thread_call(target: Callable[[], object], results: list[object]) -> Thread:
    def run() -> None:
        try:
            results.append(target())
        except Exception as exc:  # test capture only
            results.append(exc)

    thread = Thread(target=run)
    thread.start()
    return thread


def test_empty_registry_freeze_is_valid_json_safe_and_idempotent() -> None:
    fixed = datetime(2026, 7, 13, 9, 30, tzinfo=timezone.utc)
    registry = make_registry(clock=lambda: fixed)
    first = registry.freeze()
    second = registry.freeze()
    assert first is second
    assert first.valid and first.descriptor_count == 0
    assert first.route_keys == ()
    assert first.checked_at == "2026-07-13T09:30:00+00:00"
    json.dumps(first.to_dict())


def test_successful_registration_and_deterministic_metadata_lookup() -> None:
    registry = make_registry()
    later = make_descriptor("beta_agent", order=8, aliases=("LegacyBeta",))
    earlier = make_descriptor("alpha_agent", order=2, aliases=("LegacyAlpha",))
    registry.register(later)
    registry.register(earlier)
    assert registry.descriptor("LegacyAlpha") is earlier
    registry.freeze()
    assert registry.list_descriptors() == (earlier, later)
    assert registry.descriptor("alpha_agent") is earlier
    assert registry.descriptor("LegacyAlpha") is earlier
    assert registry.descriptor(" malformed ") is None
    assert registry.descriptor(3) is None  # type: ignore[arg-type]


def test_manual_filtering_does_not_construct() -> None:
    calls = 0

    def factory(_context: AgentFactoryContext) -> object:
        nonlocal calls
        calls += 1
        return object()

    normal = make_descriptor(factory=factory)
    manual = make_descriptor(
        "beta_agent",
        order=2,
        factory=factory,
        lifetime=AgentLifetime.MANUAL_MODE_ONLY,
        intents=(),
    )
    registry = make_registry()
    freeze_with(registry, manual, normal)
    assert registry.list_descriptors(False) == (normal,)
    assert calls == 0


def test_registration_rejects_wrong_type_atomically() -> None:
    registry = make_registry()
    original = make_descriptor()
    registry.register(original)
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        registry.register(object())  # type: ignore[arg-type]
    assert caught.value.reason_code == "descriptor_type_invalid"
    assert registry.list_descriptors() == (original,)


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        (make_descriptor(), make_descriptor(order=2), "duplicate_route_key"),
        (
            make_descriptor(),
            make_descriptor("beta_agent", order=2, display_name="AlphaAgent"),
            "duplicate_display_name",
        ),
        (
            make_descriptor(),
            make_descriptor("beta_agent", order=1),
            "duplicate_registration_order",
        ),
        (
            make_descriptor(aliases=("beta_agent",)),
            make_descriptor("beta_agent", order=2),
            "alias_conflicts_with_route_key",
        ),
        (
            make_descriptor(aliases=("SharedAlias",)),
            make_descriptor("beta_agent", order=2, aliases=("SharedAlias",)),
            "duplicate_alias",
        ),
        (
            make_descriptor(aliases=("BetaAgent",)),
            make_descriptor("beta_agent", order=2),
            "alias_conflicts_with_display_name",
        ),
        (
            make_descriptor(),
            make_descriptor("beta_agent", order=2, intents=("alpha",)),
            "conflicting_supported_intent",
        ),
        (
            make_descriptor(),
            make_descriptor(
                "beta_agent", order=2, capabilities=("alpha.run",)
            ),
            "conflicting_supported_capability",
        ),
    ],
)
def test_duplicate_and_conflicting_registration_is_atomic(
    first: AgentDescriptor, second: AgentDescriptor, reason: str
) -> None:
    registry = make_registry()
    registry.register(first)
    before = registry.list_descriptors()
    with pytest.raises(DuplicateAgentRegistrationError) as caught:
        registry.register(second)
    assert caught.value.reason_code == reason
    assert registry.list_descriptors() == before


def test_registration_rejected_after_freeze_and_shutdown() -> None:
    frozen = make_registry()
    frozen.freeze()
    with pytest.raises(RegistryFrozenError):
        frozen.register(make_descriptor())
    shut_down = make_registry()
    shut_down.shutdown()
    with pytest.raises(RegistryShutdownError):
        shut_down.register(make_descriptor())


def test_freeze_executes_no_factory_or_hooks() -> None:
    calls: list[str] = []

    def factory(_context: AgentFactoryContext) -> object:
        calls.append("factory")
        return object()

    def hardware(_profile: object | None) -> tuple[bool, str]:
        calls.append("hardware")
        return True, "ok"

    def cleanup(_handler: object) -> None:
        calls.append("cleanup")

    descriptor = make_descriptor(factory=factory, hardware=hardware, cleanup=cleanup)
    registry = make_registry()
    registry.register(descriptor)
    registry.freeze()
    registry.freeze()
    assert calls == []


def test_resolution_requires_freeze_and_unknown_policy_is_typed() -> None:
    registry = make_registry()
    registry.register(make_descriptor())
    with pytest.raises(RegistryNotFrozenError):
        registry.resolve_route(intent="alpha")
    registry.freeze()
    for kwargs in (
        {"intent": "missing"},
        {"capability": "missing.run"},
        {"intent": None, "capability": None},
        {"intent": " malformed", "capability": None},
    ):
        with pytest.raises(UnknownAgentRouteError):
            registry.resolve_route(**kwargs)  # type: ignore[arg-type]
    with pytest.raises(UnknownAgentRouteError):
        registry.resolve_handler(
            "missing_agent", factory_context=AgentFactoryContext()
        )


def test_metadata_route_resolution_by_intent_capability_and_both_is_lazy() -> None:
    calls = 0

    def factory(_context: AgentFactoryContext) -> object:
        nonlocal calls
        calls += 1
        return object()

    registry = make_registry()
    descriptor = make_descriptor(factory=factory)
    freeze_with(registry, descriptor)
    intent = registry.resolve_route(intent="alpha")
    capability = registry.resolve_route(capability="alpha.run")
    both = registry.resolve_route(intent="alpha", capability="alpha.run")
    assert all(
        value.descriptor is descriptor and value.handler is None and not value.created
        for value in (intent, capability, both)
    )
    assert calls == 0


def test_mismatched_intent_and_capability_is_rejected() -> None:
    registry = make_registry()
    freeze_with(
        registry,
        make_descriptor(),
        make_descriptor("beta_agent", order=2),
    )
    with pytest.raises(UnknownAgentRouteError) as caught:
        registry.resolve_route(intent="alpha", capability="beta.run")
    assert caught.value.reason_code == "route_metadata_mismatch"


@pytest.mark.parametrize(
    ("registry", "descriptor", "availability"),
    [
        (
            make_registry("module.beta"),
            make_descriptor(),
            AgentAvailability.DISABLED_BY_MODULE,
        ),
        (
            make_registry(),
            make_descriptor(editions=frozenset({"pro"})),
            AgentAvailability.DISABLED_BY_EDITION,
        ),
        (
            make_registry(probe={"optional.lib": False}),
            make_descriptor(dependencies=("optional.lib",)),
            AgentAvailability.MISSING_DEPENDENCY,
        ),
        (
            make_registry(hardware_profile={"gpu": False}),
            make_descriptor(hardware=lambda _profile: (False, "secret detail")),
            AgentAvailability.UNSUPPORTED_HARDWARE,
        ),
    ],
)
def test_known_unavailable_metadata_and_handler_do_not_fallback_or_construct(
    registry: AgentRegistry,
    descriptor: AgentDescriptor,
    availability: AgentAvailability,
) -> None:
    freeze_with(registry, descriptor)
    metadata = registry.resolve_route(intent="alpha")
    live = registry.resolve_handler(
        "alpha_agent", factory_context=AgentFactoryContext()
    )
    assert metadata.availability is availability and metadata.handler is None
    assert live.availability is availability and live.handler is None


def test_hardware_and_dependency_probe_failures_are_redacted() -> None:
    def explode(_value: object) -> object:
        raise RuntimeError(r"token=secret C:\private\file")

    hardware_registry = make_registry()
    freeze_with(
        hardware_registry,
        make_descriptor(hardware=explode),  # type: ignore[arg-type]
    )
    result = hardware_registry.resolve_route(intent="alpha")
    assert result.availability is AgentAvailability.UNSUPPORTED_HARDWARE
    assert "secret" not in json.dumps(result.metadata_dict())

    dependency_registry = make_registry(probe=explode)  # type: ignore[arg-type]
    freeze_with(
        dependency_registry,
        make_descriptor(dependencies=("optional.lib",)),
    )
    assert (
        dependency_registry.resolve_route(intent="alpha").availability
        is AgentAvailability.MISSING_DEPENDENCY
    )


def test_singleton_is_lazy_and_reused_with_supplied_context() -> None:
    contexts: list[AgentFactoryContext] = []

    def factory(context: AgentFactoryContext) -> object:
        contexts.append(context)
        return object()

    registry = make_registry()
    freeze_with(registry, make_descriptor(factory=factory, aliases=("Legacy",)))
    context = AgentFactoryContext(settings=object())
    first = registry.resolve_handler("Legacy", factory_context=context)
    second = registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    assert first.created and not second.created
    assert first.handler is second.handler
    assert contexts == [context]


def test_concurrent_singleton_first_use_constructs_once() -> None:
    entered = Event()
    release = Event()
    calls = 0

    def factory(_context: AgentFactoryContext) -> object:
        nonlocal calls
        calls += 1
        entered.set()
        assert release.wait(2)
        return object()

    registry = make_registry()
    freeze_with(registry, make_descriptor(factory=factory))
    results: list[object] = []
    first = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    assert entered.wait(2)
    second = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    _wait_for_waiters(registry)
    release.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive()
    assert calls == 1
    assert len(results) == 2 and all(not isinstance(item, Exception) for item in results)
    resolutions = results  # type: ignore[assignment]
    assert resolutions[0].handler is resolutions[1].handler  # type: ignore[union-attr]
    assert sorted(item.created for item in resolutions) == [False, True]  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("lifetime", "first_context", "second_context", "same"),
    [
        (
            AgentLifetime.PER_REQUEST,
            AgentFactoryContext(request_id="request-1"),
            AgentFactoryContext(request_id="request-1"),
            True,
        ),
        (
            AgentLifetime.PER_REQUEST,
            AgentFactoryContext(request_id="request-1"),
            AgentFactoryContext(request_id="request-2"),
            False,
        ),
        (
            AgentLifetime.PER_WORKFLOW,
            AgentFactoryContext(workflow_id="workflow-1"),
            AgentFactoryContext(workflow_id="workflow-1"),
            True,
        ),
        (
            AgentLifetime.PER_WORKFLOW,
            AgentFactoryContext(workflow_id="workflow-1"),
            AgentFactoryContext(workflow_id="workflow-2"),
            False,
        ),
    ],
)
def test_request_and_workflow_scope_reuse_and_isolation(
    lifetime: AgentLifetime,
    first_context: AgentFactoryContext,
    second_context: AgentFactoryContext,
    same: bool,
) -> None:
    registry = make_registry()
    freeze_with(registry, make_descriptor(lifetime=lifetime))
    first = registry.resolve_handler("alpha_agent", factory_context=first_context)
    second = registry.resolve_handler("alpha_agent", factory_context=second_context)
    assert (first.handler is second.handler) is same
    assert second.created is (not same)


def test_manual_only_requires_both_flags_and_request_scope() -> None:
    descriptor = make_descriptor(
        lifetime=AgentLifetime.MANUAL_MODE_ONLY,
        intents=(),
        capabilities=("alpha.manual",),
    )
    registry = make_registry()
    freeze_with(registry, descriptor)
    with pytest.raises(AgentUnavailableError):
        registry.resolve_route(capability="alpha.manual")
    metadata = registry.resolve_route(capability="alpha.manual", manual=True)
    assert metadata.handler is None and metadata.availability is AgentAvailability.AVAILABLE
    with pytest.raises(AgentUnavailableError):
        registry.resolve_handler(
            "alpha_agent",
            factory_context=AgentFactoryContext(request_id="manual-1"),
            manual=True,
        )
    with pytest.raises(InvalidAgentScopeError):
        registry.resolve_handler(
            "alpha_agent",
            factory_context=AgentFactoryContext(manual_mode=True),
            manual=True,
        )
    first = registry.resolve_handler(
        "alpha_agent",
        factory_context=AgentFactoryContext(request_id="manual-1", manual_mode=True),
        manual=True,
    )
    second = registry.resolve_handler(
        "alpha_agent",
        factory_context=AgentFactoryContext(request_id="manual-1", manual_mode=True),
        manual=True,
    )
    assert first.handler is second.handler and first.scope_id == "manual-1"
    assert len(registry.release_manual("manual-1")) == 1
    assert registry.release_manual("manual-1") == ()


@pytest.mark.parametrize(
    ("lifetime", "context", "reason"),
    [
        (AgentLifetime.PER_REQUEST, AgentFactoryContext(), "request_id_required"),
        (AgentLifetime.PER_WORKFLOW, AgentFactoryContext(), "workflow_id_required"),
    ],
)
def test_missing_scope_is_typed(
    lifetime: AgentLifetime, context: AgentFactoryContext, reason: str
) -> None:
    registry = make_registry()
    freeze_with(registry, make_descriptor(lifetime=lifetime))
    with pytest.raises(InvalidAgentScopeError) as caught:
        registry.resolve_handler("alpha_agent", factory_context=context)
    assert caught.value.reason_code == reason


def test_factory_none_exception_and_timeout_are_typed_redacted_and_retryable() -> None:
    attempts = 0
    secret = r"token=do-not-leak C:\private\path"

    def failing(_context: AgentFactoryContext) -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError(secret)
        return object()

    registry = make_registry()
    freeze_with(registry, make_descriptor(factory=failing))
    with pytest.raises(AgentConstructionError) as caught:
        registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    assert caught.value.reason_code == "factory_raised"
    assert secret not in str(caught.value)
    assert registry.resolve_handler(
        "alpha_agent", factory_context=AgentFactoryContext()
    ).created
    assert attempts == 2

    none_registry = make_registry()
    freeze_with(
        none_registry,
        make_descriptor(factory=lambda _context: None),  # type: ignore[arg-type]
    )
    with pytest.raises(AgentConstructionError) as none_error:
        none_registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    assert none_error.value.reason_code == "factory_returned_none"

    ticks = iter((0.0, 2.0))
    cleaned: list[object] = []
    timeout_registry = make_registry(monotonic_clock=lambda: next(ticks))
    freeze_with(
        timeout_registry,
        make_descriptor(timeout=1.0, cleanup=cleaned.append),
    )
    with pytest.raises(AgentInitializationTimeoutError):
        timeout_registry.resolve_handler(
            "alpha_agent", factory_context=AgentFactoryContext()
        )
    assert len(cleaned) == 1 and timeout_registry.shutdown() == ()


def test_same_thread_cycle_is_detected_and_different_route_dependency_works() -> None:
    cycle_registry = make_registry()

    def cyclic(context: AgentFactoryContext) -> object:
        return cycle_registry.resolve_handler(
            "alpha_agent", factory_context=context
        ).require_handler()

    freeze_with(cycle_registry, make_descriptor(factory=cyclic))
    with pytest.raises(AgentConstructionCycleError):
        cycle_registry.resolve_handler(
            "alpha_agent", factory_context=AgentFactoryContext()
        )

    registry = make_registry()
    beta = make_descriptor("beta_agent", order=2)

    def alpha_factory(context: AgentFactoryContext) -> object:
        return registry.resolve_handler(
            "beta_agent", factory_context=context
        ).require_handler()

    alpha = make_descriptor(factory=alpha_factory)
    freeze_with(registry, alpha, beta)
    alpha_result = registry.resolve_handler(
        "alpha_agent", factory_context=AgentFactoryContext()
    )
    beta_result = registry.resolve_handler(
        "beta_agent", factory_context=AgentFactoryContext()
    )
    assert alpha_result.handler is beta_result.handler


def test_concurrent_failure_wakes_waiter_and_next_explicit_call_retries_once() -> None:
    entered = Event()
    release = Event()
    attempts = 0

    def factory(_context: AgentFactoryContext) -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            entered.set()
            assert release.wait(2)
            raise RuntimeError("private failure")
        return object()

    registry = make_registry()
    freeze_with(registry, make_descriptor(factory=factory))
    results: list[object] = []
    first = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    assert entered.wait(2)
    second = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    _wait_for_waiters(registry)
    release.set()
    first.join(2)
    second.join(2)
    assert not first.is_alive() and not second.is_alive()
    assert attempts == 1 and len(results) == 2
    assert all(
        isinstance(item, AgentConstructionError)
        and item.reason_code == "factory_raised"
        for item in results
    )
    assert registry.resolve_handler(
        "alpha_agent", factory_context=AgentFactoryContext()
    ).created
    assert attempts == 2


def test_release_request_and_workflow_cleanup_reverse_order_and_idempotence() -> None:
    cleaned: list[str] = []

    def descriptor_for(
        route: str, order: int, lifetime: AgentLifetime
    ) -> AgentDescriptor:
        return make_descriptor(
            route,
            order=order,
            lifetime=lifetime,
            factory=lambda _context, route=route: route,
            cleanup=lambda handler: cleaned.append(str(handler)),
        )

    request_registry = make_registry()
    freeze_with(
        request_registry,
        descriptor_for("alpha_agent", 1, AgentLifetime.PER_REQUEST),
        descriptor_for("beta_agent", 2, AgentLifetime.PER_REQUEST),
    )
    context = AgentFactoryContext(request_id="request-1")
    request_registry.resolve_handler("alpha_agent", factory_context=context)
    request_registry.resolve_handler("beta_agent", factory_context=context)
    outcomes = request_registry.release_request("request-1")
    assert cleaned == ["beta_agent", "alpha_agent"]
    assert all(item.success for item in outcomes)
    assert request_registry.release_request("request-1") == ()

    cleaned.clear()
    workflow_registry = make_registry()
    freeze_with(
        workflow_registry,
        descriptor_for("alpha_agent", 1, AgentLifetime.PER_WORKFLOW),
        descriptor_for("beta_agent", 2, AgentLifetime.PER_WORKFLOW),
    )
    context = AgentFactoryContext(workflow_id="workflow-1")
    workflow_registry.resolve_handler("alpha_agent", factory_context=context)
    workflow_registry.resolve_handler("beta_agent", factory_context=context)
    workflow_registry.release_workflow("workflow-1")
    assert cleaned == ["beta_agent", "alpha_agent"]


def test_cleanup_failure_is_aggregated_redacted_and_record_is_removed() -> None:
    def bad_cleanup(_handler: object) -> None:
        raise RuntimeError(r"password=secret C:\hidden")

    registry = make_registry()
    freeze_with(
        registry,
        make_descriptor(lifetime=AgentLifetime.PER_REQUEST, cleanup=bad_cleanup),
        make_descriptor(
            "beta_agent",
            order=2,
            lifetime=AgentLifetime.PER_REQUEST,
            cleanup=lambda _handler: None,
        ),
    )
    context = AgentFactoryContext(request_id="request-1")
    registry.resolve_handler("alpha_agent", factory_context=context)
    registry.resolve_handler("beta_agent", factory_context=context)
    outcomes = registry.release_request("request-1")
    assert [item.success for item in outcomes] == [True, False]
    assert "secret" not in json.dumps([item.to_dict() for item in outcomes])
    assert registry.release_request("request-1") == ()


def test_no_hook_cleanup_is_a_recorded_success_and_never_created_is_omitted() -> None:
    registry = make_registry()
    freeze_with(
        registry,
        make_descriptor(lifetime=AgentLifetime.PER_REQUEST),
        make_descriptor("beta_agent", order=2),
    )
    registry.resolve_handler(
        "alpha_agent", factory_context=AgentFactoryContext(request_id="request-1")
    )
    outcomes = registry.release_request("request-1")
    assert len(outcomes) == 1
    assert outcomes[0].success and outcomes[0].reason_code == "no_cleanup_hook"
    assert registry.shutdown() == ()


def test_shutdown_reverse_order_idempotence_and_resolution_rejection() -> None:
    cleaned: list[str] = []

    def item(route: str, order: int, lifetime: AgentLifetime) -> AgentDescriptor:
        return make_descriptor(
            route,
            order=order,
            lifetime=lifetime,
            factory=lambda _context, route=route: route,
            cleanup=lambda handler: cleaned.append(str(handler)),
        )

    registry = make_registry()
    freeze_with(
        registry,
        item("alpha_agent", 1, AgentLifetime.SINGLETON),
        item("beta_agent", 2, AgentLifetime.PER_REQUEST),
        item("gamma_agent", 3, AgentLifetime.PER_WORKFLOW),
    )
    registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    registry.resolve_handler(
        "beta_agent", factory_context=AgentFactoryContext(request_id="request-1")
    )
    registry.resolve_handler(
        "gamma_agent", factory_context=AgentFactoryContext(workflow_id="workflow-1")
    )
    first = registry.shutdown()
    second = registry.shutdown()
    assert first is second
    assert cleaned == ["gamma_agent", "beta_agent", "alpha_agent"]
    with pytest.raises(RegistryShutdownError):
        registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    with pytest.raises(RegistryShutdownError):
        registry.resolve_route(intent="alpha")


def test_shutdown_wakes_waiter_and_late_handler_is_cleaned() -> None:
    entered = Event()
    release = Event()
    cleaned: list[object] = []

    def factory(_context: AgentFactoryContext) -> object:
        entered.set()
        assert release.wait(2)
        return object()

    registry = make_registry()
    freeze_with(registry, make_descriptor(factory=factory, cleanup=cleaned.append))
    results: list[object] = []
    owner = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    assert entered.wait(2)
    waiter = _thread_call(
        lambda: registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext()),
        results,
    )
    _wait_for_waiters(registry)
    assert registry.shutdown() == ()
    waiter.join(2)
    assert not waiter.is_alive()
    release.set()
    owner.join(2)
    assert not owner.is_alive()
    assert len(results) == 2 and all(isinstance(item, RegistryShutdownError) for item in results)
    assert len(cleaned) == 1


def test_test_override_disabled_by_default_and_nested_override_rejected() -> None:
    production = make_registry()
    freeze_with(production, make_descriptor())
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        with production.override_for_test("alpha_agent", make_descriptor(factory=lambda _c: "test")):
            pass
    assert caught.value.reason_code == "test_overrides_disabled"

    registry = make_registry(allow_overrides=True)
    original = make_descriptor()
    replacement = replace(original, factory=lambda _context: "test")
    freeze_with(registry, original)
    with registry.override_for_test("alpha_agent", replacement):
        with pytest.raises(InvalidAgentDescriptorError) as nested:
            with registry.override_for_test("alpha_agent", replacement):
                pass
        assert nested.value.reason_code == "nested_override"


def test_test_override_swaps_indexes_cleans_instances_and_restores() -> None:
    cleaned: list[object] = []
    registry = make_registry(allow_overrides=True)
    original = make_descriptor(aliases=("OriginalAlias",))
    replacement = replace(
        original,
        supported_intents=("temporary",),
        supported_capabilities=("temporary.run",),
        legacy_aliases=("TemporaryAlias",),
        factory=lambda _context: "temporary-handler",
        cleanup_hook=cleaned.append,
    )
    freeze_with(registry, original)
    with registry.override_for_test("OriginalAlias", replacement):
        assert registry.descriptor("OriginalAlias") is None
        assert registry.descriptor("TemporaryAlias") is replacement
        assert registry.resolve_route(intent="temporary").descriptor is replacement
        result = registry.resolve_handler(
            "TemporaryAlias", factory_context=AgentFactoryContext()
        )
        assert result.handler == "temporary-handler"
    assert cleaned == ["temporary-handler"]
    assert registry.descriptor("OriginalAlias") is original
    assert registry.descriptor("TemporaryAlias") is None
    assert registry.resolve_route(intent="alpha").descriptor is original
    assert registry.shutdown() == ()


def test_override_rejects_route_with_live_instance() -> None:
    registry = make_registry(allow_overrides=True)
    original = make_descriptor()
    freeze_with(registry, original)
    registry.resolve_handler("alpha_agent", factory_context=AgentFactoryContext())
    with pytest.raises(InvalidAgentDescriptorError) as caught:
        with registry.override_for_test("alpha_agent", replace(original, factory=lambda _c: object())):
            pass
    assert caught.value.reason_code == "override_route_has_live_instances"


