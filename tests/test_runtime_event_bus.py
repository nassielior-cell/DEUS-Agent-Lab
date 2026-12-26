# SPDX-License-Identifier: MPL-2.0
import threading
import unittest
from datetime import datetime, timezone

from core.runtime_event_bus import RuntimeEventBus
from schemas.runtime_event_schema import RuntimeEvent


def event(number=1, *, event_type="telemetry_updated", payload=None):
    return RuntimeEvent(
        event_id=f"event-{number}", event_type=event_type,
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc), source="test",
        payload=payload if payload is not None else {"value": number}, priority=1,
    )


class RuntimeEventBusTests(unittest.TestCase):
    def test_subscription_and_publish(self):
        received = []
        bus = RuntimeEventBus()
        self.assertIsNotNone(bus.subscribe("telemetry_updated", received.append))
        self.assertTrue(bus.publish(event()))
        self.assertEqual([1], [item.sequence_number for item in received])

    def test_multiple_subscribers_run_in_subscription_order(self):
        calls = []
        bus = RuntimeEventBus()
        bus.subscribe("task_paused", lambda _: calls.append("first"))
        bus.subscribe("task_paused", lambda _: calls.append("second"))
        bus.publish(event(event_type="task_paused"))
        self.assertEqual(["first", "second"], calls)

    def test_unsubscribe(self):
        received = []
        bus = RuntimeEventBus()
        subscription = bus.subscribe("task_resumed", received.append)
        self.assertTrue(bus.unsubscribe(subscription))
        self.assertFalse(bus.unsubscribe(subscription))
        bus.publish(event(event_type="task_resumed"))
        self.assertEqual([], received)

    def test_publish_order_and_bus_owned_sequence(self):
        bus = RuntimeEventBus(deduplication_window=0)
        for number in range(1, 4):
            bus.publish(event(number))
        self.assertEqual([1, 2, 3], [item.sequence_number for item in bus.history])
        self.assertEqual(["event-1", "event-2", "event-3"], [item.event_id for item in bus.history])

    def test_history_is_bounded(self):
        bus = RuntimeEventBus(history_limit=2, deduplication_window=0)
        for number in range(1, 4):
            bus.publish(event(number))
        self.assertEqual(["event-2", "event-3"], [item.event_id for item in bus.history])

    def test_duplicate_suppression_ignores_transport_metadata(self):
        now = [10.0]
        bus = RuntimeEventBus(deduplication_window=2, clock=lambda: now[0])
        received = []
        bus.subscribe("telemetry_updated", received.append)
        for number in range(100):
            self.assertEqual(number == 0, bus.publish(event(number, payload={"cpu": 50})))
        now[0] = 12.0
        self.assertTrue(bus.publish(event(101, payload={"cpu": 50})))
        self.assertEqual(2, len(received))

    def test_unknown_types_are_ignored(self):
        bus = RuntimeEventBus()
        self.assertIsNone(bus.subscribe("future_event", lambda _: None))
        self.assertFalse(bus.publish(event(event_type="future_event")))
        self.assertEqual((), bus.history)

    def test_thread_safe_publish_has_contiguous_sequence(self):
        bus = RuntimeEventBus(history_limit=100, deduplication_window=0)
        threads = [threading.Thread(target=bus.publish, args=(event(number),)) for number in range(30)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(list(range(1, 31)), [item.sequence_number for item in bus.history])

    def test_shutdown_is_idempotent_and_rejects_work(self):
        bus = RuntimeEventBus()
        bus.subscribe("telemetry_updated", lambda _: None)
        bus.publish(event())
        bus.shutdown()
        bus.shutdown()
        self.assertTrue(bus.is_shutdown)
        self.assertEqual((), bus.history)
        self.assertFalse(bus.publish(event(2)))
        self.assertIsNone(bus.subscribe("telemetry_updated", lambda _: None))


if __name__ == "__main__":
    unittest.main()

