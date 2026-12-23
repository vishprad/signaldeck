import re
from math import sqrt
from statistics import median

from .parsing import ERRORS, Event


BASELINE_AGE_SECONDS = 900
BURST_SECONDS = 30
DIAGNOSTICS = (
    ("resource unavailable", re.compile(
        r"\b(?:no space left on device|disk (?:is )?full|ENOSPC|address already in use|EADDRINUSE"
        r"|port \d+ is already in use|unable to open database file)\b", re.I)),
    ("connection failure", re.compile(
        r"\b(?:connection refused|no route to host|ECONNREFUSED|EHOSTUNREACH|failed to connect to)\b", re.I)),
    ("worker loss", re.compile(
        r"\b(?:released on a \*?lost\*? node|ran on (?:an? )?unusable node)\b", re.I)),
    ("operation timeout", re.compile(
        r"\b(?:ETIMEDOUT|timed out after \d+|connection timed out|socket(?: read)? timed out)\b", re.I)),
)


def diagnostic_signal(message: str) -> str:
    return next((kind for kind, pattern in DIAGNOSTICS if pattern.search(message)), "")


def detect(event: Event, history: list, diagnostic: str = "") -> tuple[str, float, str]:
    """Score only from observations preceding this event's event time."""
    history = [row for row in history if event.ts - BASELINE_AGE_SECONDS <= row["ts"] <= event.ts]
    latencies = [row["duration"] for row in history if row["duration"] is not None
                 and row["severity"] not in ERRORS and row.get("verdict") != "anomaly"]
    latency_score = 0.0
    if event.duration is not None and len(latencies) >= 8:
        center = median(latencies)
        spread = max(10.0, 1.4826 * median(abs(value - center) for value in latencies), center * 0.15)
        latency_score = max(0.0, (event.duration - center) / spread)
    previous = [row for row in history if row["ts"] < event.ts - BURST_SECONDS]
    recent_errors = sum(row["severity"] in ERRORS and row["ts"] >= event.ts - BURST_SECONDS for row in history)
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
    if diagnostic and event.severity not in ERRORS and len(previous) >= 20:
        # Use the same diagnostic class. A retry message stays evidence unless it recurs unusually often.
        older_count = sum(row.get("diagnostic") == diagnostic for row in previous)
        recent_count = sum(row.get("diagnostic") == diagnostic for row in history) - older_count
        expected = (1 + len(history) - len(previous)) * (1 + older_count) / (2 + len(previous))
        score = (recent_count + 1 - expected) / sqrt(max(1, expected))
        if recent_count >= 3 and score >= 3:
            return "anomaly", round(score, 2), f"Repeated {diagnostic} diagnostics exceeded the older service baseline."
    if diagnostic:
        return "diagnostic", 0.0, f"The message reports {diagnostic}."
    if event.severity == "WARN" and len(history) >= 20:
        known = sum(row["template"] == event.template for row in history)
        if known == 0:
            return "unusual", 0.0, "First occurrence of this warning template in the recent service history."
    if event.severity == "UNKNOWN":
        return "uncertain", 0.0, "The parser could not determine severity."
    return "normal", 0.0, ""
