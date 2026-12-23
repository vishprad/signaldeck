"""Causal features for evaluating candidate live detectors."""

import re
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field
from math import log1p, sqrt
from random import Random
from statistics import median

from .detection import BASELINE_AGE_SECONDS, BURST_SECONDS
from .parsing import ERRORS, IDENTIFIER, Event, template_for

BUCKET_SECONDS = 5
DURATION_SAMPLES = 16
KEYS_PER_BUCKET = 32
SERVICE_LIMIT = 128
MIN_REFERENCE = 20
TASK_ID = re.compile(r"\b(?:application|attempt|container|task|job)_[\w]+\b", re.I)
REQUEST_PREFIX = re.compile(r"^\[(?:req-[a-f0-9-]+|[-\s]+)(?:\s[^\]]*)?\]\s*", re.I)
ROUTE_SEGMENT = re.compile(r"(?<=/)(?:\d+|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})(?=/|$)", re.I)
HTTP_CLASS = re.compile(r"\b([1-5])\d\d\b")
RESOURCE_BUSY = re.compile(r"\b(?:database (?:table )?is locked|SQLITE_BUSY|resource temporarily unavailable)\b", re.I)
FEATURES = (
    "warm", "declared", "warn", "diagnostic", "server_status", "client_status",
    "latency_surprise", "incident_rate_surprise", "fast_rate_surprise", "volume_surprise",
    "unseen_template", "template_surprise", "transition_surprise", "transition_supported",
    "trace_prior_signals", "trace_prior_events",
)


@dataclass(frozen=True)
class Observation:
    ts: float
    template: str
    route: str
    trace: str
    duration: float | None
    signal: bool
    declared: bool
    warn: bool
    diagnostic: bool
    server_status: bool
    client_status: bool


def observation(event: Event, diagnostic: str) -> Observation:
    # Keep a structural context instead of memorising literal job, trace or route IDs.
    route = str(event.parameters.get("route", "")).split("?", 1)[0]
    route = ROUTE_SEGMENT.sub("<id>", route)[:160]
    status = HTTP_CLASS.fullmatch(str(event.parameters.get("status_code", event.parameters.get("status", ""))))
    server_status = bool(status and status[1] == "5")
    client_status = bool(status and status[1] == "4")
    declared = event.severity in ERRORS
    has_diagnostic = bool(diagnostic) or bool(RESOURCE_BUSY.search(event.message))
    message = TASK_ID.sub("<id>", REQUEST_PREFIX.sub("", event.message))
    template = event.template if message == event.message else template_for(IDENTIFIER.sub(r"\1=<id>", message))[0]
    return Observation(event.ts, template, route, event.trace, event.duration,
                       declared or has_diagnostic or server_status, declared, event.severity == "WARN",
                       has_diagnostic, server_status, client_status)


def excess(count: int, expected: float) -> float:
    return min(30.0, max(0.0, (count - expected) / sqrt(max(1, expected))))


def count_key(counter, key, limit=KEYS_PER_BUCKET):
    if key in counter or len(counter) < limit:
        counter[key] += 1


@dataclass
class Bucket:
    start: int
    records: int = 0
    signals: int = 0
    duration_count: int = 0
    quarantined: bool = False
    durations: list[tuple[str, float]] = field(default_factory=list)
    templates: Counter = field(default_factory=Counter)
    transitions: Counter = field(default_factory=Counter)
    trace_events: Counter = field(default_factory=Counter)
    trace_signals: Counter = field(default_factory=Counter)


def timing_reference(durations):
    if len(durations) < 8:
        return None
    center = median(durations)
    spread = max(10.0, center * .15, 1.4826 * median(abs(value - center) for value in durations))
    return center, spread


