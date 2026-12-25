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
    assert [step["tool"] for step in analysis["trace"]] == ["inspect_incident", "generate_local_analysis", "retrieve_runbooks"]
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
    result, _ = model.analyze(evidence, "What happened?")
    assert result["sources"] == []
    check, _ = model.recommend(evidence[0], references)
    result.update(check)
    assert result["sources"] == ["D-1"]
    assert result["evidence"] == ["E-2", "E-1"]
    assert result["next_check"] == references[0]["text"]
    assert "401" not in json.dumps(result)
    candidate["possible_origin"] = "E-99"
    result, status = model.analyze(evidence, "What happened?")
    assert result is None and "citation validation" in status


def test_analysis_can_cite_adjacent_exception_detail(tmp_path, monkeypatch):
    store = Store(tmp_path / "data.sqlite3")
    log = tmp_path / "vite.log"
    source = store.source(log, "live", "Vite")
    log.write_text("error when starting dev server:\nError: Port 8123 is already in use\n    at Server.emit\n")
    tail(store, source, log)

    other_log = tmp_path / "other" / "vite.log"
    other_log.parent.mkdir()
    other_source = store.source(other_log, "live", "Other Vite")
    other_log.write_text("Error: Configuration file is missing\n")
    tail(store, other_source, other_log)

    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": True})
    retrieval = Retrieval(store, model, ROOT / "knowledge")

    def reply(path, body, timeout):
        payload = json.loads(body["messages"][1]["content"])
        if "checks" in payload:
            assert payload["observed_diagnostic"]["message"] == "Error: Port 8123 is already in use"
            return {"message": {"content": '{"recommended_check":"none"}'}}
        assert [row["message"] for row in payload["observed_events"]] == [
            "when starting dev server:", "Error: Port 8123 is already in use",
        ]
        diagnostic = payload["observed_events"][1]
        assert diagnostic["nearby_diagnostic"]
        assert diagnostic["id"] in body["format"]["properties"]["possible_origin"]["enum"]
        return {"message": {"content": json.dumps({
            "observation": diagnostic["id"], "possible_origin": diagnostic["id"], "recommended_check": "none",
        })}}

    monkeypatch.setattr(model, "request", reply)
    answer = Investigator(store, retrieval, model).ask("Why did Vite fail to start?", 1, "live")
    assert "Port 8123 is already in use" in answer["analysis"]["hypothesis"]
    assert {f'E-{row["id"]}' for row in answer["rows"]} >= set(answer["analysis"]["evidence"])
    assert "Port 8123 is already in use" in answer["answer"]


