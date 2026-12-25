import hashlib
import json
from datetime import UTC
from pathlib import Path

import pytest

from scripts.adaptive_scenarios import START, scenarios
from signaldeck.adaptive import AdaptiveContexts
from signaldeck.parsing import parse
from signaldeck.store import Store
from signaldeck.workload import (
    EXPECTED_MISS,
    FAILURE,
    RETRY_NOTICE,
    SUCCESS,
    UNEXPECTED_CLIENT,
    UNKNOWN,
    interpret,
    workload_key,
)

ROOT = Path(__file__).resolve().parents[1]
# The previous detectors are the rollback options and must not change.
FROZEN = {
    "live_features.py": "rolling detector",
    "detection.py": "legacy statistical detector",
}


def run(name, arm="adaptive"):
    rows = scenarios()[name]
    return rows, ingest([line for line, _ in rows], arm)


def ingest(lines, arm, tmp=None):
    import tempfile
    folder = Path(tmp or tempfile.mkdtemp(prefix="signaldeck-adaptive-test-"))
    store = Store(folder / "test.sqlite3", live_detector=arm)
    source = store.source(folder / "svc.log", "live", "svc")
    records, observed = [], START
    for index, line in enumerate(lines):
        event = parse(line, observed, "svc")
        observed = event.ts
        records.append((f"k{index}", event))
    for offset in range(0, len(records), 500):
        store.ingest(source, records[offset:offset + 500])
    linked = {row["event"] for row in store.rows("SELECT event FROM incident_events")}
    rows = store.rows("SELECT id,trace,verdict,reason,parameters FROM events ORDER BY id")
    return store, {row["trace"]: (row["verdict"], row["id"] in linked, row["reason"]) for row in rows}


def phase_flags(rows, verdicts, phase):
    flags = [verdicts[label.trace][0] == "anomaly" or verdicts[label.trace][1] for _, label in rows if label.phase == phase]
    return sum(flags), len(flags)


def test_rollback_detectors_are_unchanged():
    digests = json.loads((ROOT / "tests" / "frozen_detectors.json").read_text())
    for name in FROZEN:
        assert hashlib.sha256((ROOT / "signaldeck" / name).read_bytes()).hexdigest() == digests[name], name


def test_detector_selection_and_attribution(tmp_path, monkeypatch):
    from signaldeck.app import create_app
    with pytest.raises(ValueError):
        Store(tmp_path / "bad.sqlite3", live_detector="unknown")
    monkeypatch.setenv("SIGNALDECK_LIVE_DETECTOR", "adaptive")
    app = create_app(tmp_path / "adaptive")
    assert app.state.store.detector == "adaptive" and app.state.store.live_contexts is None
    store, _ = ingest([json.dumps({"timestamp": START, "level": "INFO", "message": "ok"})], "adaptive", tmp_path)
    assert json.loads(store.rows("SELECT parameters FROM events")[0]["parameters"])["detector"] == "adaptive-1"
    monkeypatch.setenv("SIGNALDECK_LIVE_DETECTOR", "rolling")
    assert create_app(tmp_path / "rolling").state.store.live_contexts is not None


def test_native_http_access_lines_are_structured():
    python = parse('127.0.0.1 - - [25/Dec/2026 14:39:28] "GET /release?request_id=http-7 HTTP/1.1" 404 -', 0, "web")
    assert (python.format, python.severity, python.trace) == ("HTTP access", "INFO", "http-7")
    assert python.parameters["route"] == "/release" and python.parameters["status"] == 404
    assert python.parameters["severity_source"] == "derived"
    combined = parse('10.0.0.1 - - [10/Oct/2000:13:55:36 -0700] "POST /api HTTP/1.0" 503 2326 "-" "curl" 0.120', 0, "web")
    assert (combined.severity, combined.ts, combined.duration, combined.parameters["bytes"]) == ("ERROR", 971211336.0, 120.0, 2326)


def test_structured_telemetry_fields_are_kept():
    event = parse(json.dumps({"level": "INFO", "message": "done", "exit_code": 2, "bytes": 10, "release": "4",
                              "verified": False, "operation": "export"}), 0, "svc")
    assert {key: event.parameters[key] for key in ("exit_code", "bytes", "release", "verified", "operation")} == {
        "exit_code": 2, "bytes": 10, "release": "4", "verified": False, "operation": "export"}


