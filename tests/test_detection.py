"""Legacy statistical detection: warm-up, known errors, latency and diagnostics."""
import json

from signaldeck.ingestion import tail
from signaldeck.parsing import parse
from signaldeck.store import Store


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


def test_sustained_latency_does_not_immediately_become_its_own_baseline(tmp_path):
    path = tmp_path / "latency.log"
    store = Store(tmp_path / "db.sqlite3")
    source = store.source(path, "live", "api")
    path.write_text("".join(json.dumps({"timestamp": 1000 + index, "service": "api", "level": "INFO",
                                         "duration_ms": duration, "message": "Request finished"}) + "\n"
                            for index, duration in enumerate([25] * 40 + [330] * 55)))
    tail(store, source, path)
    assert sum(row["verdict"] == "anomaly" for row in store.events()) == 55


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
