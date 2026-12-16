import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from signaldeck.app import create_app
from signaldeck.assistant import Investigator
from signaldeck.demo import Demo, Replay
from signaldeck.ingestion import ingest_history, tail
from signaldeck.parsing import parse
from signaldeck.retrieval import LocalModel, Retrieval
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]


def wait_for(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.08)
    raise AssertionError("Condition did not become true")


def test_parser_variants_and_redaction():
    now = 1797425000.0
    event = parse('{"message":"Opened job 47","password":"test-secret","level":"warning","service":"worker","duration_ms":42,"trace_id":"r47"}', now, "fallback")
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


def test_persistent_tailing_rotation_and_copy_truncation(tmp_path):
    path = tmp_path / "app.log"
    path.write_bytes(b"INFO gateway: Ready\nERROR gateway: database")
    store = Store(tmp_path / "data.sqlite3")
    source = store.source(path, "live", "app")
    assert tail(store, source, path) == 1
    assert tail(Store(store.path), source, path) == 0
    with path.open("ab") as handle:
        handle.write(b" unavailable\n")
    assert tail(Store(store.path), source, path) == 1
    moved = path.with_name("app.log.1")
    path.rename(moved)
    with moved.open("ab") as handle:
        handle.write(b"INFO gateway: rotated final message\n")
    path.write_text("INFO gateway: replacement file\n")
    assert tail(store, source, path) == 1
    path.write_text("INFO gateway: copy truncate then a longer replacement\n")
    assert tail(store, source, path) == 1
    messages = {row["message"] for row in store.events()}
    assert messages == {"Ready", "database unavailable", "rotated final message",
                        "replacement file", "copy truncate then a longer replacement"}


def test_oversized_partial_line_does_not_block_future_events(tmp_path):
    path = tmp_path / "stream.log"
    path.write_bytes(b"x" * 140_000 + b"\nINFO stream: saved\n")
    store = Store(tmp_path / "data.sqlite3")
    source = store.source(path, "live", "stream")
    assert tail(store, source, path) == 0
    assert tail(store, source, path) == 1
    assert [event["message"] for event in store.events()] == ["saved"]


def test_demo_correlates_new_request_ids_and_retains_truth(tmp_path):
    store = Store(tmp_path / "data.sqlite3")
    demo = Demo(store, tmp_path / "demo")
    demo.control("start")
    source = store.rows("SELECT * FROM sources")[0]
    for scenario in [""] * 12 + ["database"] * 5:
        if scenario:
            demo.control("trigger", scenario)
        demo.next_tick = 0
        demo.tick()
        tail(store, source, demo.path)
    incidents = store.rows("SELECT * FROM incidents")
    assert len(incidents) == 1
    incident = store.incident(incidents[0]["id"])
    assert incident["count"] == 15
    assert {event["service"] for event in incident["events"]} == {"orders-db", "orders", "gateway"}
    assert len({event["trace"] for event in incident["events"]}) == 5
    assert all(row["mode"] == "demo" for row in incident["events"])
    ground_truth = [json.loads(row) for row in demo.path.with_suffix(".truth").read_text().splitlines()]
    assert sum(row["status"] == 503 for row in ground_truth) == 5
    assert not any("scenario" in row["raw"] for row in incident["events"])


def test_anomaly_warmup_and_known_errors(tmp_path):
    source_path = tmp_path / "feed.log"
    store = Store(tmp_path / "data.sqlite3")
    source = store.source(source_path, "live", "app")
    lines = [json.dumps({"timestamp": 100 + i, "service": "worker", "level": "INFO", "duration_ms": 10,
                         "message": "Completed request"}) for i in range(12)]
    lines.extend([
        json.dumps({"timestamp": 130, "service": "worker", "level": "WARN", "duration_ms": 380, "message": "Slow request"}),
        json.dumps({"timestamp": 131, "service": "other", "level": "ERROR", "message": "Database failed"}),
    ])
    source_path.write_text("\n".join(lines) + "\n")
    tail(store, source, source_path)
    rows = store.events()
    assert rows[0]["verdict"] == "known error"
    assert rows[1]["verdict"] == "anomaly" and rows[1]["score"] > 6
    assert all(row["verdict"] == "normal" for row in rows[2:])
    assert len(store.rows("SELECT * FROM incidents")) == 2


