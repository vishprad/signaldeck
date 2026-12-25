"""Workload attributes and outcome interpretation for the adaptive live detector.

Nothing here is used by the legacy or rolling detectors, so they stay available unchanged
as rollback options.
"""

import re
from dataclasses import dataclass
from math import log2

from .parsing import ERRORS, Event

# Truncated or corrupted data is a failed operation even when the worker logs it as WARN.
INTEGRITY = re.compile(
    r"\b(?:unexpected end of (?:file|stream|data)|crc (?:error|mismatch|check failed)|checksum (?:mismatch|error|failed)"
    r"|invalid compressed data|corrupt(?:ed|ion)?\b|truncated (?:file|stream|archive|input|data)"
    r"|integrity (?:check )?failed)",
    re.I,
)
# Contention that made the operation fail, often logged below ERROR (same pattern as the rolling detector).
RESOURCE_BUSY = re.compile(r"\b(?:database (?:table )?is locked|SQLITE_BUSY|resource temporarily unavailable)\b", re.I)
# A warning that announces a retry describes an attempt, not the operation's final result.
RETRY = re.compile(r"\b(?:retrying|will retry|retry(?:ing)? in \d|attempt \d+ of \d+|backing off)\b", re.I)
ROUTE_SEGMENT = re.compile(r"(?<=/)(?:\d+|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|[a-f0-9]{16,})(?=/|$)", re.I)
SIZE_FIELDS = ("input_bytes", "size_bytes", "bytes", "output_bytes")
MARKER_FIELDS = ("deployment", "release", "config_version")
FAILED_OUTCOMES = {"failure", "failed", "error", "fail", "false"}
SUCCESS_OUTCOMES = {"success", "succeeded", "ok", "true", "pass", "passed"}

SUCCESS, FAILURE, EXPECTED_MISS, RETRY_NOTICE, UNEXPECTED_CLIENT, UNKNOWN = (
    "success", "failure", "expected miss", "retry", "unexpected client error", "unknown",
)


def integrity_signal(message: str) -> str:
    return "integrity failure" if INTEGRITY.search(message) else ""


def route_of(event: Event) -> str:
    route = str(event.parameters.get("route", "")).split("?", 1)[0]
    return ROUTE_SEGMENT.sub("<id>", route)[:160]


def size_band(event: Event) -> int | None:
    """Group sizes in factor-of-four bands so jitter stays in one band and real steps do not."""
    for name in SIZE_FIELDS:
        value = event.parameters.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return int(log2(value + 1) // 2)
    return None


def workload_key(event: Event) -> tuple[str, str, int | None]:
    operation = str(event.parameters.get("operation", event.parameters.get("method", "")))[:40]
    return route_of(event), operation, size_band(event)


def status_code(event: Event) -> int | None:
    value = event.parameters.get("status_code", event.parameters.get("status"))
    try:
        code = int(value)  # type: ignore[arg-type]  # None and junk are rejected below
    except (TypeError, ValueError):
        return None
    return code if 100 <= code <= 599 else None


def change_marker(event: Event) -> str:
    return "|".join(f"{name}={event.parameters[name]}" for name in MARKER_FIELDS if event.parameters.get(name) not in (None, ""))


def _flag(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in SUCCESS_OUTCOMES:
            return True
        if lowered in FAILED_OUTCOMES:
            return False
    return None


@dataclass(frozen=True)
class Outcome:
    kind: str
    reason: str = ""
    structured: bool = False   # Reported by explicit telemetry rather than inferred from text.
    verified: bool = False     # The source independently confirmed the result.

    @property
    def adverse(self) -> bool:
        return self.kind in {FAILURE, UNEXPECTED_CLIENT}


def structured_outcome(event: Event) -> Outcome | None:
    p = event.parameters
    for name in ("exit_code", "returncode"):
        value = p.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value != 0:
            return Outcome(FAILURE, f"The process exited with code {int(value)}.", True)
    for name in ("verified", "checksum_ok", "integrity"):
        if _flag(p.get(name)) is False:
            return Outcome(FAILURE, f"The source reported {name}=false.", True)
    if p.get("expected_version") not in (None, "") and p.get("version") not in (None, "") \
            and str(p["version"]) != str(p["expected_version"]):
        return Outcome(FAILURE, f"Served version {p['version']} differs from expected {p['expected_version']}.", True)
    for name in ("outcome", "success"):
        flag = _flag(p.get(name))
        if flag is False:
            return Outcome(FAILURE, f"The source reported {name}={p[name]}.", True)
    verified = any(_flag(p.get(name)) is True for name in ("verified", "checksum_ok", "integrity"))
    succeeded = any(_flag(p.get(name)) is True for name in ("outcome", "success"))
    if succeeded or verified or any(p.get(name) == 0 for name in ("exit_code", "returncode")):
        return Outcome(SUCCESS, "", True, verified)
    return None


def interpret(event: Event, diagnostic: str, client_reference: tuple[int, int] | None) -> Outcome:
    """Classify one record as a success, failure, expected miss, retry notice or unknown.

    client_reference holds (4xx count, total) for the route's trusted history, or None if unseen.
    """
    explicit = structured_outcome(event)
    if explicit is not None:
        return explicit
    code = status_code(event)
    if code is not None and code >= 500:
        return Outcome(FAILURE, f"HTTP {code} response.")
    if code is not None and 400 <= code < 500:
        expected = event.parameters.get("expected_status")
        if expected is not None and str(expected) == str(code):
            return Outcome(EXPECTED_MISS, f"HTTP {code} is the declared expected status.")
        if client_reference is None or client_reference[1] < 8:
            return Outcome(UNKNOWN, f"HTTP {code} on a route without enough history to judge.")
        misses, total = client_reference
        if misses / total >= .2:
            return Outcome(EXPECTED_MISS, f"HTTP {code} is common on this route.")
        return Outcome(UNEXPECTED_CLIENT, f"HTTP {code} on a route that normally succeeds.")
    if diagnostic == "integrity failure" or (event.severity == "WARN" and INTEGRITY.search(event.message)):
        return Outcome(FAILURE, "The message reports corrupted or truncated data.")
    if event.severity == "WARN" and RETRY.search(event.message):
        return Outcome(RETRY_NOTICE, "The warning announces a retry.")
    if RESOURCE_BUSY.search(event.message):
        return Outcome(FAILURE, "The message reports a busy or locked resource.")
    if event.severity in ERRORS or diagnostic:
        return Outcome(FAILURE, "")
    if code is not None:
        return Outcome(SUCCESS)
    return Outcome(UNKNOWN)