def test_syslog_uses_source_wall_clock_and_new_year(monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("SIGNALDECK_SYSLOG_TZ", "Asia/Kolkata")
    received = datetime.fromisoformat("2026-01-01T00:02:00+05:30").timestamp()
    event = parse("Dec 31 23:59:00 host worker: ERROR Database down", received, "fallback")
    assert event.ts == datetime.fromisoformat("2025-12-31T23:59:00+05:30").timestamp()
    explicit = parse("2026-01-01T00:00:00Z ERROR worker: Database down", received, "fallback")
    assert explicit.ts == datetime.fromisoformat("2026-01-01T00:00:00+00:00").timestamp()


@pytest.mark.parametrize("trace", ["", " trace_id=reused"])
def test_live_incidents_do_not_merge_across_sources(tmp_path, trace):
    store = Store(tmp_path / "db.sqlite3")
    for name in ("one", "two"):
        path = tmp_path / f"{name}.log"
        source = store.source(path, "live", name)
        path.write_text(f"INFO worker: Started {name}\nERROR worker: Database failed{trace}\n")
        assert tail(store, source, path) == 2
    incidents = store.rows("SELECT id FROM incidents ORDER BY id")
    assert len(incidents) == 2
    for name, row in zip(("one", "two"), incidents, strict=True):
        incident = store.incident(row["id"])
        assert len(incident["events"]) == 1
        assert [event["message"] for event in incident["context"]] == [f"Started {name}"]


def test_preceding_events_survive_later_context_flood(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    path = tmp_path / "worker.log"
    source = store.source(path, "live", "worker")
    path.write_text("2026-01-01T10:00:00Z INFO worker: Opening file\n"
                    "2026-01-01T10:00:01Z ERROR worker: Database failed\n"
                    + "2026-01-01T10:00:02Z INFO worker: Later chatter\n" * 40)
    tail(store, source, path)
    investigator = Investigator(store, None, None)
    answer = investigator.ask("What happened immediately before this incident?", 1, "live")
    assert [row["message"] for row in answer["rows"]] == ["Opening file"]


def test_sustained_latency_does_not_immediately_become_its_own_baseline(tmp_path):
    path = tmp_path / "latency.log"
    store = Store(tmp_path / "db.sqlite3")
    source = store.source(path, "live", "api")
    path.write_text("".join(json.dumps({"timestamp": 1000 + index, "service": "api", "level": "INFO",
                                         "duration_ms": duration, "message": "Request finished"}) + "\n"
                            for index, duration in enumerate([25] * 40 + [330] * 55)))
    tail(store, source, path)
    assert sum(row["verdict"] == "anomaly" for row in store.events()) == 55


def test_syslog_dst_fold_and_nonexistent_hour(monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("SIGNALDECK_SYSLOG_TZ", "America/New_York")
    received = datetime.fromisoformat("2026-11-01T01:40:00-05:00").timestamp()
    ambiguous = parse("Nov  1 01:30:00 host worker: INFO OK", received, "fallback")
    assert ambiguous.ts == datetime.fromisoformat("2026-11-01T01:30:00-05:00").timestamp()
    received = datetime.fromisoformat("2026-03-08T03:30:00-04:00").timestamp()
    missing = parse("Mar  8 02:30:00 host worker: INFO OK", received, "fallback")
    assert missing.ts == received and missing.format == "malformed syslog"


def test_tool_failure_is_traced_and_preserves_observed_evidence(tmp_path):
    class BrokenRetrieval:
        def search(self, *args, **kwargs):
            raise TimeoutError("local runtime timed out")

    store = Store(tmp_path / "db.sqlite3")
    ingest_history(store, "source.log", b"ERROR worker: Database failed\n")
    result = Investigator(store, BrokenRetrieval(), None).ask("Why did incident 1 happen?", generate=False)
    assert result["rows"][0]["message"] == "Database failed"
    assert result["trace"][-1]["status"] == "failed"
    assert "TimeoutError" in result["trace"][-1]["result"]


def test_incident_source_migration_preserves_mixed_history_without_reopening_merges(tmp_path):
    from signaldeck.store import SCHEMA

    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript(SCHEMA.replace(
                             "service TEXT NOT NULL,\n    source INTEGER REFERENCES sources(id),", "service TEXT NOT NULL,"))
        db.executemany("INSERT INTO sources(id,path,mode,label,created) VALUES(?,?,'live',?,100)",
                       [(1, "old-a", "a"), (2, "old-b", "b")])
        for event_id, source_id in ((1, 1), (2, 2), (3, 1)):
            db.execute("INSERT INTO events VALUES(?,?,?,100,100,'live','','ERROR','worker','Database down',"
                       "'line','database down','{}','',NULL,'database','text','known error',0,'')",
                       (event_id, source_id, str(event_id)))
        for incident_id in (1, 2):
            db.execute("INSERT INTO incidents VALUES(?,'live','','worker','database','database down','','Database errors',"
                       "'medium','open',100,100,1,NULL)", (incident_id,))
        db.executemany("INSERT INTO incident_events VALUES(?,?)", [(1, 1), (1, 2), (2, 3)])
    store = Store(database)
    assert [(row["id"], row["source"]) for row in store.rows("SELECT id,source FROM incidents ORDER BY id")] == [(1, None), (2, 1)]
    assert len(store.incident(1)["events"]) == 2
    source = store.rows("SELECT * FROM sources WHERE id=1")[0]
    store.ingest(source, [("new", parse("ERROR worker: Database down", 101, "worker"))])
    assert len(store.incident(1)["events"]) == 2
    assert len(store.incident(2)["events"]) == 2


def test_demo_recovery_probe_records_success(tmp_path):
    store = Store(tmp_path / "recovery.sqlite3")
    demo = Demo(store, tmp_path / "demo")
    demo.control("start")
    demo.control("trigger", "recovery")
    demo.tick()
    source = store.rows("SELECT * FROM sources")[0]
    assert tail(store, source, demo.path) == 4
    recorded = json.loads(demo.path.with_suffix(".truth").read_text())
    assert recorded["scenario"] == "recovery" and recorded["status"] == 200
    assert any(item["message"] == "Recovery probe completed" for item in store.events(mode="demo"))
    assert store.rows("SELECT id FROM incidents") == []


def test_logs_only_skips_runbooks_and_missing_diagnostics_disallow_checks(tmp_path, monkeypatch):
    store = Store(tmp_path / "db.sqlite3")
    ingest_history(store, "source.log", b"ERROR worker: Unexpected termination\n")
    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": True})

    def reply(path, body, timeout):
        controls = body["format"]["properties"]
        assert controls["possible_origin"]["enum"] == ["uncertain"]
        assert "recommended_check" not in controls
        return {"message": {"content": json.dumps({"observation": "E-1",
                "possible_origin": "uncertain", "recommended_check": "none"})}}

    monkeypatch.setattr(model, "request", reply)
    analysis, _ = model.analyze([{"id": "E-1", "service": "worker", "severity": "ERROR",
                                  "message": "Unexpected termination"}], "Why?")
    assert "uncertain" in analysis["hypothesis"] and not analysis["next_check"]
    answer = Investigator(store, None, model).ask("Why did incident 1 happen? Use logs only.")
    assert [step["tool"] for step in answer["trace"]] == ["inspect_incident", "generate_local_analysis"]
    assert answer["analysis"]["evidence"] == ["E-1"]


def test_mixed_incident_correlation_preserves_both_pair_boundaries(tmp_path):
    from scripts.evaluate_live import mixed_incidents

    report = mixed_incidents(tmp_path)
    assert report["events"] == 14
    assert report["incorrect_merges_pairs"] == report["incorrect_splits_pairs"] == 0
    assert report["unlinked_expected_events"] == 0


def test_single_diagnostic_preserves_level_and_burst_uses_history(tmp_path):
    store = Store(tmp_path / "diagnostics.sqlite3")
    source = store.source(tmp_path / "service.log", "live", "Service")
    traffic = [
        (str(i), parse(json.dumps({"timestamp": 100 + i, "level": "INFO", "service": "client",
                                  "message": "Request completed"}), 0, "client"))
        for i in range(35)
    ]
    store.ingest(source, traffic)
    for i in range(4):
        event = parse(json.dumps({"timestamp": 170+i, "level": "WARN", "service": "client",
                                   "message": "Connection refused while contacting dependency"}), 0, "client")
        store.ingest(source, [(f"diagnostic-{i}", event)])
        if i == 0:
            assert store.rows("SELECT id FROM incidents") == []
    findings = store.rows("SELECT severity,verdict FROM events WHERE ts>=170 ORDER BY ts")
    assert findings == [{"severity": "WARN", "verdict": finding} for finding in ["diagnostic"] * 3 + ["anomaly"]]


def test_model_documents_can_supply_a_check_but_cannot_change_log_cause(monkeypatch):
    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": True})
    evidence = [
        {"id": "E-1", "service": "storage", "severity": "ERROR",
         "message": "SQLite database connection refused", "trace": "request-a", "timestamp": 1},
        {"id": "E-2", "service": "gateway", "severity": "ERROR",
         "message": "Upstream error from proxy", "trace": "request-a", "timestamp": 2},
    ]
    def reply(path, body, timeout):
        controls = body["format"]["properties"]
        payload = json.loads(body["messages"][1]["content"])
        if "possible_origin" in controls:
            assert controls["possible_origin"]["enum"] == ["uncertain", "E-1"]
            assert set(payload) == {"question", "observed_events"}
            response = {"observation": "E-2", "possible_origin": "E-1"}
        else:
            assert set(controls) == {"recommended_check"}
            assert payload["observed_diagnostic"]["id"] == "E-1"
            response = {"possible_origin": "E-2", "recommended_check": "D-1:1"}
        return {"message": {"content": json.dumps(response)}}

    monkeypatch.setattr(model, "request", reply)
    analysis, _ = model.analyze(evidence, "Why did this fail?")
    check, _ = model.recommend(evidence[0], [{"id": "D-1", "text": "Check the database listening address."}])
    analysis.update(check)
    assert analysis["cause_event_id"] == "E-1"
    assert analysis["next_check"] == "Check the database listening address."
    assert analysis["sources"] == ["D-1"]
