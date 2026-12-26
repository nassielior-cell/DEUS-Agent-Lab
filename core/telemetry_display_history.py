# SPDX-License-Identifier: MPL-2.0
"""Bounded extrema/gap retention inside the existing TelemetryService owner."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
import math

from schemas.telemetry_schema import (MetricStatus, TelemetrySnapshot, CPU_TEMPERATURE_METRICS,
    cpu_temperature_observation, preferred_cpu_temperature)


DISPLAY_INTERVALS = {1: 3.0, 5: 15.0, 15: 45.0, 60: 180.0}
DISPLAY_POINT_LIMIT = 128
DISPLAY_SAMPLE_CAPACITY = 7202  # One hour at the fastest canonical 0.5-second cadence.


def normalize_display_observation(value, status: MetricStatus):
    """A provider's missing/invalid number cannot be a current plotted value."""
    if value is None:
        return None, MetricStatus.UNAVAILABLE if status is MetricStatus.OK else status
    if type(value) not in (int, float) or (isinstance(value, float) and not math.isfinite(value)):
        return None, MetricStatus.ERROR if status is MetricStatus.OK else status
    return value, status

DISPLAY_SELECTORS = {
    "system_cpu_percent": lambda s: (s.cpu.total_percent, s.cpu.status),
    "system_ram_percent": lambda s: (s.ram.percent, s.ram.status),
    "system_ram_used_bytes": lambda s: (s.ram.used_bytes, s.ram.status),
    "localagent_process_cpu_percent": lambda s: (s.assistant_process.cpu_percent, s.assistant_process.status),
    "localagent_process_cpu_normalized_system_percent": lambda s: (s.assistant_process.cpu_percent_normalized_system, s.assistant_process.status),
    "localagent_process_memory_rss_bytes": lambda s: (s.assistant_process.memory_rss_bytes, s.assistant_process.status),
    "localagent_process_private_bytes": lambda s: (s.assistant_process.private_bytes, s.assistant_process.status),
    "system_disk_used_percent": lambda s: (s.disk.percent, s.disk.status),
    "system_network_receive_bytes_per_second": lambda s: (s.network.receive_bytes_per_second, s.network.status),
    "system_network_send_bytes_per_second": lambda s: (s.network.send_bytes_per_second, s.network.status),
    "system_gpu_utilization_percent": lambda s: (s.gpu.utilization_percent, s.gpu.status),
    "system_vram_used_bytes": lambda s: (s.gpu.memory_used_bytes, s.gpu.field_status.get("memory_used_bytes", s.gpu.status)),
    "system_cpu_temperature_celsius": lambda s: (s.cpu_thermal.package_temperature_celsius, s.cpu_thermal.status),
    "system_cpu_max_core_temperature_celsius": lambda s: (s.cpu_thermal.maximum_core_temperature_celsius, s.cpu_thermal.status),
    "system_cpu_package_power_watts": lambda s: (s.cpu_thermal.package_power_watts, s.cpu_thermal.status),
    "system_gpu_temperature_celsius": lambda s: (s.gpu.temperature_celsius, s.gpu.field_status.get("temperature_celsius", s.gpu.status)),
    "system_gpu_hotspot_temperature_celsius": lambda s: (s.gpu.hotspot_temperature_celsius, s.gpu.field_status.get("hotspot_temperature_celsius", s.gpu.status)),
    "system_gpu_power_draw_watts": lambda s: (s.gpu.power_draw_watts, s.gpu.field_status.get("power_draw_watts", s.gpu.status)),
    "system_battery_percent": lambda s: (s.battery.percent, s.battery.status),
}

for _field, _metric in CPU_TEMPERATURE_METRICS.items():
    DISPLAY_SELECTORS[_metric] = lambda s, field=_field: cpu_temperature_observation(
        s.cpu_thermal, field, at=s.currentness_checked_at or s.timestamp)[:2]


