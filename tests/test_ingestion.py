"""Tailing, rotation, truncation, uploads and replay."""


from signaldeck.demo import Replay
from signaldeck.ingestion import ingest_history, tail
from signaldeck.store import Store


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
