"""Adaptive live detector: workload-aware references with guarded adaptation.

The rolling detector (live_features.py) compares every duration with one service reference and
quarantines anything slower, so a legitimate change in workload is flagged until the old reference
expires and is then silently accepted. This detector instead:

* keeps a latency reference per workload key (route, operation, size band) and never scores one
  workload against another;
* adapts a key's reference to a sustained shift only after an explicit change marker or an operator
  acceptance, with no failures since the change and a stable new regime; persistence alone never adapts;
* keeps the last trusted reference while a key is degraded instead of letting it expire;
* interprets HTTP status, structured outcomes, integrity warnings and retries in context (workload.py).
"""

from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field, replace
from math import log1p, sqrt
from statistics import median

from .detection import BASELINE_AGE_SECONDS, BURST_SECONDS
from .parsing import Event
from .workload import (
    EXPECTED_MISS,
    FAILURE,
    UNEXPECTED_CLIENT,
    Outcome,
    change_marker,
    interpret,
    route_of,
    status_code,
    workload_key,
)

NAME = "adaptive-1"
BUCKET_SECONDS = 5
MIN_REFERENCE = 20
MIN_SAMPLES = 8
SAMPLES_PER_KEY = 64
KEYS_PER_SERVICE = 32
ROUTES_PER_SERVICE = 64
KEYS_PER_BUCKET = 32
SERVICE_LIMIT = 128
LATENCY_THRESHOLD = 6.0
# Only clearly normal samples are admitted to a reference, so a slowdown just under the alert
# threshold cannot ratchet the reference upward. A degraded key stays flagged down to this level.
ADMIT_THRESHOLD = 3.0
RATE_THRESHOLD = 3.0
MARKER_LEAD_SECONDS = 300      # A change marker this long before a shift can explain it.
ADAPT_MIN_SECONDS = 30         # Minimum dwell of the new regime before a marker-backed adaptation.
RECOVERY_STREAK = 3            # Consecutive normal samples that end a degraded episode.
DEGRADED_REPEAT_GAP = 60       # Incident grouping gap for a sustained slowdown on one workload.
LATE_TOLERANCE_SECONDS = 2     # Whole-second access-log timestamps arrive slightly out of order.


def timing_reference(durations: list[float]) -> tuple[float, float] | None:
    if len(durations) < MIN_SAMPLES:
        return None
    center = median(durations)
    spread = max(10.0, center * .15, 1.4826 * median(abs(value - center) for value in durations))
    return center, spread


def stable(durations: list[float]) -> bool:
    center = median(durations)
    return center <= 0 or 1.4826 * median(abs(value - center) for value in durations) <= center * .5


def excess(count: int, expected: float) -> float:
    return min(30.0, max(0.0, (count - expected) / sqrt(max(1, expected))))


def count_key(counter: Counter, key: object, limit: int = KEYS_PER_BUCKET) -> None:
    if key in counter or len(counter) < limit:
        counter[key] += 1


def prune(samples: deque, now: float) -> None:
    # Age out old samples only while enough younger ones remain, so a reference never empties.
    while len(samples) > MIN_SAMPLES and samples[0][0] < now - BASELINE_AGE_SECONDS:
        samples.popleft()


@dataclass
class Reference:
    trusted: deque = field(default_factory=lambda: deque(maxlen=SAMPLES_PER_KEY))
    candidate: deque = field(default_factory=lambda: deque(maxlen=SAMPLES_PER_KEY))
    degraded_since: float | None = None
    normal_streak: int = 0
    unverified: bool = False
    accepted: bool = False


@dataclass
class Bucket:
    start: int
    records: int = 0
    signals: int = 0
    quarantined: bool = False
    templates: Counter = field(default_factory=Counter)
    transitions: Counter = field(default_factory=Counter)
    trace_events: Counter = field(default_factory=Counter)
    trace_signals: Counter = field(default_factory=Counter)


