# SPDX-License-Identifier: MPL-2.0
"""Integration checks for the offline fixture, registration and source mapping."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import unittest

from agents.scheduler_agent import SchedulerAgent
from core.agent_registry_contract import AgentFactoryContext
from core.continuous_conversation import ContinuousConversationController
from core.telemetry_display_history import TelemetryDisplayHistory
from journey import Reviewer, registry_for_preview, replay_queue
from lab_support import Settings, authorized_test_runtime
from schemas.telemetry_schema import CpuTelemetry, MetricStatus, PollingMode, TelemetrySnapshot


class JourneyTests(unittest.TestCase):
    def test_deferral_then_recovery_then_review(self):
        rows = replay_queue()
        self.assertEqual(rows, replay_queue())
        pressure, summary, review = rows
        self.assertEqual((pressure["state"], pressure["limit"]), ("GAMING", 2))
        self.assertIsNone(pressure["selected"])
        self.assertEqual(pressure["postponed"], ["summarize"])
        self.assertEqual(pressure["waiting"], ["review"])
        self.assertEqual((summary["selected"], summary["limit"]), ("summarize", 5))
        self.assertEqual(summary["waiting"], ["review"])
        self.assertEqual(summary["context"]["provider"], "Simulated summary of 2 turns")
        self.assertNotIn("workshop", json.dumps(rows))
        self.assertEqual(review["selected"], "review")
        self.assertTrue(review["review_passed"])

    def test_review_rejects_derived_only_or_promoted_summary(self):
        record = replay_queue()[1]["context"]
        for altered in ({"item.summary": True}, {"item.goal": False, "item.summary": False}):
            self.assertFalse(Reviewer().check({**record, "items": altered}))

    def test_same_agent_is_reused(self):
        registry = registry_for_preview()
        self.addCleanup(registry.shutdown)
        first = registry.resolve_handler("review_agent", factory_context=AgentFactoryContext())
        second = registry.resolve_handler("review_agent", factory_context=AgentFactoryContext())
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertIs(first.handler, second.handler)

    def test_no_preview_after_close_or_without_binding(self):
        task = {"steps": [{"step_id": "a", "status": "pending"}]}
        scheduler = SchedulerAgent(Settings())
        self.assertIsNone(scheduler.schedule(task)["next_step"])
        with authorized_test_runtime(Settings()) as runtime:
            self.assertIsNotNone(runtime.scheduler.schedule(task)["next_step"])
        self.assertIsNone(runtime.scheduler.schedule(task)["next_step"])

    def test_simulated_resource_control_outcomes(self):
        task = {"steps": [{"step_id": "a", "status": "pending"}]}
        for outcome, bucket in (("QUEUE", "postponed_steps"), ("REJECT", "admission_rejected_steps"),
                                ("CANCEL", "admission_rejected_steps"), ("REDUCE", "ready_steps")):
            with self.subTest(outcome=outcome), authorized_test_runtime(Settings(), outcome=outcome) as runtime:
                plan = runtime.scheduler.schedule(task)
                self.assertEqual(plan[bucket][0]["step_id"], "a")
                self.assertFalse(plan["execution_policy"]["executes_actions"])
                self.assertEqual(plan["next_step"] is None, outcome != "REDUCE")

    def test_pre_wake_is_one_use_and_revocation_clears_it(self):
        controller = ContinuousConversationController(clock=lambda: 0, require_wake_word=True)
        self.addCleanup(controller.shutdown)
        self.assertFalse(controller.process_utterance("fixture")["should_process"])
        self.assertTrue(controller.process_utterance("דאוס הצג")["should_process"])
        self.assertEqual(controller.consume_private_context(), ("fixture",))
        self.assertEqual(controller.consume_private_context(), ())
        controller.on_profile_switched()
        controller.process_utterance("second fixture")
        controller.process_utterance("Deus summarize")
        controller.on_privacy_revoked()
        self.assertEqual(controller.consume_private_context(), ())
        self.assertEqual(controller.process_utterance("Deus summarize")["intent"], "privacy_blocked")

    def test_no_history_after_session_stop(self):
        controller = ContinuousConversationController(clock=lambda: 0, require_wake_word=True)
        controller.process_utterance("fictional note")
        controller.process_utterance("Deus summarize")
        stopped = controller.process_utterance("stop listening")
        self.assertEqual(stopped["intent"], "stop")
        self.assertFalse(stopped["session_active"])
        self.assertEqual(controller.consume_private_context(), ())

    def test_display_history_retains_peak_and_preserves_gap(self):
        history = TelemetryDisplayHistory()
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for second, value in ((0, 20), (1, 91), (2, 45), (14, 32)):
            history.append(TelemetrySnapshot(
                timestamp=(origin + timedelta(seconds=second)).isoformat(),
                polling_mode=PollingMode.NORMAL, polling_interval_seconds=1.0, running=False,
                cpu=CpuTelemetry(total_percent=value, status=MetricStatus.OK),
            ), monotonic=second)
        samples = history.read(1)["system_cpu_percent"]
        self.assertEqual(max(point.value for point, _ in samples), 91)
        self.assertTrue(samples[-1][1])

    def test_extracted_source_matches_review_manifest(self):
        root = Path(__file__).resolve().parents[1]
        manifest = json.loads((root / "source-map.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["files"])
        for row in manifest["files"]:
            with self.subTest(path=row["path"]):
                path = (root / row["path"]).resolve()
                self.assertTrue(path.is_relative_to(root))
                normalized = path.read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(sha256(normalized).hexdigest(), row["lab_sha256"])
                self.assertEqual(bool(row["changes"]), row["lab_sha256"] != row["original_sha256"])
