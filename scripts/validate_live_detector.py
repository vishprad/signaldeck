"""Independently exercise the active live detector on HTTP, gzip, and zlib."""
import argparse
import functools
import gzip
import hashlib
import json
import os
import random
import subprocess
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread

from fastapi.testclient import TestClient

from signaldeck.app import create_app
from signaldeck.ingestion import tail
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("static-http", "gzip-worker", "artifact-encoder")
DETECTOR_FILES = ("app", "detection", "live_features", "ingestion", "parsing", "store")
DURATION_SECONDS = 125
STOP = 130


def emit(stream, **fields):
    stream.write(json.dumps(fields, separators=(",", ":")) + "\n")


def outcome(log, trace, started, phase, failed, **result):
    emit(log, trace=trace, started=started, finished=time.time(), phase=phase, failed=failed, **result)


def pace(start, seconds):
    time.sleep(max(0, start + seconds - time.monotonic()))


class StaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, log, **kwargs):
        self.log = log
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        # Keep the server's native access/error format, including its status syntax.
        print(f"{self.address_string()} - - [{self.log_date_time_string()}] {format % args}", file=self.log)


def static_http(log, truth, fixtures, start):
    release, previous = b"release 8\n", b"release 7\n"
    artifact = fixtures / "release"
    artifact.write_bytes(release)
    handler = functools.partial(StaticHandler, directory=str(fixtures), log=log)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        index, offset = 0, 0.0
        while offset < DURATION_SECONDS:
            pace(start, offset)
            phase = ("missing release" if 44 <= offset < 49 else "wrong content" if 71 <= offset < 76
                     else "healthy traffic increase" if 90 <= offset < 110 else "healthy")
            desired = None if phase == "missing release" else previous if phase == "wrong content" else release
            actual = artifact.read_bytes() if artifact.exists() else None
            if actual != desired:
                if desired is None:
                    artifact.unlink()
                else:
                    artifact.write_bytes(desired)
            trace = f"http-{index}"
            optional = index % 17 == 0
            path = "/optional" if optional else "/release"
            started = time.time()
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                client.request("GET", f"{path}?request_id={trace}")
                response = client.getresponse()
                body = response.read()
            finally:
                client.close()
            failed = response.status != 404 if optional else response.status != 200 or body != release
            outcome(truth, trace, started, phase, failed, status=response.status, optional=optional)
            index += 1
            offset += .052 if phase == "healthy traffic increase" else .104
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def gzip_worker(log, truth, fixtures, start):
    good = fixtures / "complete.gz"
    packed = gzip.compress(random.Random(457).randbytes(80_000), mtime=0)
    good.write_bytes(packed)
    damaged = fixtures / "bad-crc.gz"
    damaged.write_bytes(packed[:-8] + bytes([packed[-8] ^ 1]) + packed[-7:])
    truncated = fixtures / "truncated.gz"
    truncated.write_bytes(packed[:-2000])
    for index in range(int(DURATION_SECONDS / .16)):
        offset = index * .16
        pace(start, offset)
        path, phase = good, "healthy"
        if 43 <= offset < 49:
            path, phase = damaged, "CRC failures"
        elif 69 <= offset < 75:
            path, phase = truncated, "truncated stream warnings"
        elif index == 565:
            path, phase = fixtures / "absent.gz", "isolated missing archive"
        trace = f"gzip-{index}"
        started = time.time()
        result = subprocess.run(["gzip", "-t", str(path)], capture_output=True, text=True, timeout=3)
        finished = time.time()
        # The worker treats partial upstream writes as WARN; hard validation failures are ERROR.
        text = result.stderr.strip()
        severity = "WARN" if "unexpected end of file" in text else "ERROR" if result.returncode else "INFO"
        emit(log, timestamp=finished, service="gzip-validation-worker", request_id=trace, level=severity,
             route="/verify", duration_ms=(finished - started) * 1000, message=text or "Archive verified")
        outcome(truth, trace, started, phase, result.returncode != 0, exit_code=result.returncode)


def artifact_encoder(log, truth, fixtures, start):
    rng = random.Random(71)
    small, medium, large = (rng.randbytes(size) for size in (8192, 850_000, 6_200_000))
    for index in range(int(DURATION_SECONDS / .23)):
        offset = index * .23
        pace(start, offset)
        if offset < 42:
            phase, payload, route = "small artifacts", small, "/encode"
        elif offset < 86:
            phase, payload, route = "legitimate size step", large, "/encode"
        elif offset < 105:
            phase, payload, route = "new normal route", medium, "/encode-preview"
        else:
            phase, payload, route = "return to small artifacts", small, "/encode"
        trace = f"encoder-{index}"
        started = time.time()
        encoded = zlib.compress(payload, 6)
        finished = time.time()
        emit(log, timestamp=finished, service="artifact-encoder", request_id=trace, level="INFO",
             route=route, duration_ms=(finished - started) * 1000, message="Compression finished",
             status=200, bytes=len(encoded))
        # Round-trip output check is independent of the emitted success record.
        outcome(truth, trace, started, phase, zlib.decompress(encoded) != payload,
                compression_ms=(finished - started) * 1000, input_bytes=len(payload))


