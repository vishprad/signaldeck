from math import sqrt
from statistics import median

from .parsing import ERRORS, Event


def detect(event: Event, history: list) -> tuple[str, float, str]:
    """Score only from observations preceding this event's event time."""
    latencies = [row["duration"] for row in history if row["duration"] is not None and row["severity"] not in ERRORS]
    latency_score = 0.0
    if event.duration is not None and len(latencies) >= 8:
        center = median(latencies)
        spread = max(10.0, 1.4826 * median(abs(value - center) for value in latencies), center * 0.15)
        latency_score = max(0.0, (event.duration - center) / spread)
    previous = [row for row in history if row["ts"] < event.ts - 30]
    recent_errors = sum(row["severity"] in ERRORS and row["ts"] >= event.ts - 30 for row in history)
    rate_score = 0.0
    if event.severity in ERRORS and len(previous) >= 20:
        error_fraction = (1 + sum(row["severity"] in ERRORS for row in previous)) / (2 + len(previous))
        recent_volume = 1 + len(history) - len(previous)
        expected = recent_volume * error_fraction
        rate_score = ((recent_errors + 1) - expected) / sqrt(max(1, expected))
    if latency_score >= 6:
        return "anomaly", round(latency_score, 2), "Latency exceeded the recent service median by at least six robust standard deviations."
    if rate_score >= 3 and recent_errors >= 2:
        return "anomaly", round(rate_score, 2), "Error count in 30 seconds exceeded the older service baseline."
    if event.severity in ERRORS:
        return "known error", 0.0, "The source reported an error."
    if event.severity == "WARN" and len(history) >= 20:
        known = sum(row["template"] == event.template for row in history)
        if known == 0:
            return "unusual", 0.0, "First occurrence of this warning template in the recent service history."
    if event.severity == "UNKNOWN":
        return "uncertain", 0.0, "The parser could not determine severity."
    return "normal", 0.0, ""
