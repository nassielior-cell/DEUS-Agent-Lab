# SPDX-License-Identifier: MPL-2.0
"""Two separate synthetic workload experiments. Run from the repository root."""
from __future__ import annotations

import json
from typing import Protocol

from core.agent_registry import AgentRegistry
from core.agent_registry_contract import AgentDescriptor, AgentFactoryContext, AgentLifetime
from core.continuous_conversation import ContinuousConversationController
from core.resource_budgeter import ResourceBudgeter
from core.runtime_state_analyzer import RuntimeStateAnalyzer, RuntimeStateThresholds
from lab_support import Settings, authorized_test_runtime
from tests.parallel_product_body_013_fixtures import (
    digest_for, make_derived_item, make_harness, make_request, make_source, register_goal_anchor,
)
from tests.test_adaptive_workload_e2e import (
    FakeClock, _foreground, _profile, _telemetry, run_adaptive_workload_scenario,
)


class SummaryProvider(Protocol):
    def summarize(self, history: tuple[str, ...]) -> str: ...


class CountOnly:
    """Deterministic provider double. Never echoes the input."""

    def summarize(self, history: tuple[str, ...]) -> str:
        return f"Simulated summary of {len(history)} turns"


class Summarizer:
    def __init__(self, provider: SummaryProvider):
        self.provider = provider

    def prepare(self, turns):
        source = make_source(content_hash=digest_for(json.dumps(turns)))
        harness = make_harness(sources=(source,))
        item, _ = register_goal_anchor(harness)
        summary = make_derived_item((item,), item_id="item.summary", lossy=True)
        harness.authority.create_derived_item(summary)
        request = make_request(requested_item_ids=(summary.context_item_id,))
        manifest, receipt = harness.authority.reconstruct(request)
        return {
            "provider": self.provider.summarize(turns),
            "reconstruction": receipt.completeness.value,
            "items": {row.context_item_id: row.supplemental for row in manifest.ordered_items},
            "authority_minted": receipt.authority_claims_minted,
        }


class Reviewer:
    def check(self, result):
        return (
            result["reconstruction"] == "COMPLETE"
            and result["items"] == {"item.goal": False, "item.summary": True}
            and not result["authority_minted"]
        )


def registry_for_preview():
    registry = AgentRegistry(edition_id="standard", enabled_modules=("module.preview",))
    for order, (name, factory) in enumerate((
        ("summarize", lambda _: Summarizer(CountOnly())),
        ("review", lambda _: Reviewer()),
    ), 1):
        registry.register(AgentDescriptor(
            route_key=name + "_agent", display_name=name.title(),
            supported_intents=(name,), supported_capabilities=(name + ".preview",),
            factory=factory, lifetime=AgentLifetime.SINGLETON,
            module_id="module.preview", registration_order=order,
        ))
    registry.freeze()
    return registry


def synthetic_turns(clock):
    conversation = ContinuousConversationController(clock=clock.monotonic, require_wake_word=True)
    try:
        conversation.process_utterance("A fictional workshop has two sessions.")
        request = conversation.process_utterance("Deus summarize the workshop")
        if not request["should_process"]:
            raise RuntimeError("synthetic wake word was missed")
        return conversation.consume_private_context() + (request["text"],)
    finally:
        conversation.shutdown()


def replay_queue():
    """Keep two workers occupied and change only simulated foreground pressure."""
    clock = FakeClock()
    history = synthetic_turns(clock)
    analyzer = RuntimeStateAnalyzer(RuntimeStateThresholds(
        state_persistence_seconds=0, pressure_persistence_seconds=0, critical_persistence_seconds=0
    ))
    steps = [
        {"step_id": "summarize", "status": "pending", "dependencies": []},
        {"step_id": "review", "status": "pending", "dependencies": ["summarize"]},
    ]
    rows = []
    registry = registry_for_preview()
    try:
        with authorized_test_runtime(Settings()) as runtime:
            for busy in (True, False, False):
                foreground = _foreground(clock, busy)
                telemetry = _telemetry(clock, cpu=65 if busy else 25, gpu=82 if busy else 20,
                                       vram=76 if busy else 20, workers=2)
                state = analyzer.analyze(_profile(), telemetry, foreground, timestamp=clock.now)
                budget = ResourceBudgeter().calculate(
                    _profile(), state, foreground_activity=foreground, timestamp=clock.now
                )
                preview = runtime.scheduler.schedule({
                    "steps": steps, "runtime_resource_budget": budget.to_dict(),
                    "current_concurrency": {"workers": 2},
                })
                selected = preview["next_step"]
                row = {
                    "state": state.primary_state.value, "occupied": 2,
                    "limit": budget.workers.max_concurrent,
                    "waiting": [s["step_id"] for s in preview["waiting_steps"]],
                    "postponed": [s["step_id"] for s in preview["postponed_steps"]],
                    "selected": selected["step_id"] if selected else None,
                }
                rows.append(row)
                # Only the two fixed, local data transformations can run here.
                if selected:
                    key = selected["step_id"]
                    handler = registry.resolve_handler(
                        key + "_agent", factory_context=AgentFactoryContext()
                    ).handler
                    if key == "summarize":
                        result = handler.prepare(history)
                        row["context"] = result
                        steps[0]["status"] = "completed"
                    elif key == "review":
                        row["review_passed"] = handler.check(result)
                        steps[1]["status"] = "completed"
                clock.advance(30)
    finally:
        registry.shutdown()
    return rows


def main():
    if not __debug__:
        raise SystemExit("Use normal Python mode. The inherited scenario relies on assertions.")
    scenario = run_adaptive_workload_scenario()
    print(json.dumps({
        "simulation": True, "scheduler_replay": replay_queue(),
        "separate_adaptive_scenario": {
            "phases": scenario.phases, "transitions": scenario.transitions,
            "state": scenario.details["runtime_state"],
            "admission": scenario.details["admission"]["decision"],
            "reason": scenario.details["admission"]["reason"],
            "modality": scenario.details["modality"],
            "recovery": scenario.details["recovery"],
        },
    }, indent=2))


if __name__ == "__main__":
    main()