def display_cpu_observation(snapshot: TelemetrySnapshot, metric_name: str):
    """Actual thermal observation time and stream binding for history readers."""
    field = next((field for field, metric in CPU_TEMPERATURE_METRICS.items() if metric == metric_name), None)
    if metric_name == "system_cpu_primary_temperature_celsius":
        chosen = preferred_cpu_temperature(snapshot.cpu_thermal, at=snapshot.currentness_checked_at or snapshot.timestamp)
        field = None if chosen is None else chosen[0]
    if field is None:
        return None, MetricStatus.UNAVAILABLE, snapshot.timestamp, None
    value, status, provenance = cpu_temperature_observation(snapshot.cpu_thermal, field,
        at=snapshot.currentness_checked_at or snapshot.timestamp)
    stream = (field, snapshot.cpu_thermal.physical_device_ref, provenance.provider_id,
              provenance.provider_generation, provenance.provider_sensor_ref)
    return value, status, provenance.observed_at if status is MetricStatus.OK else snapshot.timestamp, stream


DISPLAY_SELECTORS["system_cpu_primary_temperature_celsius"] = lambda s: display_cpu_observation(
    s, "system_cpu_primary_temperature_celsius")[:2]


@dataclass(frozen=True)
class DisplayObservation:
    monotonic: float
    observed_at: str
    value: float | int | None
    status: MetricStatus
    sample_sequence: int


def _ordered_display_points(points):
    """Keep actual provider times unique; ambiguity is a gap, never retimed."""
    unique = {}
    previous = None
    reversed_time = False
    for point, gap in points:
        actual = datetime.fromisoformat(point.observed_at)
        reversed_time |= previous is not None and actual < previous
        previous = actual
        prior = unique.get(actual)
        if prior is None:
            unique[actual] = point, gap
        elif prior[0].value != point.value or prior[0].status is not point.status:
            unique[actual] = (DisplayObservation(point.monotonic, point.observed_at,
                None, MetricStatus.ERROR, point.sample_sequence), True)
        else:
            unique[actual] = prior[0], prior[1] or gap
    return [(point, gap or reversed_time) for _, (point, gap) in sorted(unique.items())]


@dataclass(frozen=True, slots=True)
class _SampleRow:
    monotonic: float
    observed_at: str
    sample_sequence: int
    values: tuple[float | int | None, ...]
    statuses: tuple[MetricStatus, ...]
    missing_interval: bool
    metric_observed_at: tuple[str, ...]
    metric_breaks: tuple[bool, ...]


class _MetricBucket:
    def __init__(self, point: _SampleRow, column: int) -> None:
        self.column = column
        self.first = self.last = point
        self.minimum: _SampleRow | None = None
        self.maximum: _SampleRow | None = None
        self.gap: _SampleRow | None = None
        self.missing_interval = False
        self.append(point)

    def append(self, point: _SampleRow) -> None:
        self.last = point
        self.missing_interval |= point.missing_interval or point.metric_breaks[self.column]
        value = point.values[self.column]
        if point.statuses[self.column] is not MetricStatus.OK or value is None or not math.isfinite(value):
            self.gap = self.gap or point
        else:
            if self.minimum is None or value < self.minimum.values[self.column]:
                self.minimum = point
            if self.maximum is None or value > self.maximum.values[self.column]:
                self.maximum = point

    def points(self) -> list[DisplayObservation]:
        rows = sorted((point for point in
            (self.first, self.last, self.minimum, self.maximum, self.gap) if point is not None),
            key=lambda point: point.monotonic)
        ordered = _ordered_display_points((DisplayObservation(point.monotonic,
            point.metric_observed_at[self.column], point.values[self.column],
            point.statuses[self.column], point.sample_sequence), False) for point in rows)
        self.missing_interval |= any(gap for _, gap in ordered)
        return [point for point, _ in ordered]