def detector_digest():
    return {name: digest(ROOT / "signaldeck" / f"{name}.py") for name in DETECTOR_FILES}


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def incident_observer(store, stop, timeline):
    cursor = 0
    while True:
        rows = store.rows(
            "SELECT links.event,links.incident FROM incident_events AS links WHERE links.event>? ORDER BY links.event",
            (cursor,),
        )
        visible = time.time()
        for row in rows:
            timeline[row["event"]] = {"incident": row["incident"], "first_seen_at": visible}
            cursor = row["event"]
        if stop.is_set():
            return
        stop.wait(.05)


def collect(output):
    # This archived validation exercises the rolling detector; the adaptive default is evaluated separately.
    os.environ["SIGNALDECK_LIVE_DETECTOR"] = "rolling"
    output.mkdir(parents=True, exist_ok=False)
    frozen = detector_digest()
    operations = (static_http, gzip_worker, artifact_encoder)
    with TemporaryDirectory(prefix="signaldeck-independent-") as folder:
        folder = Path(folder)
        with TestClient(create_app(folder / "runtime")) as client, ThreadPoolExecutor(4) as pool:
            store = client.app.state.store
            if store.live_contexts is None:
                raise RuntimeError("The active rolling detector must be enabled")
            files = []
            for name in SOURCES:
                path = output / (name + ".log")
                path.touch()
                client.post("/api/sources", json={"path": str(path.resolve()), "label": name}).raise_for_status()
                (folder / name).mkdir()
                files.append(path)
            start = time.monotonic() + 1
            stop, visibility = Event(), {}
            poller = pool.submit(incident_observer, store, stop, visibility)

            def execute(name, operation, path):
                with path.open("w", buffering=1) as log, (output / (name + "-outcomes.jsonl")).open("w") as truth:
                    operation(log, truth, folder / name, start)

            runs = [pool.submit(execute, name, operation, path)
                    for name, operation, path in zip(SOURCES, operations, files, strict=True)]
            try:
                for run in runs:
                    run.result()
                pace(start, STOP)
            finally:
                stop.set()
                poller.result()
            evidence = store.rows(
                "SELECT events.id,sources.label,ts,observed,trace,verdict,severity,reason,format,message,duration "
                "FROM events JOIN sources ON sources.id=events.source ORDER BY events.id"
            )
            for row in evidence:
                row.update(visibility.get(row["id"], {}))
            (output / "active-events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in evidence))
            (output / "detector.json").write_text(json.dumps(frozen, indent=2) + "\n")
    if frozen != detector_digest():
        raise RuntimeError("Detector changed during the live capture")
    manifest = {file.name: digest(file) for file in sorted(output.iterdir()) if file.is_file()}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def read_jsonl(path):
    with path.open() as source:
        return [json.loads(line) for line in source]


def measure(values):
    if not values:
        return None
    values = sorted(values)
    position = (len(values) - 1) * .95
    low = int(position)
    p95 = values[low] + (position - low) * (values[min(low + 1, len(values) - 1)] - values[low])
    return {"n": len(values), "min": values[0], "median": median(values), "p95": p95, "max": values[-1]}


def confusion(expected, predicted):
    pairs = list(zip(expected, predicted, strict=True))
    positive = sum(truth for truth, _ in pairs)
    tp = sum(truth and flag for truth, flag in pairs)
    fp = sum(not truth and flag for truth, flag in pairs)
    fn = positive - tp
    negatives = len(pairs) - positive
    return {"true_positives": tp, "false_positives": fp, "misses": fn, "true_negatives": negatives - fp,
            "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / positive if positive else None,
            "false_positive_rate": fp / negatives if negatives else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}


def workload(events, outcomes):
    by_trace = defaultdict(list)
    for row in events:
        by_trace[row["trace"]].append(row)
    labels = {result["trace"] for result in outcomes}
    if len(labels) != len(outcomes) or not labels <= by_trace.keys():
        raise ValueError(f"Capture is missing {len(labels - by_trace.keys())} independently labelled operations")
    phases = defaultdict(list)
    for label in outcomes:
        entries = by_trace[label["trace"]]
        anomaly = any(row["verdict"] == "anomaly" for row in entries)
        incident = [row for row in entries if "incident" in row]
        phases[label["phase"]].append((label, entries, anomaly, incident))
    details = {}
    for phase, records in phases.items():
        attempts = [label["started"] for label, *_ in records]
        expected = [label["failed"] for label, *_ in records]
        incident_score = confusion(expected, [bool(incidents) for *_, incidents in records])
        first_failed = min((label["started"] for label, *_ in records if label["failed"]), default=None)
        positive_signals = [row for label, _, _, incidents in records if label["failed"] for row in incidents]
        first = min((row["first_seen_at"] for row in positive_signals), default=None)
        missed = [(label, entries) for label, entries, _, incidents in records if label["failed"] and not incidents]
        first_alert = min((label["started"] for label, _, flag, _ in records if flag), default=None)
        last_alert = max((label["started"] for label, _, flag, _ in records if flag), default=None)
        span = attempts[-1] - attempts[0]
        details[phase] = {
            "operations": len(records),
            "capture_span_seconds": span,
            "anomaly": confusion(expected, [flag for _, _, flag, _ in records]),
            "incident": incident_score,
            "incident_ids": sorted({row["incident"] for *_, linked in records for row in linked}),
            "first_failure_incident_visible_ms": (first - first_failed) * 1000 if first is not None else None,
            "first_flag_seconds_into_phase": first_alert - attempts[0] if first_alert is not None else None,
            "last_flag_seconds_into_phase": last_alert - attempts[0] if last_alert is not None else None,
            "false_anomalies_in_final_third": sum(flag and not label["failed"] and label["started"] >= attempts[0] + span * 2 / 3
                                                 for label, _, flag, _ in records),
            "false_anomaly_reasons": dict(Counter(row["reason"] for label, entries, *_ in records if not label["failed"]
                                                  for row in entries if row["verdict"] == "anomaly")),
            "operation_ms": measure([label.get("compression_ms", (label["finished"] - label["started"]) * 1000)
                                     for label, *_ in records]),
            "missed_incident_evidence": {
                "source_levels": dict(Counter(row["severity"] for _, entries in missed for row in entries)),
                "findings": dict(Counter(row["verdict"] for _, entries in missed for row in entries)),
                "observed_outcomes": dict(Counter(str(label.get("status", label.get("exit_code"))) for label, _ in missed)),
                "examples": [entries[0]["message"][:240] for _, entries in missed[:2]],
            },
        }
    return details


def ingest_files(files, target, *, rolling=True):
    store = Store(target, rolling_live=rolling)
    inserted = 0
    for path in files:
        source = store.source(path, "live", path.stem)
        while count := tail(store, source, path):
            inserted += count
    return store, inserted


def throughput(files, count, repeats=5):
    wall, cpu, rates = [], [], []
    for _ in range(repeats):
        with TemporaryDirectory(prefix="signaldeck-final-perf-") as workspace:
            start, cpu_start = time.perf_counter(), time.process_time()
            store, inserted = ingest_files(files, Path(workspace) / "runtime.sqlite3")
            elapsed, process_seconds = time.perf_counter() - start, time.process_time() - cpu_start
            if inserted != count or store.rows("SELECT count(*) AS n FROM events")[0]["n"] != count:
                raise ValueError(f"Throughput run wrote {inserted} of {count} records")
            rates.append(inserted / elapsed)
            wall.append(elapsed * 1000)
            cpu.append(process_seconds * 1000)
    return {"records": count, "events_per_second": measure(rates), "wall_ms": measure(wall), "cpu_ms": measure(cpu)}


def expiry_replay(capture):
    """Repeat measured healthy compression records on an explicit synthetic timeline."""
    raw = read_jsonl(capture / "artifact-encoder.log")
    phase_by_trace = {row["trace"]: row["phase"] for row in read_jsonl(capture / "artifact-encoder-outcomes.jsonl")}
    small = [row for row in raw if phase_by_trace[row["request_id"]] == "small artifacts"]
    large = [row for row in raw if phase_by_trace[row["request_id"]] == "legitimate size step"]
    phases = [
        ("initial small", 45, small), ("large 0–30 seconds", 30, large), ("large 30–120 seconds", 90, large),
        ("large 120–600 seconds", 480, large), ("large 600–900 seconds", 300, large),
        ("large 900–1,110 seconds", 210, large), ("return to small", 45, small),
    ]
    with TemporaryDirectory(prefix="signaldeck-expiry-replay-") as directory:
        path = Path(directory) / "encoder-replay.log"
        expected = []
        with path.open("w") as stream:
            for name, seconds, records in phases:
                for index in range(seconds * 4):
                    order = len(expected)
                    event = dict(records[index % len(records)], timestamp=1_790_500_000 + order / 4,
                                 request_id=f"replay-{order}")
                    emit(stream, **event)
                    expected.append(name)
        outputs = {}
        for mode, rolling in (("active", True), ("legacy_reference", False)):
            store, inserted = ingest_files([path], Path(directory) / f"{mode}.sqlite3", rolling=rolling)
            rows = store.rows("SELECT id,verdict,reason FROM events ORDER BY id")
            assert inserted == len(rows) == len(expected)
            linked = {row["event"] for row in store.rows("SELECT event FROM incident_events")}
            counts = defaultdict(Counter)
            for phase, row in zip(expected, rows, strict=True):
                counts[phase]["normal_operations"] += 1
                counts[phase]["anomalies"] += row["verdict"] == "anomaly"
                counts[phase]["incident_links"] += row["id"] in linked
                if row["verdict"] == "anomaly":
                    counts[phase][row["reason"]] += 1
            outputs[mode] = counts
        timing = throughput([path], len(expected))
    return {"phase_counts": outputs["active"], "legacy_reference_phase_counts": outputs["legacy_reference"],
            "throughput": timing}


def evaluate(capture):
    manifest = json.loads((capture / "manifest.json").read_text())
    for name, expected in manifest.items():
        if digest(capture / name) != expected:
            raise ValueError(f"Capture changed: {name}")
    frozen = json.loads((capture / "detector.json").read_text())
    if frozen != detector_digest():
        raise RuntimeError("The worktree detector differs from the independently captured detector")
    reports = {}
    all_events = read_jsonl(capture / "active-events.jsonl")
    all_outcomes = [read_jsonl(capture / f"{name}-outcomes.jsonl") for name in SOURCES]
    for name, outcomes in zip(SOURCES, all_outcomes, strict=True):
        rows = [row for row in all_events if row["label"] == name]
        missing = {row["trace"] for row in rows if row["trace"]} - {item["trace"] for item in outcomes}
        if missing:
            raise ValueError(f"Unexpected captured trace identifiers: {missing}")
        total_lines = len((capture / (name + ".log")).read_text().splitlines())
        if len(rows) != total_lines:
            raise ValueError(f"Stored {len(rows)} of {total_lines} log lines for {name}")
        gaps = [b["started"] - a["started"] for a, b in zip(outcomes, outcomes[1:])]
        reports[name] = {"log_lines": len(rows), "operations": len(outcomes),
                         "max_inter_operation_gap_seconds": max(gaps),
                         "capture_span_seconds": outcomes[-1]["finished"] - outcomes[0]["started"],
                         "formats": dict(Counter(row["format"] for row in rows)),
                         "unattributed_anomalies": sum(not row["trace"] and row["verdict"] == "anomaly" for row in rows),
                         "unattributed_incident_links": sum(not row["trace"] and "incident" in row for row in rows),
                         "phases": workload(rows, outcomes)}
    latency = [phase["first_failure_incident_visible_ms"] for result in reports.values() for phase in result["phases"].values()
               if phase["first_failure_incident_visible_ms"] is not None]
    outcomes = [item for group in all_outcomes for item in group]
    incident_traces = {row["trace"] for row in all_events if "incident" in row}
    anomaly_traces = {row["trace"] for row in all_events if row["verdict"] == "anomaly"}
    failed_traces = {item["trace"] for item in outcomes if item["failed"]}
    healthy_traces = {item["trace"] for item in outcomes if not item["failed"]}
    failure_incidents = {row["incident"] for row in all_events if "incident" in row and row["trace"] in failed_traces}
    healthy_incidents = {row["incident"] for row in all_events if "incident" in row and row["trace"] in healthy_traces}
    episode_count = sum(phase["incident"]["true_positives"] + phase["incident"]["misses"] > 0
                        for result in reports.values() for phase in result["phases"].values())
    files = [capture / (name + ".log") for name in SOURCES]
    return {"scope": "Previously unseen controlled local applications. Independent client and process outcomes.",
            "detector_sha256": frozen, "capture_sha256": manifest, "workloads": reports,
            "aggregate": {
                "anomaly": confusion([item["failed"] for item in outcomes], [item["trace"] in anomaly_traces for item in outcomes]),
                "incident": confusion([item["failed"] for item in outcomes], [item["trace"] in incident_traces for item in outcomes]),
                "failure_episodes": episode_count, "episodes_linked_to_incidents": len(latency),
                "incident_ids_linked_only_to_labelled_healthy_operations": sorted(healthy_incidents - failure_incidents),
            },
            "incident_onset_latency_ms": measure(latency), "incident_observer_poll_ms": 50,
            "capture_file_throughput": throughput(files, len(all_events)),
            "accelerated_normal_expiry_replay": expiry_replay(capture)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--score", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-independent-live.json")
    args = parser.parse_args()
    if args.score:
        args.output.write_text(json.dumps(evaluate(args.capture), indent=2) + "\n")
    else:
        collect(args.capture)
