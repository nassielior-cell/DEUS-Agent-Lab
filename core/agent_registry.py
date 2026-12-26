# SPDX-License-Identifier: MPL-2.0
"""Trusted lazy registry for immutable agent descriptors.

The registry owns catalog identity, availability evaluation, lazy construction,
scope caches, and cleanup.  It deliberately has no authority to classify input,
route policy decisions, invoke handlers, coordinate workflows, or import agents.

Locking policy: ``_lock`` protects every mutable registry map and flag, but is
never held while a factory, hardware hook, dependency probe, or cleanup hook is
called.  A condition per construction key serializes a construction wave.  The
thread-local stack detects same-thread dependency cycles without preventing one
factory from resolving a different route.

Initialization timeouts are cooperative and synchronous.  A factory is called
on its caller's thread and elapsed time is checked when it returns.  This cannot
return early from a blocked factory, but it also creates no killable or abandoned
worker thread.  A late returned handler is cleaned and is never cached.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from threading import Condition, RLock, get_ident, local
from time import monotonic
from types import MappingProxyType
from typing import TypeAlias

from core.agent_registry_contract import (
    AgentAvailability,
    AgentConstructionCycleError,
    AgentConstructionError,
    AgentDescriptor,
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
    UnknownAgentRouteError,
)


_ROUTE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_INTENT_RE = _ROUTE_RE
_CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_MODULE_RE = re.compile(
    r"^[a-z][a-z0-9_]*(?:[.-][a-z0-9][a-z0-9_-]*)*$"
)
_IDENTIFIER_LIMIT = 128

DependencyProbe: TypeAlias = Callable[[str], bool] | Mapping[str, bool]
Clock: TypeAlias = Callable[[], datetime]
MonotonicClock: TypeAlias = Callable[[], float]
_ConstructionKey: TypeAlias = tuple[AgentLifetime, str | None, str]


@dataclass(frozen=True, slots=True)
class _Record:
    key: _ConstructionKey
    descriptor: AgentDescriptor
    handler: object
    sequence: int
    scope_epoch: int


@dataclass(slots=True)
class _InFlight:
    condition: Condition
    owner_thread_id: int
    done: bool = False
    failure: AgentRegistryError | None = None
    waiters: int = 0


class AgentRegistry:
    """Store trusted descriptors and own their lazily created lifetimes.

    Runtime facts are injected by the composition root.  They are evaluated
    only against descriptor metadata; this class does not implement commercial
    policy, import optional backends, or accept user-controlled import paths.

    Failed construction is not cached.  The constructing caller and concurrent
    waiters in that construction wave receive the same safe typed failure.  A
    later explicit call may make one fresh attempt; the registry performs no
    automatic retry loop.
    """

    def __init__(
        self,
        *,
        edition_id: str,
        enabled_modules: Iterable[str],
        dependency_probe: DependencyProbe | None = None,
        hardware_profile: object | None = None,
        allow_test_overrides: bool = False,
        clock: Clock | None = None,
        monotonic_clock: MonotonicClock | None = None,
    ) -> None:
        self._edition_id = _module_identifier("edition_id", edition_id)
        self._enabled_modules = frozenset(
            _module_identifier("enabled_module", value)
            for value in enabled_modules
        )
        if dependency_probe is not None and not (
            callable(dependency_probe) or isinstance(dependency_probe, Mapping)
        ):
            raise TypeError("dependency_probe must be callable, a mapping, or None")
        if not isinstance(allow_test_overrides, bool):
            raise TypeError("allow_test_overrides must be a bool")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable")
        if monotonic_clock is not None and not callable(monotonic_clock):
            raise TypeError("monotonic_clock must be callable")

        self._dependency_probe = dependency_probe
        self._hardware_profile = hardware_profile
        self._allow_test_overrides = allow_test_overrides
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic_clock = monotonic_clock or monotonic

        self._lock = RLock()
        self._state_changed = Condition(self._lock)
        self._thread_state = local()
        self._descriptors: dict[str, AgentDescriptor] = {}
        self._route_index: Mapping[str, AgentDescriptor] = MappingProxyType({})
        self._alias_index: Mapping[str, AgentDescriptor] = MappingProxyType({})
        self._intent_index: Mapping[str, AgentDescriptor] = MappingProxyType({})
        self._capability_index: Mapping[str, AgentDescriptor] = MappingProxyType({})
        self._records: dict[_ConstructionKey, _Record] = {}
        self._inflight: dict[_ConstructionKey, _InFlight] = {}
        self._scope_epochs: dict[tuple[AgentLifetime, str], int] = {}
        self._active_resolutions: dict[str, int] = {}
        self._closing_routes: set[str] = set()
        self._construction_sequence = 0
        self._frozen = False
        self._shutdown = False
        self._freeze_report: AgentRegistryValidationReport | None = None
        self._shutdown_outcomes: tuple[CleanupOutcome, ...] | None = None
        self._override_active = False

    def register(self, descriptor: AgentDescriptor) -> None:
        """Atomically register one trusted descriptor before freeze."""

        with self._lock:
            self._ensure_not_shutdown()
            if self._frozen:
                raise RegistryFrozenError(reason_code="registration_after_freeze")
            if not isinstance(descriptor, AgentDescriptor):
                raise InvalidAgentDescriptorError(
                    reason_code="descriptor_type_invalid"
                )
            candidate = tuple(self._descriptors.values()) + (descriptor,)
            self._validate_catalog(candidate)
            self._descriptors[descriptor.route_key] = descriptor

    def freeze(self) -> AgentRegistryValidationReport:
        """Freeze registration, build immutable indexes, and return a snapshot."""

        with self._lock:
            self._ensure_not_shutdown()
            if self._freeze_report is not None:
                return self._freeze_report
            ordered = self._ordered_descriptors_locked()
            self._validate_catalog(ordered)
            self._install_indexes_locked(ordered)
            timestamp = self._safe_timestamp(self._clock())
            report = AgentRegistryValidationReport(
                valid=True,
                fatal_errors=(),
                warnings=(),
                information=(),
                descriptor_count=len(ordered),
                route_keys=tuple(item.route_key for item in ordered),
                checked_at=timestamp,
                edition_id=self._edition_id,
                enabled_modules=tuple(sorted(self._enabled_modules)),
            )
            self._freeze_report = report
            self._frozen = True
            return report

    def descriptor(self, route_key_or_alias: str) -> AgentDescriptor | None:
        """Return immutable metadata without constructing a handler."""

        if not _valid_lookup_key(route_key_or_alias):
            return None
        with self._lock:
            if self._frozen:
                return self._route_index.get(
                    route_key_or_alias
                ) or self._alias_index.get(route_key_or_alias)
            direct = self._descriptors.get(route_key_or_alias)
            if direct is not None:
                return direct
            return next(
                (
                    item
                    for item in self._descriptors.values()
                    if route_key_or_alias in item.legacy_aliases
                ),
                None,
            )

    def list_descriptors(
        self, include_manual: bool = True
    ) -> tuple[AgentDescriptor, ...]:
        """List descriptors in deterministic registration order."""

        if not isinstance(include_manual, bool):
            raise TypeError("include_manual must be a bool")
        with self._lock:
            ordered = self._ordered_descriptors_locked()
            if include_manual:
                return ordered
            return tuple(
                item
                for item in ordered
                if item.lifetime != AgentLifetime.MANUAL_MODE_ONLY
                and not item.manual_only
            )

    def discover_tool_page(self, *, permission_filter, relevant_capabilities: tuple[str, ...] = (),
            offset: int = 0, page_size: int = 8, expected_catalog_sha256: str = "",
            permission_reference: str = "") -> dict:
        """Progressive metadata only, filtered by a trusted owner's observation.

        No factory/handler is invoked. Relevance orders the catalog without
        hiding later permitted tools. A changed policy/availability/catalog
        invalidates the caller's cursor rather than skipping/duplicating tools.
        The observation cannot replace permission at an actual effect boundary.
        """
        import hashlib, json
        if not callable(permission_filter):
            raise TypeError("owned_tool_permission_filter_required")
        if (type(relevant_capabilities) is not tuple or len(relevant_capabilities) > 64
                or any(type(c) is not str or not _CAPABILITY_RE.fullmatch(c) for c in relevant_capabilities)
                or type(offset) is not int or not 0 <= offset <= 4096
                or type(page_size) is not int or not 1 <= page_size <= 16
                or type(permission_reference) is not str or len(permission_reference) > 256
                or type(expected_catalog_sha256) is not str or (expected_catalog_sha256 and
                    (len(expected_catalog_sha256) != 64 or any(c not in "0123456789abcdef" for c in expected_catalog_sha256)))):
            raise ValueError("tool_discovery_request_invalid")
        with self._lock:
            self._ensure_resolvable_locked()
            descriptors = self.list_descriptors(include_manual=False)
        if len(descriptors) > 256:
            raise ValueError("tool_discovery_catalog_bound")
        entries = []
        for descriptor in descriptors:
            for capability in descriptor.supported_capabilities:
                try:
                    allowed = permission_filter(descriptor, capability)
                except Exception as error:
                    raise ValueError("tool_discovery_permission_observation_failed") from error
                if type(allowed) is not bool:
                    raise TypeError("tool_discovery_permission_observation_unknown")
                if not allowed:
                    continue
                resolution = self.resolve_route(capability=capability)
                if resolution.availability is not AgentAvailability.AVAILABLE:
                    continue
                entries.append({"route_key": descriptor.route_key, "capability": capability,
                    "display_name": descriptor.display_name, "effect_permission_granted": False})
        relevant = frozenset(relevant_capabilities)
        entries.sort(key=lambda item: (item["capability"] not in relevant, item["capability"], item["route_key"]))
        digest = hashlib.sha256(json.dumps({"entries": entries, "permission_reference": permission_reference},
            sort_keys=True, separators=(",", ":"),
            ensure_ascii=False).encode("utf-8")).hexdigest()
        if expected_catalog_sha256 and expected_catalog_sha256 != digest:
            raise ValueError("tool_discovery_cursor_not_current")
        if offset > len(entries):
            raise ValueError("tool_discovery_offset_invalid")
        with self._lock:
            self._ensure_resolvable_locked()
            if self.list_descriptors(include_manual=False) != descriptors:
                raise ValueError("tool_discovery_catalog_changed")
        end = min(offset + page_size, len(entries))
        return {"entries": entries[offset:end], "catalog_sha256": digest, "offset": offset,
            "permission_reference": permission_reference,
            "next_offset": end if end < len(entries) else None, "permitted_tool_count": len(entries),
            "discovery_scope": "OWNER_FILTERED_METADATA_ONLY_RECHECK_EFFECT_PERMISSION",
            "handler_construction_count": 0, "effect_authority": False, "permission_authority": False}

    def resolve_route(
        self,
        *,
        intent: str | None = None,
        capability: str | None = None,
        manual: bool = False,
    ) -> AgentResolution:
        """Resolve metadata only; unknown metadata raises UnknownAgentRouteError."""

        if not isinstance(manual, bool):
            raise TypeError("manual must be a bool")
        normalized_intent = _normalize_optional_query(intent, _INTENT_RE)
        normalized_capability = _normalize_optional_query(
            capability, _CAPABILITY_RE
        )
        if normalized_intent is None and normalized_capability is None:
            raise UnknownAgentRouteError(reason_code="route_metadata_missing")

        with self._lock:
            self._ensure_resolvable_locked()
            by_intent = (
                None
                if normalized_intent is None
                else self._intent_index.get(normalized_intent)
            )
            by_capability = (
                None
                if normalized_capability is None
                else self._capability_index.get(normalized_capability)
            )
            if normalized_intent is not None and by_intent is None:
                raise UnknownAgentRouteError(reason_code="unknown_intent")
            if normalized_capability is not None and by_capability is None:
                raise UnknownAgentRouteError(reason_code="unknown_capability")
            if by_intent is not None and by_capability is not None and by_intent is not by_capability:
                raise UnknownAgentRouteError(reason_code="route_metadata_mismatch")
            selected = by_intent or by_capability
            if selected is None:
                raise UnknownAgentRouteError(reason_code="unknown_route_metadata")
            if selected.route_key in self._closing_routes:
                raise AgentUnavailableError(
                    route_key=selected.route_key,
                    reason_code="test_override_closing",
                )
            self._begin_resolution_locked(selected.route_key)

        try:
            if (
                selected.lifetime == AgentLifetime.MANUAL_MODE_ONLY
                or selected.manual_only
            ) and not manual:
                raise AgentUnavailableError(
                    route_key=selected.route_key,
                    reason_code="manual_mode_required",
                )
            availability, reason_code, reason = self._availability(selected)
            with self._lock:
                self._ensure_not_shutdown()
            return self._resolution(
                selected,
                intent=normalized_intent,
                capability=normalized_capability,
                availability=availability,
                reason_code=reason_code,
                reason=reason,
            )
        finally:
            with self._lock:
                self._end_resolution_locked(selected.route_key)

    def resolve_handler(
        self,
        route_key: str,
        *,
        factory_context: AgentFactoryContext,
        manual: bool = False,
    ) -> AgentResolution:
        """Resolve and lazily construct a handler for its declared scope."""

        if not isinstance(factory_context, AgentFactoryContext):
            raise InvalidAgentScopeError(reason_code="factory_context_invalid")
        if not isinstance(manual, bool):
            raise TypeError("manual must be a bool")
        with self._lock:
            self._ensure_resolvable_locked()
            selected = self._lookup_locked(route_key)
            if selected is None:
                raise UnknownAgentRouteError(reason_code="unknown_route")
            if selected.route_key in self._closing_routes:
                raise AgentUnavailableError(
                    route_key=selected.route_key,
                    reason_code="test_override_closing",
                )
            if (
                selected.lifetime == AgentLifetime.MANUAL_MODE_ONLY
                or selected.manual_only
            ) and not manual:
                raise AgentUnavailableError(
                    route_key=selected.route_key,
                    reason_code="manual_mode_required",
                )
            scope_id = self._scope_id(selected, factory_context, manual)
            key = (selected.lifetime, scope_id, selected.route_key)
            scope_epoch = self._scope_epoch_locked(selected.lifetime, scope_id)
            self._begin_resolution_locked(selected.route_key)

        try:
            availability, reason_code, reason = self._availability(selected)
            with self._lock:
                self._ensure_not_shutdown()
            if availability != AgentAvailability.AVAILABLE:
                return self._resolution(
                    selected,
                    availability=availability,
                    reason_code=reason_code,
                    reason=reason,
                    scope_id=scope_id,
                )
            return self._resolve_live(
                selected,
                key,
                scope_id,
                scope_epoch,
                factory_context,
            )
        finally:
            with self._lock:
                self._end_resolution_locked(selected.route_key)

    def release_request(self, request_id: str) -> tuple[CleanupOutcome, ...]:
        """Release per-request and manual handlers owned by ``request_id``."""

        scope_id = _scope_identifier("request_id", request_id)
        return self._release_scopes(
            scope_id,
            (AgentLifetime.PER_REQUEST, AgentLifetime.MANUAL_MODE_ONLY),
        )

    def release_workflow(self, workflow_id: str) -> tuple[CleanupOutcome, ...]:
        """Release all handlers owned by one workflow."""

        scope_id = _scope_identifier("workflow_id", workflow_id)
        return self._release_scopes(scope_id, (AgentLifetime.PER_WORKFLOW,))

    def release_manual(self, request_id: str) -> tuple[CleanupOutcome, ...]:
        """Explicitly release a manual-mode request scope."""

        scope_id = _scope_identifier("request_id", request_id)
        return self._release_scopes(scope_id, (AgentLifetime.MANUAL_MODE_ONLY,))

    def shutdown(self) -> tuple[CleanupOutcome, ...]:
        """Stop new work and clean all cached handlers in reverse order."""

        with self._lock:
            if self._shutdown_outcomes is not None:
                return self._shutdown_outcomes
            self._shutdown = True
            records = tuple(
                sorted(
                    self._records.values(),
                    key=lambda item: item.sequence,
                    reverse=True,
                )
            )
            self._records.clear()
            for marker in self._inflight.values():
                marker.condition.notify_all()
            self._state_changed.notify_all()

        outcomes = self._cleanup_records(records)
        with self._lock:
            if self._shutdown_outcomes is None:
                self._shutdown_outcomes = outcomes
            return self._shutdown_outcomes

    @contextmanager
    def override_for_test(
        self, route_key: str, descriptor: AgentDescriptor
    ) -> Iterator[None]:
        """Temporarily replace one descriptor under an injected test policy.

        Nested overrides are deliberately rejected.  The replacement must keep
        the canonical route key, but may change aliases, intents, capabilities,
        factory, and lifetime.  Test-created instances are cleaned before the
        original indexes are restored.
        """

        with self._lock:
            self._ensure_not_shutdown()
            if not self._allow_test_overrides:
                raise InvalidAgentDescriptorError(
                    reason_code="test_overrides_disabled"
                )
            if self._override_active:
                raise InvalidAgentDescriptorError(reason_code="nested_override")
            if not isinstance(descriptor, AgentDescriptor):
                raise InvalidAgentDescriptorError(
                    reason_code="descriptor_type_invalid"
                )
            original = self._lookup_locked(route_key)
            if original is None:
                raise UnknownAgentRouteError(reason_code="unknown_override_route")
            if descriptor.route_key != original.route_key:
                raise InvalidAgentDescriptorError(
                    route_key=original.route_key,
                    reason_code="override_route_mismatch",
                )
            if self._active_resolutions.get(original.route_key, 0) or any(
                key[2] == original.route_key for key in self._inflight
            ):
                raise InvalidAgentDescriptorError(
                    route_key=original.route_key,
                    reason_code="override_route_active",
                )
            if any(key[2] == original.route_key for key in self._records):
                raise InvalidAgentDescriptorError(
                    route_key=original.route_key,
                    reason_code="override_route_has_live_instances",
                )
            replacement_catalog = tuple(
                descriptor if item.route_key == original.route_key else item
                for item in self._descriptors.values()
            )
            self._validate_catalog(replacement_catalog)
            self._descriptors[original.route_key] = descriptor
            if self._frozen:
                self._install_indexes_locked(self._ordered_descriptors_locked())
            self._override_active = True

        try:
            yield
        finally:
            with self._lock:
                self._closing_routes.add(original.route_key)
                while self._active_resolutions.get(original.route_key, 0):
                    self._state_changed.wait()
                records = tuple(
                    sorted(
                        (
                            record
                            for key, record in self._records.items()
                            if key[2] == original.route_key
                        ),
                        key=lambda item: item.sequence,
                        reverse=True,
                    )
                )
                for record in records:
                    self._records.pop(record.key, None)

            self._cleanup_records(records)
            with self._lock:
                self._descriptors[original.route_key] = original
                if self._frozen:
                    self._install_indexes_locked(
                        self._ordered_descriptors_locked()
                    )
                self._closing_routes.discard(original.route_key)
                self._override_active = False
                self._state_changed.notify_all()

    def _resolve_live(
        self,
        descriptor: AgentDescriptor,
        key: _ConstructionKey,
        scope_id: str | None,
        scope_epoch: int,
        factory_context: AgentFactoryContext,
    ) -> AgentResolution:
        with self._lock:
            self._ensure_not_shutdown()
            existing = self._records.get(key)
            if existing is not None:
                return self._resolution(
                    descriptor,
                    handler=existing.handler,
                    created=False,
                    scope_id=scope_id,
                )
            marker = self._inflight.get(key)
            if marker is not None:
                if marker.owner_thread_id == get_ident() and key in self._stack():
                    raise AgentConstructionCycleError(
                        route_key=descriptor.route_key,
                        availability=AgentAvailability.CONSTRUCTION_FAILED,
                        reason_code="construction_cycle",
                    )
                return self._wait_for_construction(
                    descriptor, key, scope_id, marker
                )
            marker = _InFlight(Condition(self._lock), get_ident())
            self._inflight[key] = marker
            self._stack().append(key)

        handler: object | None = None
        failure: AgentRegistryError | None = None
        started = self._monotonic_clock()
        try:
            handler = descriptor.factory(factory_context)
            elapsed = self._monotonic_clock() - started
            if descriptor.initialization_timeout_seconds is not None and (
                elapsed > descriptor.initialization_timeout_seconds
            ):
                failure = AgentInitializationTimeoutError(
                    route_key=descriptor.route_key,
                    availability=AgentAvailability.INITIALIZATION_TIMEOUT,
                    reason_code="initialization_timeout",
                )
            elif handler is None:
                failure = AgentConstructionError(
                    route_key=descriptor.route_key,
                    availability=AgentAvailability.CONSTRUCTION_FAILED,
                    reason_code="factory_returned_none",
                )
        except AgentConstructionCycleError as exc:
            failure = exc
        except Exception:
            failure = AgentConstructionError(
                route_key=descriptor.route_key,
                availability=AgentAvailability.CONSTRUCTION_FAILED,
                reason_code="factory_raised",
            )
        finally:
            stack = self._stack()
            if stack and stack[-1] == key:
                stack.pop()

        cleanup_late = False
        with self._lock:
            if self._shutdown:
                failure = RegistryShutdownError(
                    route_key=descriptor.route_key,
                    reason_code="registry_shut_down",
                )
                cleanup_late = handler is not None
            elif self._scope_epoch_locked(descriptor.lifetime, scope_id) != scope_epoch:
                failure = InvalidAgentScopeError(
                    route_key=descriptor.route_key,
                    reason_code="scope_released_during_construction",
                )
                cleanup_late = handler is not None
            elif failure is None and handler is not None:
                self._construction_sequence += 1
                self._records[key] = _Record(
                    key,
                    descriptor,
                    handler,
                    self._construction_sequence,
                    scope_epoch,
                )
            marker.done = True
            marker.failure = failure
            marker.condition.notify_all()
            if marker.waiters == 0:
                self._inflight.pop(key, None)

        if handler is not None and (
            cleanup_late
            or isinstance(failure, AgentInitializationTimeoutError)
        ):
            self._cleanup_one(
                _Record(key, descriptor, handler, -1, scope_epoch)
            )
        if failure is not None:
            raise failure
        assert handler is not None
        return self._resolution(
            descriptor,
            handler=handler,
            created=True,
            scope_id=scope_id,
        )

    def _wait_for_construction(
        self,
        descriptor: AgentDescriptor,
        key: _ConstructionKey,
        scope_id: str | None,
        marker: _InFlight,
    ) -> AgentResolution:
        marker.waiters += 1
        self._state_changed.notify_all()
        try:
            while not marker.done and not self._shutdown:
                marker.condition.wait()
            if self._shutdown:
                raise RegistryShutdownError(
                    route_key=descriptor.route_key,
                    reason_code="registry_shut_down",
                )
            if marker.failure is not None:
                raise marker.failure
            record = self._records.get(key)
            if record is None:
                raise AgentConstructionError(
                    route_key=descriptor.route_key,
                    availability=AgentAvailability.CONSTRUCTION_FAILED,
                    reason_code="construction_result_missing",
                )
            return self._resolution(
                descriptor,
                handler=record.handler,
                created=False,
                scope_id=scope_id,
            )
        finally:
            marker.waiters -= 1
            self._state_changed.notify_all()
            if marker.done and marker.waiters == 0:
                self._inflight.pop(key, None)

    def _availability(
        self, descriptor: AgentDescriptor
    ) -> tuple[AgentAvailability, str, str]:
        if descriptor.module_id not in self._enabled_modules:
            return (
                AgentAvailability.DISABLED_BY_MODULE,
                "disabled_by_module",
                "The agent module is disabled.",
            )
        if (
            descriptor.eligible_editions is not None
            and self._edition_id not in descriptor.eligible_editions
        ):
            return (
                AgentAvailability.DISABLED_BY_EDITION,
                "disabled_by_edition",
                "The agent is unavailable in this edition.",
            )
        for dependency in descriptor.optional_dependencies:
            try:
                available = self._probe_dependency(dependency)
            except Exception:
                available = False
            if available is not True:
                return (
                    AgentAvailability.MISSING_DEPENDENCY,
                    "missing_dependency",
                    "An optional dependency is unavailable.",
                )
        if descriptor.hardware_eligibility is not None:
            try:
                result = descriptor.hardware_eligibility(self._hardware_profile)
                eligible = (
                    isinstance(result, tuple)
                    and len(result) == 2
                    and isinstance(result[0], bool)
                    and isinstance(result[1], str)
                    and result[0]
                )
            except Exception:
                eligible = False
            if not eligible:
                return (
                    AgentAvailability.UNSUPPORTED_HARDWARE,
                    "unsupported_hardware",
                    "The supplied hardware profile is not eligible.",
                )
        return (
            AgentAvailability.AVAILABLE,
            "resolved",
            "The agent route is available.",
        )

    def _probe_dependency(self, dependency: str) -> bool:
        probe = self._dependency_probe
        if probe is None:
            return True
        if isinstance(probe, Mapping):
            return probe.get(dependency, False) is True
        return probe(dependency) is True

    def _release_scopes(
        self,
        scope_id: str,
        lifetimes: tuple[AgentLifetime, ...],
    ) -> tuple[CleanupOutcome, ...]:
        with self._lock:
            if self._shutdown:
                return ()
            for lifetime in lifetimes:
                epoch_key = (lifetime, scope_id)
                self._scope_epochs[epoch_key] = self._scope_epochs.get(epoch_key, 0) + 1
            records = tuple(
                sorted(
                    (
                        record
                        for key, record in self._records.items()
                        if key[0] in lifetimes and key[1] == scope_id
                    ),
                    key=lambda item: item.sequence,
                    reverse=True,
                )
            )
            for record in records:
                self._records.pop(record.key, None)
        return self._cleanup_records(records)

    def _cleanup_records(
        self, records: tuple[_Record, ...]
    ) -> tuple[CleanupOutcome, ...]:
        return tuple(self._cleanup_one(record) for record in records)

    @staticmethod
    def _cleanup_one(record: _Record) -> CleanupOutcome:
        hook = record.descriptor.cleanup_hook
        if hook is None:
            return CleanupOutcome(
                record.descriptor.route_key,
                record.key[1],
                True,
                "no_cleanup_hook",
                "No cleanup hook was declared.",
            )
        try:
            hook(record.handler)
        except Exception:
            return CleanupOutcome(
                record.descriptor.route_key,
                record.key[1],
                False,
                "cleanup_failed",
                "The cleanup hook failed.",
            )
        return CleanupOutcome(
            record.descriptor.route_key,
            record.key[1],
            True,
            "cleaned",
            "The handler was cleaned.",
        )

    def _scope_id(
        self,
        descriptor: AgentDescriptor,
        context: AgentFactoryContext,
        manual: bool,
    ) -> str | None:
        lifetime = descriptor.lifetime
        if lifetime == AgentLifetime.SINGLETON:
            return None
        if lifetime == AgentLifetime.PER_REQUEST:
            if context.request_id is None:
                raise InvalidAgentScopeError(
                    route_key=descriptor.route_key,
                    reason_code="request_id_required",
                )
            return context.request_id
        if lifetime == AgentLifetime.PER_WORKFLOW:
            if context.workflow_id is None:
                raise InvalidAgentScopeError(
                    route_key=descriptor.route_key,
                    reason_code="workflow_id_required",
                )
            return context.workflow_id
        if not manual or not context.manual_mode:
            raise AgentUnavailableError(
                route_key=descriptor.route_key,
                reason_code="manual_mode_required",
            )
        if context.request_id is None:
            raise InvalidAgentScopeError(
                route_key=descriptor.route_key,
                reason_code="manual_request_id_required",
            )
        return context.request_id

    def _resolution(
        self,
        descriptor: AgentDescriptor,
        *,
        intent: str | None = None,
        capability: str | None = None,
        availability: AgentAvailability = AgentAvailability.AVAILABLE,
        reason_code: str = "resolved",
        reason: str = "The agent route is available.",
        handler: object | None = None,
        created: bool = False,
        scope_id: str | None = None,
    ) -> AgentResolution:
        return AgentResolution(
            route_key=descriptor.route_key,
            display_name=descriptor.display_name,
            intent=intent,
            capability=capability,
            availability=availability,
            reason_code=reason_code,
            reason=reason,
            descriptor=descriptor,
            handler=handler,
            created=created,
            lifetime=descriptor.lifetime,
            scope_id=scope_id,
        )

    def _lookup_locked(self, route_key: object) -> AgentDescriptor | None:
        if not _valid_lookup_key(route_key):
            return None
        if self._frozen:
            return self._route_index.get(route_key) or self._alias_index.get(route_key)
        direct = self._descriptors.get(route_key)
        if direct is not None:
            return direct
        return next(
            (
                item
                for item in self._descriptors.values()
                if route_key in item.legacy_aliases
            ),
            None,
        )

    def _ordered_descriptors_locked(self) -> tuple[AgentDescriptor, ...]:
        return tuple(
            sorted(
                self._descriptors.values(),
                key=lambda item: (item.registration_order, item.route_key),
            )
        )

    def _install_indexes_locked(
        self, descriptors: tuple[AgentDescriptor, ...]
    ) -> None:
        self._route_index = MappingProxyType(
            {item.route_key: item for item in descriptors}
        )
        self._alias_index = MappingProxyType(
            {
                alias: item
                for item in descriptors
                for alias in item.legacy_aliases
            }
        )
        self._intent_index = MappingProxyType(
            {
                intent: item
                for item in descriptors
                for intent in item.supported_intents
            }
        )
        self._capability_index = MappingProxyType(
            {
                capability: item
                for item in descriptors
                for capability in item.supported_capabilities
            }
        )

    @staticmethod
    def _validate_catalog(descriptors: tuple[AgentDescriptor, ...]) -> None:
        routes: dict[str, AgentDescriptor] = {}
        displays: dict[str, AgentDescriptor] = {}
        orders: dict[int, AgentDescriptor] = {}
        aliases: dict[str, AgentDescriptor] = {}
        intents: dict[str, AgentDescriptor] = {}
        capabilities: dict[str, AgentDescriptor] = {}
        for descriptor in descriptors:
            if not isinstance(descriptor, AgentDescriptor):
                raise InvalidAgentDescriptorError(
                    reason_code="descriptor_type_invalid"
                )
            checks: tuple[
                tuple[object, dict[object, AgentDescriptor], str], ...
            ] = (
                (descriptor.route_key, routes, "duplicate_route_key"),
                (descriptor.display_name, displays, "duplicate_display_name"),
                (
                    descriptor.registration_order,
                    orders,
                    "duplicate_registration_order",
                ),
            )
            for value, index, reason_code in checks:
                if value in index:
                    raise DuplicateAgentRegistrationError(
                        route_key=descriptor.route_key,
                        reason_code=reason_code,
                    )
                index[value] = descriptor
            for intent in descriptor.supported_intents:
                if intent in intents:
                    raise DuplicateAgentRegistrationError(
                        route_key=descriptor.route_key,
                        reason_code="conflicting_supported_intent",
                    )
                intents[intent] = descriptor
            for capability in descriptor.supported_capabilities:
                if capability in capabilities:
                    raise DuplicateAgentRegistrationError(
                        route_key=descriptor.route_key,
                        reason_code="conflicting_supported_capability",
                    )
                capabilities[capability] = descriptor
            for alias in descriptor.legacy_aliases:
                if alias in aliases:
                    raise DuplicateAgentRegistrationError(
                        route_key=descriptor.route_key,
                        reason_code="duplicate_alias",
                    )
                aliases[alias] = descriptor
            if descriptor.runtime_key is not None:
                runtime_owner = next(
                    (
                        item
                        for item in descriptors
                        if item is not descriptor
                        and item.runtime_key == descriptor.runtime_key
                    ),
                    None,
                )
                if runtime_owner is not None:
                    raise DuplicateAgentRegistrationError(
                        route_key=descriptor.route_key,
                        reason_code="duplicate_runtime_key",
                    )

        for alias, owner in aliases.items():
            route_owner = routes.get(alias)
            if route_owner is not None and route_owner is not owner:
                raise DuplicateAgentRegistrationError(
                    route_key=owner.route_key,
                    reason_code="alias_conflicts_with_route_key",
                )
            display_owner = displays.get(alias)
            if display_owner is not None and display_owner is not owner:
                raise DuplicateAgentRegistrationError(
                    route_key=owner.route_key,
                    reason_code="alias_conflicts_with_display_name",
                )

    def _ensure_not_shutdown(self) -> None:
        if self._shutdown:
            raise RegistryShutdownError(reason_code="registry_shut_down")

    def _ensure_resolvable_locked(self) -> None:
        self._ensure_not_shutdown()
        if not self._frozen or self._freeze_report is None:
            raise RegistryNotFrozenError(reason_code="freeze_required")
        if not self._freeze_report.valid:
            raise RegistryNotFrozenError(reason_code="validation_required")

    def _begin_resolution_locked(self, route_key: str) -> None:
        self._active_resolutions[route_key] = (
            self._active_resolutions.get(route_key, 0) + 1
        )

    def _end_resolution_locked(self, route_key: str) -> None:
        count = self._active_resolutions.get(route_key, 0) - 1
        if count <= 0:
            self._active_resolutions.pop(route_key, None)
        else:
            self._active_resolutions[route_key] = count
        self._state_changed.notify_all()

    def _scope_epoch_locked(
        self, lifetime: AgentLifetime, scope_id: str | None
    ) -> int:
        if scope_id is None:
            return 0
        return self._scope_epochs.get((lifetime, scope_id), 0)

    def _stack(self) -> list[_ConstructionKey]:
        stack = getattr(self._thread_state, "construction_stack", None)
        if stack is None:
            stack = []
            self._thread_state.construction_stack = stack
        return stack

    @staticmethod
    def _safe_timestamp(value: datetime) -> str:
        if not isinstance(value, datetime):
            raise TypeError("clock must return datetime")
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()


def _module_identifier(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if len(value) > _IDENTIFIER_LIMIT or not _MODULE_RE.fullmatch(value):
        raise ValueError(f"{name} must be a normalized module identifier")
    return value


def _scope_identifier(name: str, value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > _IDENTIFIER_LIMIT
        or any(character.isspace() or ord(character) < 32 for character in value)
    ):
        raise InvalidAgentScopeError(reason_code=f"invalid_{name}")
    return value


def _valid_lookup_key(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and len(value) <= _IDENTIFIER_LIMIT
        and not any(ord(character) < 32 for character in value)
    )


def _normalize_optional_query(
    value: object | None, pattern: re.Pattern[str]
) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or len(value) > _IDENTIFIER_LIMIT
        or pattern.fullmatch(value) is None
    ):
        raise UnknownAgentRouteError(reason_code="malformed_route_metadata")
    return value


__all__ = ["AgentRegistry", "DependencyProbe"]
