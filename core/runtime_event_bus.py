# SPDX-License-Identifier: MPL-2.0
"""Thread-safe synchronous transport for structured runtime events."""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from schemas.runtime_event_schema import (
    RuntimeEvent,
    SUPPORTED_EVENT_TYPES,
    is_cancellation_event_type,
    is_living_presence_event_type,
    is_presence_voice_reactivity_event_type,
    validate_cancellation_event_payload,
    validate_presence_voice_reactivity_event_payload,
)
from schemas.living_presence_schema import validate_living_presence_runtime_payload
from schemas.interactive_teaching_event_schema import (
    SUPPORTED_INTERACTIVE_TEACHING_EVENT_TYPES,
    is_interactive_teaching_event_type,
    is_safe_interactive_teaching_token,
    validate_interactive_teaching_metadata,
)


EventCallback = Callable[[RuntimeEvent], None]
_ALL_SUPPORTED_EVENT_TYPES = SUPPORTED_EVENT_TYPES | SUPPORTED_INTERACTIVE_TEACHING_EVENT_TYPES


@dataclass(frozen=True)
class Subscription:
    """Opaque handle returned by :meth:`RuntimeEventBus.subscribe`."""

    event_type: str
    subscription_id: int


class RuntimeEventBus:
    """Deliver known events synchronously in publish and subscription order."""

    def __init__(
        self,
        *,
        history_limit: int = 1000,
        deduplication_window: float = 1.0,
        recent_fingerprint_limit: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(history_limit, bool) or not isinstance(history_limit, int) or history_limit <= 0:
            raise ValueError("history_limit must be a positive integer")
        if isinstance(deduplication_window, bool) or not isinstance(deduplication_window, (int, float)) or deduplication_window < 0:
            raise ValueError("deduplication_window must be non-negative")
        if recent_fingerprint_limit is None:
            recent_fingerprint_limit = max(32, history_limit * 2)
        if isinstance(recent_fingerprint_limit, bool) or not isinstance(recent_fingerprint_limit, int) or recent_fingerprint_limit <= 0:
            raise ValueError("recent_fingerprint_limit must be a positive integer")
        self._history: deque[RuntimeEvent] = deque(maxlen=history_limit)
        self._deduplication_window = float(deduplication_window)
        self._recent_fingerprint_limit = recent_fingerprint_limit
        self._clock = clock
        self._subscribers: dict[str, dict[int, EventCallback]] = {}
        self._recent: dict[str, float] = {}
        self._next_subscription_id = 1
        self._next_sequence_number = 1
        self._closed = False
        self._state_lock = threading.RLock()
        self._publish_lock = threading.RLock()

    def subscribe(self, event_type: str, callback: EventCallback) -> Subscription | None:
        """Register a callback, or return ``None`` for an unknown event type."""
        normalized = self._normalize_event_type(event_type)
        if normalized not in _ALL_SUPPORTED_EVENT_TYPES or not callable(callback):
            return None
        with self._state_lock:
            if self._closed:
                return None
            subscription = Subscription(normalized, self._next_subscription_id)
            self._next_subscription_id += 1
            self._subscribers.setdefault(normalized, {})[subscription.subscription_id] = callback
            return subscription

    def subscribe_many(self, event_types: tuple[str, ...] | list[str] | frozenset[str], callback: EventCallback) -> tuple[Subscription, ...]:
        """Register one callback for a deliberate, known subset of event types."""
        if not callable(callback):
            return ()
        subscriptions = []
        for event_type in event_types:
            subscription = self.subscribe(event_type, callback)
            if subscription is not None:
                subscriptions.append(subscription)
        return tuple(subscriptions)

    def unsubscribe(self, subscription: Subscription) -> bool:
        """Remove a subscription; invalid or already removed handles are harmless."""
        if not isinstance(subscription, Subscription):
            return False
        with self._state_lock:
            callbacks = self._subscribers.get(subscription.event_type)
            if not callbacks or callbacks.pop(subscription.subscription_id, None) is None:
                return False
            if not callbacks:
                self._subscribers.pop(subscription.event_type, None)
            return True

    def publish(self, event: RuntimeEvent) -> bool:
        """Publish one event; return whether it was accepted for delivery."""
        if not isinstance(event, RuntimeEvent) or event.event_type not in _ALL_SUPPORTED_EVENT_TYPES:
            return False
        if is_interactive_teaching_event_type(event.event_type):
            try:
                if not is_safe_interactive_teaching_token(event.source):
                    return False
                validate_interactive_teaching_metadata(event.event_type, event.payload)
            except (TypeError, ValueError):
                return False
        if is_cancellation_event_type(event.event_type):
            try:
                validate_cancellation_event_payload(event.event_type, event.payload)
            except (TypeError, ValueError):
                return False
        if is_living_presence_event_type(event.event_type):
            try:
                validate_living_presence_runtime_payload(event.event_type, event.payload)
            except (TypeError, ValueError):
                return False
        if is_presence_voice_reactivity_event_type(event.event_type):
            try:
                validate_presence_voice_reactivity_event_payload(
                    event.event_type, event.payload
                )
            except (TypeError, ValueError):
                return False
        with self._publish_lock:
            with self._state_lock:
                if self._closed:
                    return False
                now = self._clock()
                fingerprint = self._fingerprint(event)
                previous = self._recent.get(fingerprint)
                if previous is not None and now - previous < self._deduplication_window:
                    return False
                self._recent[fingerprint] = now
                self._prune_recent(now)
                while len(self._recent) > self._recent_fingerprint_limit:
                    self._recent.pop(next(iter(self._recent)))
                delivered_event = event.with_sequence(self._next_sequence_number)
                self._next_sequence_number += 1
                self._history.append(delivered_event)
                callbacks = tuple(self._subscribers.get(event.event_type, {}).values())
            for callback in callbacks:
                try:
                    callback(delivered_event)
                except Exception:
                    # One consumer must not prevent delivery to other consumers.
                    continue
            return True

    @property
    def history(self) -> tuple[RuntimeEvent, ...]:
        with self._state_lock:
            return tuple(self._history)

    @property
    def is_shutdown(self) -> bool:
        with self._state_lock:
            return self._closed

    def shutdown(self) -> None:
        """Stop acceptance and release subscribers, history, and dedup state."""
        with self._publish_lock:
            with self._state_lock:
                self._closed = True
                self._subscribers.clear()
                self._recent.clear()
                self._history.clear()

    def _prune_recent(self, now: float) -> None:
        if self._deduplication_window == 0:
            self._recent.clear()
            return
        expired = [key for key, seen_at in self._recent.items() if now - seen_at >= self._deduplication_window]
        for key in expired:
            self._recent.pop(key, None)

    @staticmethod
    def _normalize_event_type(event_type: Any) -> str:
        return getattr(event_type, "value", event_type) if isinstance(getattr(event_type, "value", event_type), str) else ""

    @staticmethod
    def _fingerprint(event: RuntimeEvent) -> str:
        payload = event.payload
        # Invalidation producers may increment diagnostic counters on every
        # observation.  Those counters must not turn one stale-scene signal
        # into a delivery storm.
        if event.event_type == "visual_scene_invalidated":
            payload = {
                "scene_id": event.payload.get("scene_id"),
                "reason_code": event.payload.get("reason_code"),
            }
        content = {
            "event_type": event.event_type,
            "source": event.source,
            "payload": payload,
            "priority": event.priority,
        }
        try:
            return json.dumps(content, sort_keys=True, separators=(",", ":"), default=repr)
        except (TypeError, ValueError):
            return repr(content)