class TelemetryDisplayHistory:
    """Caller holds the telemetry owner lock for append/read operations."""

    def __init__(self) -> None:
        self._rows: deque[_SampleRow] = deque(maxlen=DISPLAY_SAMPLE_CAPACITY)
        self._latest_monotonic: float | None = None
        self._latest_timestamp: str | None = None
        self._streams: dict[str, tuple | None] = {}

    def append(self, snapshot: TelemetrySnapshot, *, monotonic: float) -> None:
        if not math.isfinite(monotonic):
            raise ValueError("telemetry_history_clock_invalid")
        elapsed = None if self._latest_timestamp is None else (
            datetime.fromisoformat(snapshot.timestamp) - datetime.fromisoformat(self._latest_timestamp)).total_seconds()
        missing_interval = self._latest_monotonic is not None and monotonic - self._latest_monotonic > max(
            5.0, snapshot.polling_interval_seconds * 2.5)
        if self._latest_monotonic is not None and (monotonic < self._latest_monotonic or elapsed <= 0
                or abs(elapsed - (monotonic - self._latest_monotonic)) > 5):
            # Clock replacement/rollback begins a new retention epoch. Never
            # connect samples across an ambiguous or reversed technical time axis.
            self._rows.clear()
            self._streams.clear()
            missing_interval = False
        self._latest_monotonic, self._latest_timestamp = monotonic, snapshot.timestamp
        observed = [normalize_display_observation(*selector(snapshot)) for selector in DISPLAY_SELECTORS.values()]
        metric_times = [snapshot.timestamp] * len(observed)
        metric_breaks = [False] * len(observed)
        for column, metric in enumerate(DISPLAY_SELECTORS):
            if metric == "system_cpu_percent":
                metric_times[column] = snapshot.cpu.provenance.observed_at or snapshot.timestamp
                continue
            if metric not in CPU_TEMPERATURE_METRICS.values() and metric != "system_cpu_primary_temperature_celsius":
                continue
            _, _, metric_times[column], stream = display_cpu_observation(snapshot, metric)
            metric_breaks[column] = metric in self._streams and stream != self._streams[metric]
            self._streams[metric] = stream
        self._rows.append(_SampleRow(monotonic, snapshot.timestamp, snapshot.sample_sequence,
                                     tuple(value for value, _ in observed),
                                     tuple(status for _, status in observed), missing_interval,
                                     tuple(metric_times), tuple(metric_breaks)))
        while len(self._rows) > 1 and self._rows[0].monotonic < monotonic - 3600:
            self._rows.popleft()

    def read(self, minutes: int) -> dict[str, list[tuple[DisplayObservation, bool]]]:
        if type(minutes) is not int or minutes not in DISPLAY_INTERVALS:
            raise ValueError("telemetry_history_window_invalid")
        if self._latest_monotonic is None: return {}
        # A provider can finish after the enclosing snapshot-start clock, and
        # a cached observation can be older. One actual-time window must cover
        # all metrics, or the native strict offset bound rejects the whole read.
        stamps = {stamp for row in self._rows for stamp in row.metric_observed_at}
        stamps.add(self._latest_timestamp)
        actual_times = {stamp: datetime.fromisoformat(stamp) for stamp in stamps}
        displayed_end = max(actual_times.values())
        displayed_cutoff = displayed_end - timedelta(minutes=minutes)
        # Filter before summarizing: an expired peak must not hide a smaller
        # peak that is still inside the user's exact selected window.
        # A gradual UTC clock slew may differ from monotonic retention without
        # triggering an epoch reset. Keep actual timestamps inside the native
        # displayed window as well; never alter timestamps to make them fit.
        grouped: dict[int, list[_SampleRow]] = {}
        for row in self._rows:
            grouped.setdefault(math.floor(row.monotonic / DISPLAY_INTERVALS[minutes]), []).append(row)
        result = {name: [] for name in DISPLAY_SELECTORS}
        for column, name in enumerate(result):
            previous_gap = False
            for group in grouped.values():
                eligible = [row for row in group if displayed_cutoff
                    <= actual_times[row.metric_observed_at[column]] <= displayed_end]
                if not eligible:
                    continue
                summary = _MetricBucket(eligible[0], column)
                for row in eligible[1:]: summary.append(row)
                points = summary.points()
                has_gap = summary.gap is not None or summary.missing_interval
                # A compressed bucket containing unavailable observations cannot
                # certify continuity between its retained extrema. Draw those
                # points separately and break the following bucket's first edge.
                for index, point in enumerate(points):
                    result[name].append((point, has_gap or (index == 0 and previous_gap)))
                previous_gap = has_gap
            result[name] = _ordered_display_points(result[name])
        return result  # New lists and frozen scalar points; no owner row is exposed.

    @property
    def retained_reference_count(self) -> int:
        return len(self._rows)

    def capacity_limited(self, minutes: int) -> bool:
        return len(self._rows) == DISPLAY_SAMPLE_CAPACITY and (
            self._rows[-1].monotonic - self._rows[0].monotonic < minutes * 60)