class RollingHistory:
    """Summarize one source/service with bounded event-time state."""

    def __init__(self):
        self.buckets = deque()
        self.recent = deque()
        self.last_ts = None
        self.last_template = ""
        self.random = Random(42)
        self.reference_ready = False

    def advance(self, start):
        # Use complete buckets for the reference. The recent windows include the current bucket.
        cutoff = start - BURST_SECONDS
        while self.recent and self.recent[0].start < cutoff:
            self.recent.popleft()
        while self.buckets and self.buckets[0].start < start - BASELINE_AGE_SECONDS:
            self.buckets.popleft()
        reference = [row for row in self.buckets if row.start < cutoff and not row.quarantined]
        self.older_records = sum(row.records for row in reference)
        self.older_signals = sum(row.signals for row in reference)
        self.reference_ready = self.older_records >= MIN_REFERENCE
        self.reference_span = max(BURST_SECONDS, cutoff - reference[0].start) if reference else BURST_SECONDS
        self.templates, self.transitions, self.outgoing = Counter(), Counter(), Counter()
        durations, by_route = [], {}
        for row in reference:
            self.templates.update(row.templates)
            self.transitions.update(row.transitions)
            for route, value in row.durations:
                durations.append(value)
                if route:
                    by_route.setdefault(route, []).append(value)
        for (previous, _), count in self.transitions.items():
            self.outgoing[previous] += count
        self.latency = timing_reference(durations)
        self.route_latency = {route: timing_reference(values) for route, values in by_route.items() if len(values) >= 8}
        bucket = Bucket(start)
        self.buckets.append(bucket)
        self.recent.append(bucket)

    def observe(self, current: Observation) -> tuple[float, ...]:
        declared = (float(current.declared), float(current.warn), float(current.diagnostic),
                    float(current.server_status), float(current.client_status))
        if self.last_ts is not None and current.ts < self.last_ts:
            # A late event cannot borrow a baseline assembled from its future.
            return (0.0, *declared, *((0.0,) * 10))
        start = int(current.ts // BUCKET_SECONDS) * BUCKET_SECONDS
        if not self.buckets or start != self.buckets[-1].start:
            self.advance(start)
        bucket = self.buckets[-1]
        previous = self.last_template if self.last_ts is not None and current.ts - self.last_ts <= BURST_SECONDS else ""
        latency = short_rate = long_rate = volume = unseen = rarity = transition = supported = 0.0
        reference = self.route_latency.get(current.route, self.latency)
        if current.duration is not None and reference is not None:
            center, spread = reference
            latency = min(30.0, max(0.0, (current.duration - center) / spread))
        if self.reference_ready:
            fraction = (1 + self.older_signals) / (2 + self.older_records)
            total = 1 + sum(row.records for row in self.recent)
            signals = int(current.signal) + sum(row.signals for row in self.recent)
            short_rate = excess(bucket.signals + int(current.signal), (bucket.records + 1) * fraction)
            long_rate = excess(signals, total * fraction)
            volume = excess(total, self.older_records * BURST_SECONDS / self.reference_span)
            count = self.templates[current.template]
            unseen = float(count == 0)
            rarity = log1p(self.older_records / (1 + count))
            support = self.outgoing[previous]
            if support >= 4:
                supported = 1.0
                transition = log1p(support / (1 + self.transitions[previous, current.template]))
        trace_signals = trace_events = 0
        if current.trace:
            trace_events = sum(row.trace_events[current.trace] for row in self.recent)
            trace_signals = sum(row.trace_signals[current.trace] for row in self.recent)
        values = (float(self.reference_ready), *declared, latency, long_rate, short_rate, volume, unseen,
                  rarity, transition, supported, log1p(trace_signals), log1p(trace_events))
        bucket.records += 1
        bucket.signals += current.signal
        count_key(bucket.templates, current.template)
        if previous:
            count_key(bucket.transitions, (previous, current.template))
        if current.trace:
            count_key(bucket.trace_events, current.trace)
            if current.signal:
                count_key(bucket.trace_signals, current.trace)
        if self.reference_ready and contextual_rule(values):
            # Do not learn a detected burst or sustained slowdown as normal traffic.
            bucket.quarantined = True
        if current.duration is not None and not current.signal and latency < 6:
            bucket.duration_count += 1
            if len(bucket.durations) < DURATION_SAMPLES:
                bucket.durations.append((current.route, current.duration))
            elif (index := self.random.randrange(bucket.duration_count)) < DURATION_SAMPLES:
                bucket.durations[index] = (current.route, current.duration)
        self.last_ts, self.last_template = current.ts, current.template
        return values


class RollingContexts:
    """Isolate baselines by source and service, with bounded active histories."""

    def __init__(self, limit=SERVICE_LIMIT):
        self.limit = limit
        self.histories = OrderedDict()

    def observe(self, source, event: Event, diagnostic: str) -> tuple[float, ...]:
        key = source, event.service
        history = self.histories.pop(key, None)
        if history is None:
            if len(self.histories) >= self.limit:
                self.histories.popitem(last=False)
            history = RollingHistory()
        self.histories[key] = history
        return history.observe(observation(event, diagnostic))

    def discard_source(self, source):
        for key in [key for key in self.histories if key[0] == source]:
            self.histories.pop(key)


def contextual_rule(values: tuple[float, ...]) -> bool:
    warm, declared, warn, diagnostic, server, _, latency, rate, fast, _, unseen, _, transition, _, trace, _ = values
    adverse = declared or diagnostic or server
    return (latency >= 6 or (bool(adverse) and max(rate, fast) >= 3)
            or (bool(warm and unseen) and transition >= 2 and bool(warn or adverse) and trace >= log1p(1)))
