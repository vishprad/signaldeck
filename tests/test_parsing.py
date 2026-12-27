"""Log line parsing, redaction and timestamp handling."""
import json

from signaldeck.parsing import parse


def test_parser_variants_and_redaction():
    now = 1797425000.0
    event = parse('{"message":"Opened job 47","password":"test-secret","level":"warning","service":"worker",'
                  '"duration_ms":42,"trace_id":"r47"}', now, "fallback")
    assert event.severity == "WARN"
    assert event.duration == 42
    assert event.trace == "r47"
    assert event.template == "opened job <number>"
    assert "test-secret" not in event.raw
    assert json.loads(event.raw)["password"] == "[REDACTED]"
    alternative = parse("2026-12-16T10:00:00Z ERROR worker: Opened job 482", now, "fallback")
    assert alternative.template == event.template
    assert alternative.ts == 1797415200
    logger = parse("Dec 16 11:00:12 mac kernel[345]: WARN Disk is nearly full", now, "fallback")
    assert (logger.format, logger.service, logger.severity) == ("syslog", "kernel", "WARN")
    assert parse("Feb 31 01:00:00 mac kernel: impossible", now, "test").format == "malformed syslog"
    assert parse('{"bad object', now, "test").severity == "UNKNOWN"
    assert parse("ERROR svc: token=private", now, "test").raw.endswith("[REDACTED]")


def test_syslog_uses_source_wall_clock_and_new_year(monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("SIGNALDECK_SYSLOG_TZ", "Asia/Kolkata")
    received = datetime.fromisoformat("2026-01-01T00:02:00+05:30").timestamp()
    event = parse("Dec 31 23:59:00 host worker: ERROR Database down", received, "fallback")
    assert event.ts == datetime.fromisoformat("2025-12-31T23:59:00+05:30").timestamp()
    explicit = parse("2026-01-01T00:00:00Z ERROR worker: Database down", received, "fallback")
    assert explicit.ts == datetime.fromisoformat("2026-01-01T00:00:00+00:00").timestamp()


def test_syslog_dst_fold_and_nonexistent_hour(monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("SIGNALDECK_SYSLOG_TZ", "America/New_York")
    received = datetime.fromisoformat("2026-11-01T01:40:00-05:00").timestamp()
    ambiguous = parse("Nov  1 01:30:00 host worker: INFO OK", received, "fallback")
    assert ambiguous.ts == datetime.fromisoformat("2026-11-01T01:30:00-05:00").timestamp()
    received = datetime.fromisoformat("2026-03-08T03:30:00-04:00").timestamp()
    missing = parse("Mar  8 02:30:00 host worker: INFO OK", received, "fallback")
    assert missing.ts == received and missing.format == "malformed syslog"