@pytest.mark.parametrize(("fields", "reference", "kind"), [
    ({"status": 503}, None, FAILURE),
    ({"status": 404}, (0, 40), UNEXPECTED_CLIENT),
    ({"status": 404}, (30, 40), EXPECTED_MISS),
    ({"status": 404}, None, UNKNOWN),
    ({"status": 404, "expected_status": 404}, (0, 40), EXPECTED_MISS),
    ({"status": 200, "version": "7", "expected_version": "8"}, None, FAILURE),
    ({"exit_code": 1}, None, FAILURE),
    ({"exit_code": 0, "verified": True}, None, SUCCESS),
    ({"level": "WARN", "message": "gzip: a.gz: unexpected end of file"}, None, FAILURE),
    ({"level": "WARN", "message": "upstream busy, retrying in 2 s"}, None, RETRY_NOTICE),
    ({"level": "WARN", "message": "cache warm-up slower than usual"}, None, UNKNOWN),
])
def test_outcomes_are_interpreted_in_context(fields, reference, kind):
    event = parse(json.dumps({"level": "INFO", "message": "request", "route": "/r", **fields}), 0, "svc")
    assert interpret(event, "", reference).kind == kind


def test_workload_key_separates_sizes_routes_and_operations():
    def key(**fields):
        return workload_key(parse(json.dumps({"level": "INFO", "message": "m", **fields}), 0, "svc"))
    assert key(route="/encode", bytes=8_200) == key(route="/encode", bytes=8_000)
    assert key(route="/encode", bytes=8_200) != key(route="/encode", bytes=6_200_000)
    assert key(route="/items/183") == key(route="/items/7")
    assert key(route="/r", operation="read") != key(route="/r", operation="export")


@pytest.mark.parametrize("name", ["size step", "new route", "new operation", "traffic doubling",
                                  "release with slower healthy path", "prolonged normal traffic"])
def test_legitimate_changes_and_normal_traffic_raise_nothing(name):
    rows, (_, verdicts) = run(name)
    false = [label for _, label in rows if not label.failed and (verdicts[label.trace][0] == "anomaly" or verdicts[label.trace][1])]
    assert not false


@pytest.mark.parametrize(("name", "phase", "limit"), [
    ("size step", "large artifacts", 8), ("new route", "new route", 8), ("new operation", "export operation", 8),
    # A marker-backed shift needs a 30 s failure-free dwell: about 120 events at 4/s.
    ("release with slower healthy path", "release 2", 160),
])
def test_legitimate_changes_finish_adapting(name, phase, limit):
    rows, (_, verdicts) = run(name)
    shifted = [verdicts[label.trace][0] for _, label in rows if label.phase == phase]
    assert shifted.count("workload shift") <= limit
    assert set(shifted[limit:]) <= {"normal"}


def test_rolling_detector_still_flags_the_size_step_for_comparison():
    rows, (_, verdicts) = run("size step", "rolling")
    assert phase_flags(rows, verdicts, "large artifacts")[0] > 1000


@pytest.mark.parametrize(("name", "phase"), [
    ("sustained regression", "slower with no change marker"),
    ("regression after release with errors", "release 2 slower with errors"),
])
def test_sustained_regressions_are_not_learned_away(name, phase):
    rows, (store, verdicts) = run(name)
    flagged, total = phase_flags(rows, verdicts, phase)
    assert flagged >= .99 * total
    items = [label for _, label in rows if label.phase == phase]
    final_third = [label for label in items if label.ts >= items[0].ts + (items[-1].ts - items[0].ts) * 2 / 3]
    assert all(verdicts[label.trace][0] == "anomaly" for label in final_third if verdicts[label.trace][0] != "known error")
    assert store.rows("SELECT count(DISTINCT incident) AS n FROM incident_events")[0]["n"] <= 2


