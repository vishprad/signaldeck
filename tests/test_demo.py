"""Demo traffic generator."""
import json

from signaldeck.demo import Demo
from signaldeck.ingestion import tail
from signaldeck.store import Store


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
