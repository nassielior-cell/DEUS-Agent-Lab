# SPDX-License-Identifier: MPL-2.0
"""Deterministic decision support for task priority; it never executes work."""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from schemas.priority_schema import (
    PriorityChangeReason,
    PriorityClass,
    PriorityDecision,
    PriorityReason,
    TaskPriorityInput,
)


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PriorityPolicy:
    """Stable scoring constants. Scores are intentionally separated by 100."""
    baseline_scores: dict[PriorityClass, int] = field(default_factory=lambda: {
        PriorityClass.CRITICAL_SYSTEM: 700, PriorityClass.SECURITY: 600,
        PriorityClass.USER_INTERACTIVE: 500, PriorityClass.FOREGROUND_TASK: 400,
        PriorityClass.BACKGROUND_TASK: 300, PriorityClass.MAINTENANCE: 200,
        PriorityClass.OPTIONAL: 100,
    })
    user_waiting_boost: int = 75
    user_importance_max_boost: int = 30
    dependency_max_boost: int = 45
    deadline_max_boost: int = 55
    aging_interval: timedelta = timedelta(minutes=30)
    aging_max_boost: int = 70
    paused_interval: timedelta = timedelta(hours=1)
    paused_max_boost: int = 35
    gaming_penalty: int = 90
    pressure_penalty: int = 55
    high_cost_penalty: int = 35
    reevaluation_interval: timedelta = timedelta(minutes=5)
    history_limit: int = 200