@pytest.mark.parametrize(("name", "phase", "minimum"), [
    ("5xx burst", "upstream returns 503", .9),
    ("required 404 vs optional 404", "required artifact missing", .9),
    ("CRC error burst", "CRC failures", 1),
    ("truncated WARN burst", "truncated streams", .9),
    ("nonzero exit codes", "failing jobs", 1),
    ("isolated failure", "single failure", 1),
    ("stale content with version telemetry", "stale artifact served", 1),
])
def test_sudden_failures_are_detected(name, phase, minimum):
    rows, (_, verdicts) = run(name)
    flagged, total = phase_flags(rows, verdicts, phase)
    expected = sum(label.failed for _, label in rows if label.phase == phase)
    assert flagged >= minimum * expected and flagged <= total
    # Expected optional 404s and healthy phases stay quiet.
    assert not [label for _, label in rows if not label.failed and (verdicts[label.trace][0] == "anomaly" or verdicts[label.trace][1])]


def test_unobservable_failure_is_not_fabricated():
    rows, (_, verdicts) = run("stale content without telemetry")
    assert phase_flags(rows, verdicts, "stale artifact served")[0] == 0


def test_operator_acceptance_adapts_a_sustained_shift_and_is_recorded(tmp_path):
    lines = [line for line, _ in scenarios()["sustained regression"]]
    store, _ = ingest(lines[:700], "adaptive", tmp_path)
    source = store.rows("SELECT id FROM sources")[0]["id"]
    assert store.accept_baseline(source, "svc") == 1
    assert store.rows("SELECT action,keys FROM baseline_events") == [{"action": "accept", "keys": 1}]
    contexts = store.adaptive
    later = [parse(line, 0, "svc") for line in lines[700:760]]
    decisions = [contexts.observe(source, event, "", ("normal", 0.0, "")).verdict for event in later]
    assert "anomaly" not in decisions[8:]


def test_live_access_log_404_burst_survives_precise_fallback_times(tmp_path):
    """http.server error lines and whole-second access lines must not hide a burst as late events."""
    from datetime import datetime
    lines, ts = [], START
    for index in range(600):
        missing = 400 <= index < 440 and index % 17
        path, status = ("/optional", 404) if index % 17 == 0 else ("/release", 404 if missing else 200)
        stamp = datetime.fromtimestamp(ts, UTC).strftime("%d/%b/%Y:%H:%M:%S +0000")
        if status == 404:
            lines.append(f"127.0.0.1 - - [{stamp}] code 404, message File not found")
        lines.append(f'127.0.0.1 - - [{stamp}] "GET {path}?request_id=r{index} HTTP/1.1" {status} -')
        ts += .1
    assert parse(lines[0], 0, "web").format == "HTTP access"
    _, verdicts = ingest(lines, "adaptive", tmp_path)
    missing = [f"r{i}" for i in range(400, 440) if i % 17]
    assert sum(verdicts[trace][0] == "anomaly" for trace in missing) >= .85 * len(missing)
    assert not [trace for trace, (verdict, *_) in verdicts.items() if verdict == "anomaly" and trace not in missing]


def test_late_events_do_not_borrow_future_reference():
    contexts = AdaptiveContexts()
    event = parse(json.dumps({"timestamp": START + 10, "level": "INFO", "message": "m", "duration_ms": 5}), 0, "svc")
    early = parse(json.dumps({"timestamp": START + 7, "level": "INFO", "message": "m", "duration_ms": 5}), 0, "svc")
    assert contexts.observe(1, event, "", ("normal", 0.0, "")) is not None
    assert contexts.observe(1, early, "", ("normal", 0.0, "")) is None


def test_adaptive_state_resets_after_rolled_back_batch(tmp_path, monkeypatch):
    from signaldeck import store as store_module
    database = store_module.Store(tmp_path / "rollback.db", live_detector="adaptive")
    source = database.source(tmp_path / "service.log", "live", "Service")
    assert database.ingest(source, [("a", parse("INFO api: ready", 0, "test"))]) == 1

    def fail(*args, **kwargs):
        raise RuntimeError("abort transaction")
    monkeypatch.setattr(store_module, "correlate", fail)
    with pytest.raises(RuntimeError):
        database.ingest(source, [("b", parse("ERROR api: connection refused", 0, "test"))])
    assert not database.adaptive.histories
