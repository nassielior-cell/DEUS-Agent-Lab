# SPDX-License-Identifier: MPL-2.0
"""Offline fixtures. No host settings, executor, sensors or product authority."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from types import SimpleNamespace


class Settings:
    """The scheduler stores this opaque value without reading any settings."""


class MemoryLogger:
    """Only the lifecycle of a disabled log sink is under test."""

    def __init__(self, _disabled_config):
        self.is_closed = False

    def log_event(self, *args, **kwargs):
        if self.is_closed:
            raise RuntimeError("lab logger closed")

    def close(self):
        self.is_closed = True


@dataclass(frozen=True)
class ResourceControlAuthorityBinding:
    name: str


@dataclass(frozen=True)
class _Preview:
    token_id: str

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class _Decision:
    admission_outcome: str

    def to_dict(self):
        return asdict(self)


class ResourceControlPlane:
    """Single-session, scheduler-only preview. Handles cannot authorize anything."""

    authority_id = "offline-fixture"

    def __init__(self, outcome="ADMIT"):
        if outcome not in {"ADMIT", "QUEUE", "REJECT", "CANCEL", "REDUCE"}:
            raise ValueError("unknown preview outcome")
        self._outcome = outcome
        self._binding = ResourceControlAuthorityBinding("scheduler")
        self._count = 0
        self._pending = set()
        self.closed = False

    def create_authority_binding(self, name):
        if self.closed or name != self._binding.name:
            raise ValueError("preview unavailable")
        return self._binding

    def authorize_step(self, step, *, authority_binding):
        if self.closed or authority_binding is not self._binding:
            raise ValueError("invalid preview binding")
        preview = None
        if self._outcome in {"ADMIT", "REDUCE"}:
            self._count += 1
            preview = _Preview(f"simulation-{self._count}")
            self._pending.add(preview.token_id)
        return SimpleNamespace(
            decision=_Decision(self._outcome),
            runtime_context={"simulation": True},
            workload_profile={},
            resource_budget={},
            token=preview,
        )

    def revoke_token(self, token_id, *, reason):
        self._pending.remove(token_id)

    def close(self):
        self._pending.clear()
        self.closed = True


class _NoDispatch:
    """Exercise the rejection branch. Admitted execution is outside this lab."""

    def execute_scheduled_step(self, step, *, admission_decision, **unused):
        from agents.scheduler_agent import SchedulerAgent

        if admission_decision.decision.value in SchedulerAgent.ADMITTED:
            raise RuntimeError("dispatch disabled")
        return {"status": "not_admitted"}


class PreviewRuntime:
    def __init__(self, settings, outcome):
        from agents.scheduler_agent import SchedulerAgent

        self.control = ResourceControlPlane(outcome)
        self.scheduler = SchedulerAgent(settings)
        self.scheduler.bind_resource_control(self.control)
        self.executor = _NoDispatch()

    def close(self):
        self.control.close()
        return self.control.closed

    def __enter__(self):
        return self

    def __exit__(self, *exception_info):
        self.close()


def authorized_test_runtime(settings, *, outcome="ADMIT"):
    """Compatibility with the inherited test fixture's call signature."""
    return PreviewRuntime(settings, outcome)