def test_upload_duplicates_and_replay_preserves_chronology(tmp_path):
    store = Store(tmp_path / "data.sqlite3")
    data = b"2026-11-01T09:01:00Z INFO worker: Ready\n2026-11-01T09:01:10Z ERROR worker: Database down"
    imported = ingest_history(store, "x.log", data)
    assert imported["inserted"] == 2
    assert ingest_history(store, "same.log", data)["inserted"] == 0
    replay = Replay(store)
    replay.start(imported["source_id"], 100)
    replay.clock -= 1
    replay.tick()
    assert not replay.snapshot()["active"]
    assert [row["ts"] for row in store.events(mode="replay")] == [row["ts"] for row in store.events(mode="historical")]


def test_natural_language_calls_read_only_tools_offline(tmp_path, monkeypatch):
    store = Store(tmp_path / "data.sqlite3")
    ingest_history(store, "sample.log", b"ERROR orders-db: SQLite database failed to open file\nINFO orders: request served")
    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": False})
    retrieval = Retrieval(store, model, ROOT / "knowledge")
    agent = Investigator(store, retrieval, model)
    answer = agent.ask("How many database errors occurred?")
    assert answer["rows"] == [{"matches": 1}]
    assert answer["trace"][0]["tool"] == "calculate_event_statistics"
    assert answer["query"]["parameters"] == ["database"]
    analysis = agent.ask("Explain incident 1")
    assert [step["tool"] for step in analysis["trace"]] == ["inspect_incident", "retrieve_runbooks", "generate_local_analysis"]
    assert "unavailable" in analysis["generation"]
    assert analysis["sources"][0]["heading"] == "Opening a database file"
    assert analysis["analysis"] is None
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        store.rows("DELETE FROM events")


def test_api_live_monitoring_and_source_pause(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDECK_MODEL", "nonexistent-test-model")
    watched = tmp_path / "live"
    watched.mkdir()
    path = watched / "test.log"
    path.write_text("INFO worker: ready\n")
    with TestClient(create_app(tmp_path / "data")) as client:
        response = client.post("/api/sources", json={"path": str(watched)})
        assert response.status_code == 201
        source = response.json()
        wait_for(lambda: client.get("/api/logs?mode=live").json())
        with path.open("a") as output:
            output.write("ERROR worker: database owner cannot open file\n")
        incidents = wait_for(lambda: client.get("/api/incidents?mode=live").json())
        detail = client.get(f'/api/incidents/{incidents[0]["id"]}').json()
        assert detail["events"][0]["severity"] == "ERROR"
        assert detail["context"][0]["message"] == "ready"
        assert client.get("/api/dashboard?minutes=15").json()["events"] == 2
        assert client.patch(f'/api/sources/{source["id"]}', json={"active": False}).status_code == 200
        assert client.post("/api/sources", json={"path": str(path)}).status_code == 409
        assert client.post("/api/demo", headers={"Origin": "https://outside.example"}, json={"action": "start"}).status_code == 403
        uploaded = client.post("/api/import", files={"file": ("demo.log", b"WARN app: historical warning", "text/plain")})
        assert uploaded.json()["inserted"] == 1


def test_llm_surfaces_only_observed_events_and_verified_checks(monkeypatch):
    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": True})
    evidence = [
        {"id": "E-1", "service": "db", "severity": "ERROR", "message": "SQLite database is unavailable"},
        {"id": "E-2", "service": "gateway", "severity": "WARN", "message": "Request completed"},
    ]
    references = [{"id": "D-1", "title": "SQLite", "text": "Check the configured SQLite path."}]
    candidate = {"observation": "E-2", "possible_origin": "E-1", "recommended_check": "D-1:1"}

    def response(*args, **kwargs):
        return {"message": {"content": json.dumps({**candidate, "fabricated": "HTTP 401"})}}

    monkeypatch.setattr(model, "request", response)
    result, _ = model.analyze(evidence, references, "What happened?")
    assert result["sources"] == ["D-1"]
    assert result["evidence"] == ["E-2", "E-1"]
    assert result["next_check"] == references[0]["text"]
    assert "401" not in json.dumps(result)
    candidate["possible_origin"] = "E-99"
    result, status = model.analyze(evidence, references, "What happened?")
    assert result is None and "citation validation" in status