class DynamicPriorityManager:
    """Calculates transparent priority decisions without enforcing them."""

    def __init__(self, policy: PriorityPolicy | None = None) -> None:
        self.policy = policy or PriorityPolicy()
        self.history_limit = self.policy.history_limit
        self._history: deque[dict[str, Any]] = deque(maxlen=self.history_limit)
        self._last_assigned: dict[str, PriorityClass] = {}

    def evaluate(self, task: TaskPriorityInput, *, now: datetime | None = None) -> PriorityDecision:
        evaluated_at = _utc(now or datetime.now(timezone.utc))
        score = self.policy.baseline_scores[task.base_priority]
        reasons = [PriorityReason(PriorityChangeReason.BASE_PRIORITY, "Baseline score for the task class.", score, {"priority": task.base_priority.value})]
        protected = task.base_priority in {PriorityClass.CRITICAL_SYSTEM, PriorityClass.SECURITY} or task.is_security_related
        if task.base_priority is PriorityClass.CRITICAL_SYSTEM:
            reasons.append(PriorityReason(PriorityChangeReason.CRITICAL_SYSTEM_PROTECTION, "Critical-system work remains the highest protected class."))
        elif task.base_priority is PriorityClass.SECURITY or task.is_security_related:
            reasons.append(PriorityReason(PriorityChangeReason.SECURITY_PROTECTION, "Security-relevant work remains above normal work."))
            score = max(score, self.policy.baseline_scores[PriorityClass.SECURITY])

        def add(code: PriorityChangeReason, message: str, delta: int, details: dict[str, Any] | None = None) -> None:
            nonlocal score
            score += delta
            reasons.append(PriorityReason(code, message, delta, details or {}))

        if task.user_waiting and task.base_priority in {PriorityClass.USER_INTERACTIVE, PriorityClass.FOREGROUND_TASK, PriorityClass.BACKGROUND_TASK}:
            add(PriorityChangeReason.USER_WAITING, "User is actively waiting for this eligible task.", self.policy.user_waiting_boost)
        if task.user_importance:
            boost = round(self.policy.user_importance_max_boost * task.user_importance / 100)
            add(PriorityChangeReason.USER_IMPORTANCE, "User-selected importance adjusted priority.", boost, {"importance": task.user_importance})
        if task.blocks_other_tasks and task.dependency_count:
            boost = min(self.policy.dependency_max_boost, task.dependency_count * 12)
            add(PriorityChangeReason.DEPENDENCY_BLOCKING, "Task is blocking dependent work.", boost, {"dependency_count": task.dependency_count})

        age = max(timedelta(), evaluated_at - task.created_at)
        aging_steps = int(age / self.policy.aging_interval)
        starvation = aging_steps > 0
        if starvation:
            boost = min(self.policy.aging_max_boost, aging_steps * 10)
            add(PriorityChangeReason.TASK_AGING, "Waiting time produced a bounded aging boost.", boost, {"age_seconds": int(age.total_seconds())})
            if boost >= self.policy.aging_max_boost:
                reasons.append(PriorityReason(PriorityChangeReason.STARVATION_PROTECTION, "Bounded starvation protection was applied.", 0))
        if task.is_paused and task.pausable and task.paused_since:
            paused = max(timedelta(), evaluated_at - task.paused_since)
            boost = min(self.policy.paused_max_boost, int(paused / self.policy.paused_interval) * 10)
            if boost:
                add(PriorityChangeReason.PAUSED_TOO_LONG, "Long-paused, pausable work received a bounded resume recommendation boost.", boost)

        for deadline, label in ((task.deadline_at, "deadline"), (task.timeout_at, "timeout")):
            if deadline is None:
                continue
            remaining = deadline - evaluated_at
            if remaining <= timedelta():
                add(PriorityChangeReason.TIMEOUT_EXPIRED, f"The {label} has expired; no cancellation is performed.", 0, {"kind": label})
            elif remaining <= timedelta(hours=1):
                boost = min(self.policy.deadline_max_boost, max(5, int((timedelta(hours=1) - remaining).total_seconds() / 60)))
                add(PriorityChangeReason.DEADLINE_APPROACHING, f"The {label} is approaching.", boost, {"kind": label})

        state = task.runtime_state
        nonessential = task.base_priority in {PriorityClass.BACKGROUND_TASK, PriorityClass.MAINTENANCE, PriorityClass.OPTIONAL}
        if state == "GAMING" and not protected:
            penalty = self.policy.gaming_penalty if task.base_priority in {PriorityClass.MAINTENANCE, PriorityClass.OPTIONAL} else self.policy.gaming_penalty // 2
            add(PriorityChangeReason.GAMING_DEPRIORITIZATION, "Gaming mode protects heavy foreground activity.", -penalty)
        if state in {"MEMORY_PRESSURE", "GPU_PRESSURE", "THERMAL_PRESSURE", "CRITICAL"} and nonessential and not protected:
            cost = _costly(task)
            if cost:
                add(PriorityChangeReason.RESOURCE_PRESSURE, "Runtime pressure reduces high-cost nonessential work.", -self.policy.pressure_penalty, {"runtime_state": state})
                add(PriorityChangeReason.HIGH_RESOURCE_COST, "Estimated resource cost is high under current pressure.", -self.policy.high_cost_penalty)

        assigned = self._assigned_class(task, score, protected)
        # Protected classes cannot be demoted by scoring penalties.
        if task.base_priority is PriorityClass.CRITICAL_SYSTEM:
            assigned = PriorityClass.CRITICAL_SYSTEM
            score = max(score, self.policy.baseline_scores[assigned])
        elif task.base_priority is PriorityClass.SECURITY or task.is_security_related:
            assigned = PriorityClass.SECURITY
            score = max(score, self.policy.baseline_scores[assigned])
        previous = task.current_priority if task.current_priority is not None else self._last_assigned.get(task.task_id)
        changed = previous is not None and previous != assigned
        decision = PriorityDecision(task_id=task.task_id, base_priority=task.base_priority, previous_priority=previous, assigned_priority=assigned,
            numeric_score=int(score), changed=changed, reasons=reasons, evaluated_at=evaluated_at,
            next_evaluation_at=evaluated_at + self._next_interval(task, starvation), starvation_protection_applied=starvation,
            permission_required=not task.permissions_approved)
        self._last_assigned[task.task_id] = assigned
        if changed:
            event = {"task_id": task.task_id, "previous_priority": previous.value, "assigned_priority": assigned.value,
                     "numeric_score": decision.numeric_score, "reason_codes": [reason.code.value for reason in reasons], "evaluated_at": evaluated_at.isoformat()}
            self._history.append(event)
            LOGGER.info("Priority changed task_id=%s previous=%s assigned=%s score=%s reasons=%s", task.task_id, previous.value, assigned.value, decision.numeric_score, event["reason_codes"])
        return decision

    def evaluate_many(self, tasks: Iterable[TaskPriorityInput], *, now: datetime | None = None) -> list[PriorityDecision]:
        moment = _utc(now or datetime.now(timezone.utc))
        return [self.evaluate(task, now=moment) for task in tasks]

    def rank(self, tasks: Iterable[TaskPriorityInput], *, now: datetime | None = None) -> list[PriorityDecision]:
        task_list = list(tasks)
        decisions = self.evaluate_many(task_list, now=now)
        created = {task.task_id: task.created_at for task in task_list}
        return sorted(decisions, key=lambda item: (-item.numeric_score, -self.policy.baseline_scores[item.assigned_priority], created[item.task_id], item.task_id))

    def get_change_history(self, task_id: str | None = None) -> list[dict[str, Any]]:
        return [dict(item) for item in self._history if task_id is None or item["task_id"] == task_id]

    def _assigned_class(self, task: TaskPriorityInput, score: int, protected: bool) -> PriorityClass:
        if protected:
            return PriorityClass.SECURITY
        # A normal task can rise at most one ordinary class. Aging alone remains capped below protected classes.
        ordinary = [PriorityClass.OPTIONAL, PriorityClass.MAINTENANCE, PriorityClass.BACKGROUND_TASK, PriorityClass.FOREGROUND_TASK, PriorityClass.USER_INTERACTIVE]
        base_index = ordinary.index(task.base_priority)
        max_index = min(len(ordinary) - 1, base_index + 1)
        chosen = task.base_priority
        for candidate in ordinary[:max_index + 1]:
            if score >= self.policy.baseline_scores[candidate]:
                chosen = candidate
        return chosen

    def _next_interval(self, task: TaskPriorityInput, starvation: bool) -> timedelta:
        if task.user_waiting:
            return timedelta(minutes=1)
        if task.deadline_at or task.timeout_at:
            return timedelta(minutes=1)
        return timedelta(minutes=2) if starvation else self.policy.reevaluation_interval


def _costly(task: TaskPriorityInput) -> bool:
    return ((task.estimated_cpu or 0) >= 35 or (task.estimated_gpu or 0) >= 35 or
            (task.estimated_ram_mb or 0) >= 1024 or (task.estimated_vram_mb or 0) >= 1024)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