@dataclass(frozen=True)
class Decision:
    verdict: str
    score: float
    reason: str
    family: str
    failure: bool = False           # Correlate into an incident even without a declared error.
    repeat_gap: float | None = None  # Override for incident recurrence grouping.
    outcome: str = ""
    workload: str = ""


class AdaptiveHistory:
    """Bounded event-time state for one source/service."""

    def __init__(self):
        self.buckets: deque[Bucket] = deque()
        self.recent: deque[Bucket] = deque()
        self.references: OrderedDict = OrderedDict()
        self.routes: OrderedDict = OrderedDict()
        self.last_ts = None
        self.last_template = ""
        self.marker = None
        self.marker_ts = None
        self.last_adverse_ts = None
        self.reference_ready = False
        self.older_records = self.older_signals = 0
        self.templates: Counter[str] = Counter()
        self.transitions: Counter[tuple[str, str]] = Counter()
        self.outgoing: Counter[str] = Counter()

    # -- rate and sequence context (same structure as the rolling detector) --
    def advance(self, start):
        cutoff = start - BURST_SECONDS
        while self.recent and self.recent[0].start < cutoff:
            self.recent.popleft()
        while self.buckets and self.buckets[0].start < start - BASELINE_AGE_SECONDS:
            self.buckets.popleft()
        reference = [row for row in self.buckets if row.start < cutoff and not row.quarantined]
        self.older_records = sum(row.records for row in reference)
        self.older_signals = sum(row.signals for row in reference)
        self.reference_ready = self.older_records >= MIN_REFERENCE
        self.templates, self.transitions, self.outgoing = Counter(), Counter(), Counter()
        for row in reference:
            self.templates.update(row.templates)
            self.transitions.update(row.transitions)
        for (previous, _), count in self.transitions.items():
            self.outgoing[previous] += count
        bucket = Bucket(start)
        self.buckets.append(bucket)
        self.recent.append(bucket)

    def client_reference(self, route):
        samples = self.routes.get(route)
        if not samples:
            return None
        return sum(miss for _, miss in samples), len(samples)

    def reference(self, key) -> Reference:
        ref = self.references.pop(key, None)
        if ref is None:
            if len(self.references) >= KEYS_PER_SERVICE:
                self.references.popitem(last=False)
            ref = Reference()
        self.references[key] = ref
        return ref

    def accept(self) -> int:
        """Operator acceptance: degraded keys may adopt their new regime."""
        keys = [ref for ref in self.references.values() if ref.degraded_since is not None]
        for ref in keys:
            ref.accepted = True
        return len(keys)

    def guard(self, ref: Reference, ts: float) -> tuple[str, str]:
        """Decide whether a sustained shift on one workload key may become its new reference."""
        degraded_since = ref.degraded_since
        assert degraded_since is not None  # only degraded references reach the guard
        if ref.accepted:
            source = "operator acceptance"
        elif self.marker_ts is not None and degraded_since - MARKER_LEAD_SECONDS <= self.marker_ts <= ts:
            source = "change marker"
        else:
            return "degraded", ""
        since = min(degraded_since, self.marker_ts if source == "change marker" and self.marker_ts is not None else degraded_since)
        if source == "change marker" and (ref.unverified or (self.last_adverse_ts is not None and self.last_adverse_ts >= since)):
            # Failures after the change mean this is a regression, not a new normal.
            return "degraded", source
        durations = [value for _, value in ref.candidate]
        enough = len(durations) >= MIN_SAMPLES and stable(durations)
        if source == "change marker":
            enough = enough and ts - degraded_since >= ADAPT_MIN_SECONDS
        return ("promote" if enough else "pending"), source

    def latency(self, event: Event, outcome: Outcome) -> tuple[str, float, str]:
        if event.duration is None or outcome.adverse:
            return "", 0.0, ""
        key = workload_key(event)
        ref = self.reference(key)
        prune(ref.trusted, event.ts)
        reference = timing_reference([value for _, value in ref.trusted])
        if reference is None:
            ref.trusted.append((event.ts, event.duration))
            established = any(len(other.trusted) >= MIN_SAMPLES for other in self.references.values() if other is not ref)
            return ("shift" if established else ""), 0.0, "New workload " + describe(key) + "; its reference is warming."
        center, spread = reference
        score = round(min(30.0, max(0.0, (event.duration - center) / spread)), 2)
        if score < ADMIT_THRESHOLD:
            ref.trusted.append((event.ts, event.duration))
            ref.normal_streak += 1
            if ref.degraded_since is not None and ref.normal_streak >= RECOVERY_STREAK:
                ref.degraded_since, ref.unverified, ref.accepted = None, False, False
                ref.candidate.clear()
            return "", score, ""
        if score < LATENCY_THRESHOLD and ref.degraded_since is None:
            return "", score, ""  # Elevated but below the alert threshold: neither flagged nor learned.
        ref.normal_streak = 0
        if ref.degraded_since is None:
            ref.degraded_since = event.ts
        ref.candidate.append((event.ts, event.duration))
        if outcome.structured and not outcome.verified:
            ref.unverified = True
        state, source = self.guard(ref, event.ts)
        age = event.ts - ref.trusted[-1][0]
        if state == "promote":
            ref.trusted = deque(ref.candidate, maxlen=SAMPLES_PER_KEY)
            ref.candidate.clear()
            ref.degraded_since, ref.unverified, ref.accepted = None, False, False
            return "adapted", score, f"Reference for {describe(key)} adapted after {source}."
        if state == "pending":
            return "pending", score, (f"Latency for {describe(key)} shifted after {source}; "
                                      "adaptation is pending stable, failure-free evidence.")
        stale = (f" The trusted reference is {age:.0f} s old and is retained while the workload stays degraded."
                 if age > BASELINE_AGE_SECONDS else "")
        why = " Failures followed the change marker." if source else ""
        return "anomaly", score, (f"Latency exceeded the trusted reference for {describe(key)} "
                                  f"(median {center:.1f} ms).{why}{stale}")

    def observe(self, event: Event, diagnostic: str, legacy: tuple[str, float, str]) -> Decision | None:
        if self.last_ts is not None and event.ts < self.last_ts:
            if self.last_ts - event.ts > LATE_TOLERANCE_SECONDS:
                return None  # A late event cannot use a reference built from its future.
            event = replace(event, ts=self.last_ts)  # Treat near-simultaneous records as concurrent.
        route = route_of(event)
        code = status_code(event)
        outcome = interpret(event, diagnostic, self.client_reference(route))
        if (marker := change_marker(event)) and marker != self.marker:
            if self.marker is not None:
                self.marker_ts = event.ts
            self.marker = marker
        start = int(event.ts // BUCKET_SECONDS) * BUCKET_SECONDS
        if not self.buckets or start != self.buckets[-1].start:
            self.advance(start)
        bucket = self.buckets[-1]
        adverse = outcome.adverse
        previous = self.last_template if self.last_ts is not None and event.ts - self.last_ts <= BURST_SECONDS else ""

        rate = transition = 0.0
        unseen = False
        if self.reference_ready:
            fraction = (1 + self.older_signals) / (2 + self.older_records)
            total = 1 + sum(row.records for row in self.recent)
            signals = int(adverse) + sum(row.signals for row in self.recent)
            rate = max(excess(bucket.signals + int(adverse), (bucket.records + 1) * fraction), excess(signals, total * fraction))
            unseen = self.templates[event.template] == 0
            if (support := self.outgoing[previous]) >= 4:
                transition = log1p(support / (1 + self.transitions[previous, event.template]))
        trace_signals = sum(row.trace_signals[event.trace] for row in self.recent) if event.trace else 0
        state, latency_score, latency_reason = self.latency(event, outcome)

        legacy_verdict, legacy_score, legacy_reason = legacy
        legacy_latency = legacy_verdict == "anomaly" and legacy_reason.startswith("Latency")
        detected = False
        family = event.family
        if adverse and rate >= RATE_THRESHOLD:
            cause = (outcome.reason or "declared failure").rstrip(".")
            decision = ("anomaly", round(rate, 2), "Failure signals exceeded the older service reference: " + cause)
            detected = True
        elif self.reference_ready and unseen and transition >= 2 and (adverse or event.severity == "WARN") and trace_signals >= 1:
            decision = ("anomaly", round(transition, 2), "An unusual event transition followed a related trace signal.")
            detected = True
        elif state == "anomaly":
            decision = ("anomaly", latency_score, latency_reason)
            family = family or "latency"
        elif legacy_verdict == "anomaly" and not legacy_latency:
            decision = legacy
        elif state in {"shift", "pending", "adapted"}:
            decision = ("workload shift", latency_score, latency_reason)
        elif legacy_latency:
            decision = ("normal", latency_score, "")
        elif outcome.kind == FAILURE and outcome.structured and legacy_verdict != "known error":
            decision = ("known error", 0.0, outcome.reason)
        elif outcome.kind == FAILURE and outcome.reason and legacy_verdict in {"normal", "unusual", "uncertain"}:
            decision = ("diagnostic", 0.0, outcome.reason)
        elif outcome.kind == UNEXPECTED_CLIENT:
            decision = ("unusual", 0.0, outcome.reason)
        elif outcome.kind == EXPECTED_MISS and legacy_verdict in {"unusual", "uncertain"}:
            decision = ("normal", 0.0, outcome.reason)
        else:
            decision = legacy

        verdict = decision[0]
        bucket.records += 1
        bucket.signals += adverse
        count_key(bucket.templates, event.template)
        if previous:
            count_key(bucket.transitions, (previous, event.template))
        if event.trace:
            count_key(bucket.trace_events, event.trace)
            if adverse:
                count_key(bucket.trace_signals, event.trace)
        if detected:
            bucket.quarantined = True  # Do not learn a failure burst as normal.
        if adverse:
            self.last_adverse_ts = event.ts
        if code is not None and route and verdict != "anomaly":
            samples = self.routes.pop(route, None) or deque(maxlen=SAMPLES_PER_KEY)
            if len(self.routes) >= ROUTES_PER_SERVICE:
                self.routes.popitem(last=False)
            prune(samples, event.ts)
            samples.append((event.ts, 400 <= code < 500))
            self.routes[route] = samples
        self.last_ts, self.last_template = event.ts, event.template
        failure = outcome.kind == FAILURE and outcome.structured
        return Decision(*decision, family=family, failure=failure,
                        repeat_gap=DEGRADED_REPEAT_GAP if state == "anomaly" else BURST_SECONDS if detected else None,
                        outcome=outcome.kind, workload=describe(workload_key(event)))

    def size(self) -> int:
        return (len(self.buckets) + sum(len(ref.trusted) + len(ref.candidate) for ref in self.references.values())
                + sum(len(samples) for samples in self.routes.values()))


def describe(key) -> str:
    route, operation, band = key
    parts = [part for part in (operation, route) if part]
    if band is not None:
        parts.append(f"size ~{4 ** band:,}–{4 ** (band + 1):,} B")
    return " ".join(parts) or "service"


class AdaptiveContexts:
    """Isolate state by source and service, with bounded active histories."""

    name = NAME

    def __init__(self, limit=SERVICE_LIMIT):
        self.limit = limit
        self.histories: OrderedDict = OrderedDict()

    def observe(self, source, event: Event, diagnostic: str, legacy) -> Decision | None:
        key = source, event.service
        history = self.histories.pop(key, None)
        if history is None:
            if len(self.histories) >= self.limit:
                self.histories.popitem(last=False)
            history = AdaptiveHistory()
        self.histories[key] = history
        return history.observe(event, diagnostic, legacy)

    def accept(self, source: int, service: str) -> int:
        history = self.histories.get((source, service))
        return history.accept() if history else 0

    def discard_source(self, source: int) -> None:
        for key in [key for key in self.histories if key[0] == source]:
            self.histories.pop(key)

    def size(self) -> int:
        return sum(history.size() for history in self.histories.values())
