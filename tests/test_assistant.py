"""Assistant tools, evidence rules and local-model guards."""
import json
import sqlite3

import pytest

from signaldeck.assistant import Investigator
from signaldeck.ingestion import ingest_history, tail
from signaldeck.retrieval import LocalModel, Retrieval
from signaldeck.store import Store
from tests.conftest import ROOT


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


def recent_store(tmp_path, monkeypatch):
    """Recent orders traffic plus a database error burst on orders-db, which opens one incident."""
    import time
    now = time.time() - 120
    rows = [json.dumps({"timestamp": now + i, "level": "INFO", "service": "orders", "message": "request finished"})
            for i in range(30)]
    rows += [json.dumps({"timestamp": now + 30 + i, "level": "ERROR", "service": "orders-db",
                         "message": "SQLite database connection failed: database is locked"}) for i in range(3)]
    store = Store(tmp_path / "data.sqlite3")
    ingest_history(store, "recent.jsonl", "\n".join(rows).encode())
    model = LocalModel()
    monkeypatch.setattr(model, "availability", lambda: {"generation": False})
    return store, Investigator(store, Retrieval(store, model, ROOT / "knowledge"), model)


def test_state_questions_find_the_open_incident_for_a_named_service(tmp_path, monkeypatch):
    _, agent = recent_store(tmp_path, monkeypatch)
    answer = agent.ask("What happened with orders-db?")
    assert [step["tool"] for step in answer["trace"]][:2] == ["find_open_incident", "inspect_incident"]
    assert answer["answer"].startswith("The latest open incident for orders-db is INC-0001")
    assert "linked signals" in answer["answer"] and answer["rows"]
    anything = agent.ask("What's wrong?")
    assert anything["trace"][0]["tool"] == "find_open_incident" and "INC-0001" in anything["answer"]


def test_state_question_without_an_incident_summarizes_recent_evidence(tmp_path, monkeypatch):
    _, agent = recent_store(tmp_path, monkeypatch)
    answer = agent.ask("Is orders OK?")
    assert answer["answer"] == "No open incidents for orders. orders logged 30 events in the last 15 minutes, none of them errors."
    assert [step["tool"] for step in answer["trace"]] == ["find_open_incident", "calculate_event_statistics", "query_logs"]


def test_unquoted_service_names_filter_log_queries(tmp_path, monkeypatch):
    _, agent = recent_store(tmp_path, monkeypatch)
    answer = agent.ask("How many errors in orders-db?")
    assert answer["rows"] == [{"matches": 3}]
    assert answer["query"]["parameters"] == ["orders-db"]
    assert agent.ask("How many errors in orders?")["rows"] == [{"matches": 0}]


def test_unrecognized_questions_get_examples(tmp_path, monkeypatch):
    _, agent = recent_store(tmp_path, monkeypatch)
    assert "What happened with orders-db?" in agent.ask("hello there")["answer"]
