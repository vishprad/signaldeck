"""Incident correlation, context and schema migration in the store."""
import sqlite3

import pytest

from signaldeck.assistant import Investigator
from signaldeck.ingestion import tail
from signaldeck.parsing import parse
from signaldeck.store import Store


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


def test_mixed_incident_correlation_preserves_both_pair_boundaries(tmp_path):
    from scripts.evaluate_live import mixed_incidents

    report = mixed_incidents(tmp_path)
    assert report["events"] == 14
    assert report["incorrect_merges_pairs"] == report["incorrect_splits_pairs"] == 0
    assert report["unlinked_expected_events"] == 0
