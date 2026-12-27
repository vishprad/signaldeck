"""HTTP contract of each router in signaldeck/api: status codes, validation and side effects."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from signaldeck.app import create_app

START = 1_790_000_000.0


def record(index, level="INFO", message="request finished", **fields):
    return json.dumps({"timestamp": START + index, "level": level, "service": "orders",
                       "message": message, "request_id": f"r{index}", **fields})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDECK_MODEL", "api-test-offline")
    with TestClient(create_app(tmp_path / "data")) as test_client:
        yield test_client


@pytest.fixture
def imported(client):
    """A historical import with one database error burst, which opens one incident."""
    lines = [record(i) for i in range(30)]
    lines += [record(30 + i, "ERROR", "SQLite database connection failed: database is locked") for i in range(3)]
    response = client.post("/api/import", files={"file": ("orders.jsonl", "\n".join(lines).encode())})
    assert response.status_code == 201
    return response.json()


# -- system --------------------------------------------------------------------
def test_status_reports_runtime_and_detector(client):
    body = client.get("/api/status").json()
    assert set(body) == {"demo", "replay", "ollama", "live_detector", "live_sources", "public_demo"}
    assert body["live_detector"] == "adaptive" and body["live_sources"] == 0 and body["public_demo"] is False


@pytest.mark.parametrize("minutes, code", [(15, 200), (1440, 200), (14, 422), (1441, 422)])
def test_dashboard_validates_window(client, minutes, code):
    assert client.get(f"/api/dashboard?minutes={minutes}").status_code == code


def test_dashboard_counts_imported_events(client, imported):
    body = client.get("/api/dashboard?mode=historical&minutes=1440").json()
    assert body["events"] == 33 and body["errors"] == 3 and body["open_incidents"] == 1
    assert len(body["chart"]) == 30


def test_evaluation_lists_every_metric_file(client):
    body = client.get("/api/evaluation").json()
    assert {"ml", "rag", "system", "live", "investigation", "job_models", "adaptive_detection", "fresh_holdout"} == set(body)


def test_change_version_increases_on_writes(client, imported):
    store = client.app.state.store
    before = store.change_version()
    store.mark_changed()
    assert store.change_version() == before + 1


# -- sources -------------------------------------------------------------------
def test_add_live_source_and_pause_it(client, tmp_path):
    log = tmp_path / "app.log"
    log.write_text("")
    created = client.post("/api/sources", json={"path": str(log), "label": "App"})
    assert created.status_code == 201 and created.json()["label"] == "App"
    source_id = created.json()["id"]
    assert client.patch(f"/api/sources/{source_id}", json={"active": False}).json() == {"active": False}
    listed = client.get("/api/sources").json()
    assert listed[0]["active"] == 0 and listed[0]["state"] == "paused" and "signals" in listed[0]


def test_source_label_defaults_to_file_name(client, tmp_path):
    log = tmp_path / "payments.log"
    log.write_text("")
    assert client.post("/api/sources", json={"path": str(log)}).json()["label"] == "payments"


@pytest.mark.parametrize("path, code", [("/nonexistent/app.log", 422), ("", 422)])
def test_add_source_rejects_missing_paths(client, path, code):
    assert client.post("/api/sources", json={"path": path}).status_code == code


def test_add_source_rejects_data_folder_and_overlaps(client, tmp_path):
    assert client.post("/api/sources", json={"path": str(tmp_path / "data")}).status_code == 422
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "a.log").write_text("")
    assert client.post("/api/sources", json={"path": str(folder / "a.log")}).status_code == 201
    response = client.post("/api/sources", json={"path": str(folder)})
    assert response.status_code == 409 and "overlapping" in response.json()["detail"]


def test_pause_requires_a_live_source(client, imported):
    assert client.patch(f"/api/sources/{imported['source_id']}", json={"active": False}).status_code == 404
    assert client.patch("/api/sources/9999", json={"active": False}).status_code == 404


def test_import_rejects_empty_binary_and_oversized_files(client):
    assert client.post("/api/import", files={"file": ("empty.log", b"  \n")}).status_code == 422
    assert client.post("/api/import", files={"file": ("binary.log", b"a\0b")}).status_code == 422
    oversized = b"x" * (5 * 1024 * 1024 + 1)
    assert client.post("/api/import", files={"file": ("big.log", oversized)}).status_code == 413


def test_import_is_idempotent(client, imported):
    again = client.post("/api/import", files={"file": ("orders.jsonl", "\n".join(
        [record(i) for i in range(30)] + [record(30 + i, "ERROR", "SQLite database connection failed: database is locked")
                                          for i in range(3)]).encode())})
    assert again.json() == {"source_id": imported["source_id"], "inserted": 0}


# -- playback --------------------------------------------------------------------
def test_demo_validates_actions(client):
    assert client.post("/api/demo", json={"action": "explode"}).status_code == 422
    assert client.post("/api/demo", json={"action": "trigger", "scenario": "database"}).status_code == 409


def test_demo_start_and_stop_update_status(client):
    assert client.post("/api/demo", json={"action": "start"}).status_code == 200
    assert client.get("/api/status").json()["demo"]["active"] is True
    client.post("/api/demo", json={"action": "stop"})
    assert client.get("/api/status").json()["demo"]["active"] is False


def test_replay_validates_source_and_speed(client, imported):
    assert client.post("/api/replay", json={"source_id": 9999, "speed": 5}).status_code == 409
    assert client.post("/api/replay", json={"source_id": imported["source_id"], "speed": 0}).status_code == 422
    started = client.post("/api/replay", json={"source_id": imported["source_id"], "speed": 100})
    assert started.status_code == 200 and started.json()["total"] == 33


# -- logs ------------------------------------------------------------------------
def test_logs_paginate_with_a_cursor(client, imported):
    first = client.get("/api/logs?limit=10").json()
    second = client.get(f"/api/logs?limit=10&before={first[-1]['ts']},{first[-1]['id']}").json()
    assert len(first) == len(second) == 10
    assert first[-1]["ts"] > second[0]["ts"]
    assert not {row["id"] for row in first} & {row["id"] for row in second}


def test_logs_filter_by_severity_and_text(client, imported):
    errors = client.get("/api/logs?severity=ERROR").json()
    assert len(errors) == 3 and all(row["severity"] == "ERROR" for row in errors)
    assert len(client.get("/api/logs?q=database%20is%20locked").json()) == 3


@pytest.mark.parametrize("query", ["before=nonsense", "before=1,x", "limit=0", "limit=201", "mode=everything"])
def test_logs_reject_invalid_parameters(client, query):
    assert client.get(f"/api/logs?{query}").status_code == 422


# -- incidents -------------------------------------------------------------------
def test_incident_search_by_id_text_and_filters(client, imported):
    incident = client.get("/api/incidents").json()[0]
    for q in (f"INC-{incident['id']:04d}", str(incident["id"]), "orders", "Database"):
        assert [row["id"] for row in client.get(f"/api/incidents?q={q}").json()] == [incident["id"]]
    assert client.get("/api/incidents?q=nomatch").json() == []
    assert client.get("/api/incidents?status=resolved").json() == []
    assert client.get("/api/incidents?severity=urgent").status_code == 422


def test_incident_detail_status_and_report(client, imported):
    incident_id = client.get("/api/incidents").json()[0]["id"]
    detail = client.get(f"/api/incidents/{incident_id}").json()
    assert len(detail["events"]) == 3 and "context" in detail
    updated = client.patch(f"/api/incidents/{incident_id}", json={"status": "resolved"})
    assert updated.status_code == 200 and updated.json()["status"] == "resolved"
    assert client.patch(f"/api/incidents/{incident_id}", json={"status": "closed"}).status_code == 422
    report = client.get(f"/api/incidents/{incident_id}/report")
    assert report.headers["content-disposition"] == f'attachment; filename="incident-{incident_id}.json"'


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/incidents/9999"), ("PATCH", "/api/incidents/9999"),
    ("POST", "/api/incidents/9999/accept-baseline"), ("GET", "/api/incidents/9999/similar"),
    ("GET", "/api/incidents/9999/report"),
])
def test_missing_incidents_return_404(client, method, path):
    body = {"status": "open"} if method == "PATCH" else None
    assert client.request(method, path, json=body).status_code == 404


def test_accept_baseline_requires_a_live_incident(client, imported):
    incident_id = client.get("/api/incidents").json()[0]["id"]
    response = client.post(f"/api/incidents/{incident_id}/accept-baseline")
    assert response.status_code == 409 and "live" in response.json()["detail"]


def test_similar_incidents_answer_offline(client, imported):
    incident_id = client.get("/api/incidents").json()[0]["id"]
    assert client.get(f"/api/incidents/{incident_id}/similar").status_code == 200


# -- assistant -------------------------------------------------------------------
def test_assistant_answers_from_logs_offline(client, imported):
    body = client.post("/api/assistant", json={"question": "Which service generated the most errors?"}).json()
    assert body["answer"] and body["trace"]


@pytest.mark.parametrize("payload", [{"question": ""}, {"question": "x" * 501}, {"question": "hi", "incident_id": 0},
                                     {"question": "hi", "mode": "everything"}])
def test_assistant_validates_input(client, payload):
    assert client.post("/api/assistant", json=payload).status_code == 422


def test_assistant_reports_a_busy_database_as_503(client, monkeypatch):
    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(client.app.state.services.investigator, "ask", busy)
    assert client.post("/api/assistant", json={"question": "hi"}).status_code == 503


# -- middleware ------------------------------------------------------------------
@pytest.mark.parametrize("origin, code", [("http://127.0.0.1:5173", 200), ("http://localhost:8123", 200),
                                          ("https://example.com", 403), ("null", 403)])
def test_only_local_origins_are_allowed(client, origin, code):
    assert client.get("/api/status", headers={"origin": origin}).status_code == code


def test_request_size_limits(client):
    response = client.post("/api/sources", content=b"{}", headers={"content-length": "40000", "content-type": "application/json"})
    assert response.status_code == 413
    response = client.post("/api/sources", content=b"{}", headers={"content-length": "12abc", "content-type": "application/json"})
    assert response.status_code == 413


def test_unknown_hosts_are_rejected(client):
    assert client.get("/api/status", headers={"host": "attacker.example"}).status_code == 400


# -- public demo mode ------------------------------------------------------------
@pytest.fixture
def public(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDECK_MODEL", "api-test-offline")
    monkeypatch.setenv("SIGNALDECK_PUBLIC_DEMO", "1")
    monkeypatch.setenv("SIGNALDECK_ALLOWED_HOSTS", "demo.example.com")
    with TestClient(create_app(tmp_path / "data"), base_url="https://demo.example.com") as test_client:
        yield test_client


def test_public_demo_needs_an_allowed_host(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDECK_PUBLIC_DEMO", "1")
    monkeypatch.delenv("SIGNALDECK_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    with pytest.raises(ValueError, match="SIGNALDECK_ALLOWED_HOSTS"):
        create_app(tmp_path / "data")


def test_public_demo_turns_off_server_file_access(public, tmp_path):
    log = tmp_path / "app.log"
    log.write_text("hello\n")
    assert public.get("/api/status").json()["public_demo"] is True
    assert public.post("/api/sources", json={"path": str(log)}).status_code == 403
    assert public.patch("/api/sources/1", json={"active": False}).status_code == 403
    assert public.post("/api/import", files={"file": ("a.log", b"hello")}).status_code == 403
    assert public.post("/api/replay", json={"source_id": 1, "speed": 10}).status_code == 403
    assert [row["mode"] for row in public.get("/api/sources").json()] == ["demo"]


def test_public_demo_keeps_the_demo_and_assistant(public):
    assert public.post("/api/demo", json={"action": "start"}).json()["active"] is True
    assert public.post("/api/assistant", json={"question": "How many errors?"}).status_code == 200


def test_public_demo_accepts_its_own_host_and_origin_only(public):
    assert public.get("/api/status", headers={"origin": "https://demo.example.com"}).status_code == 200
    assert public.get("/api/status", headers={"origin": "https://other.example"}).status_code == 403
    assert public.get("/api/status", headers={"host": "other.example"}).status_code == 400


def test_public_demo_rate_limits_writes_per_visitor(public):
    visitor = {"x-forwarded-for": "203.0.113.9, 10.0.0.1"}
    codes = [public.post("/api/demo", json={"action": "stop"}, headers=visitor).status_code for _ in range(41)]
    assert 429 not in codes[:40] and codes[40] == 429
    other = {"x-forwarded-for": "198.51.100.4"}
    assert public.post("/api/demo", json={"action": "stop"}, headers=other).status_code != 429
    assert public.get("/api/status", headers=visitor).status_code == 200


def test_public_demo_starts_its_own_traffic(public):
    assert public.get("/api/status").json()["demo"]["active"] is True


def test_seeded_demo_runs_one_database_failure(tmp_path):
    import asyncio

    from signaldeck.app import build_services, seed_public_demo
    services = build_services(tmp_path / "seed")
    asyncio.run(seed_public_demo(services.demo, services.store, delay=0))
    assert services.demo.active and services.demo.scenario == "database"
