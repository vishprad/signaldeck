"""Measure ingestion, recovery, demo correlation and bounded assistant routing."""
import argparse
import csv
import itertools
import json
import resource
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from fastapi.testclient import TestClient

from signaldeck.app import create_app

from signaldeck.assistant import Investigator
from signaldeck.demo import Demo
from signaldeck.ingestion import tail
from signaldeck.parsing import parse
from signaldeck.retrieval import LocalModel, Retrieval
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
BASE = 24_000


def drain(store, source, path, expected):
    ingested = 0
    while ingested < expected:
        delta = tail(store, source, path)
        if not delta:
            raise RuntimeError(f"Expected {expected} complete events but ingested {ingested}")
        ingested += delta
    return ingested


def benchmark(folder):
    store = Store(folder / "eval.sqlite3")
    path = folder / "perf.log"
    message = "INFO profile: request served successfully"
    path.write_text("".join(f"{message} {index}\n" for index in range(BASE)))
    source = store.source(path, "live", "Performance workload")
    cpu_start, start = time.process_time(), time.perf_counter()
    drain(store, source, path, BASE)
    seconds = time.perf_counter() - start
    cpu = time.process_time() - cpu_start

    warm = 6
    old_offsets = []
    new_offsets = []
    for i in range(warm):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{message} {BASE + i}\n")
        before = time.perf_counter()
        lines = path.read_bytes().splitlines()
        for line in lines:
            parse(line.decode(), 0, "perf")
        old_offsets.append((time.perf_counter() - before) * 1000)
        before = time.perf_counter()
        drain(store, source, path, 1)
        new_offsets.append((time.perf_counter() - before) * 1000)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mib = rss / ((1024 if sys.platform == "darwin" else 1) * 1024)
    return store, {
        "events_per_second": round(BASE / seconds, 1),
        "cpu_core_utilization": round(cpu / seconds * 100, 1),
        "process_peak_rss": round(peak_mib, 1),
        "full_rescan_parse_median": round(median(old_offsets), 2),
        "incremental_append_median": round(median(new_offsets), 2),
    }


def run_demo(store, folder):
    demo = Demo(store, folder / "demo")
    truth = {}
    session_incidents = defaultdict(list)
    scenarios = ("database", "authentication", "exception", "latency", "interruption", "database")
    for scenario in scenarios:
        demo.control("reset")
        source = store.rows("SELECT * FROM sources WHERE session=?", (demo.session,))[0]
        for _ in range(12):
            demo.next_tick = 0
            demo.tick()
            tail(store, source, demo.path)
        demo.control("trigger", scenario)
        for _ in range(5):
            demo.next_tick = 0
            demo.tick()
            tail(store, source, demo.path)
        for line in demo.path.with_suffix(".truth").read_text().splitlines():
            item = json.loads(line)
            truth[item["trace_id"]] = (demo.session, item["scenario"])
        rows = store.rows("SELECT id FROM incidents WHERE session=?", (demo.session,))
        session_incidents[demo.session] = [row["id"] for row in rows]

    predicted = {}
    for row in store.rows(
        "SELECT e.trace,e.ts,e.observed,x.incident FROM events e JOIN incident_events x ON e.id=x.event WHERE e.mode='demo'"
    ):
        predicted.setdefault(row["trace"], set()).add(row["incident"])
    positive = {trace for trace, (_, scenario) in truth.items() if scenario != "normal"}
    expected_pairs = set()
    predicted_pairs = set()
    for first, second in itertools.combinations(sorted(truth), 2):
        if first in positive and second in positive and truth[first] == truth[second]:
            expected_pairs.add((first, second))
        if predicted.get(first, set()) & predicted.get(second, set()):
            predicted_pairs.add((first, second))
    correlation = len(expected_pairs & predicted_pairs)
    tp, fp, fn = len(positive & predicted.keys()), len(predicted.keys() - positive), len(positive - predicted.keys())
    latencies = store.rows("SELECT (observed-ts)*1000 AS ms FROM events WHERE mode='demo' ORDER BY ms")
    rows = store.rows("SELECT id,template,format,severity FROM events WHERE mode='demo'")
    newest = list(session_incidents.values())[-1][0]
    first = list(session_incidents.values())[0][0]
    model = LocalModel()
    retrieval = Retrieval(store, model, ROOT / "knowledge")
    matches = retrieval.similar(store.incident(newest))
    agent = Investigator(store, retrieval, model)
    plans = [
        ("How many authentication failures occurred?", None, "calculate_event_statistics", 5),
        ("Show me database errors from the last 30 minutes.", None, "query_logs", 20),
        ("Which service generated the most errors?", None, "calculate_event_statistics", None),
        ("What happened immediately before this incident?", newest, "retrieve_preceding_events", None),
        ("Have we encountered a similar problem previously?", newest, "search_incident_history", None),
        ("Explain this incident", newest, "retrieve_runbooks", None),
    ]
    correct = 0
    for question, incident_id, tool, count in plans:
        output = agent.ask(question, incident_id, "demo", generate=False)
        tools = {step["tool"] for step in output["trace"]}
        actual = (output["rows"][0]["matches"] if output["rows"] and "matches" in output["rows"][0]
                  else len(output["rows"]))
        correct += tool in tools and (count is None or actual == count)
    return {
        "demo_requests": len(truth),
        "demo_failed_or_slow_requests": len(positive),
        "demo_detection_precision": round(100 * tp / max(1, tp + fp), 2),
        "demo_detection_recall": round(100 * tp / max(1, tp + fn), 2),
        "demo_detection_f1": round(200 * tp / max(1, 2 * tp + fp + fn), 2),
        "demo_detection_false_positive_rate": round(100 * fp / max(1, len(truth) - len(positive)), 2),
        "demo_pairwise_group_precision": round(100 * correlation / max(1, len(predicted_pairs)), 2),
        "demo_pairwise_group_recall": round(100 * correlation / max(1, len(expected_pairs)), 2),
        "demo_json_parse_coverage": round(100 * sum(row["format"] == "JSON" and row["severity"] != "UNKNOWN"
                                                    and bool(row["template"]) for row in rows) / len(rows), 2),
        "poll_to_store_p95": round(latencies[int((len(latencies) - 1) * 0.95)]["ms"], 2),
        "agent_queries_passed": correct,
        "historical_match_rank": next((rank for rank, match in enumerate(matches, 1) if match["id"] == first), 0),
    }


def parsing_oracle():
    raw = ROOT / ".local" / "HDFS_2k.log"
    structured = ROOT / ".local" / "HDFS_2k.log_structured.csv"
    if not raw.is_file() or not structured.is_file():
        return {}
    with raw.open() as lines, structured.open(newline="") as labels:
        oracle = list(zip(lines, csv.DictReader(labels), strict=True))
    correct = 0
    joint, predicted, actual = Counter(), Counter(), Counter()
    for line, label in oracle:
        event = parse(line, 0, "hdfs")
        correct += (event.format == "HDFS" and event.service == label["Component"] and
                    event.severity == label["Level"] and event.message == label["Content"])
        key = label["EventId"]
        joint[key, event.template] += 1
        actual[key] += 1
        predicted[event.template] += 1

    def pairs(counts):
        return sum(count * (count - 1) // 2 for count in counts.values())

    aligned = pairs(joint)
    return {
        "hdfs_oracle_lines": len(oracle),
        "hdfs_parser_field_accuracy": round(100 * correct / len(oracle), 2),
        "hdfs_template_pair_precision": round(100 * aligned / max(1, pairs(predicted)), 2),
        "hdfs_template_pair_recall": round(100 * aligned / max(1, pairs(actual)), 2),
    }


def background_latency(folder):
    watched = folder / "latency.log"
    watched.write_text("")
    samples = []
    with TestClient(create_app(folder / "background")) as client:
        source = client.post("/api/sources", json={"path": str(watched)})
        source.raise_for_status()
        for index in range(6):
            begin = time.perf_counter()
            with watched.open("a") as stream:
                stream.write(f"INFO latency: verification run {index}\n")
            deadline = begin + 3
            while time.perf_counter() < deadline:
                events = client.get("/api/logs?mode=live&limit=1").json()
                if events and events[0]["message"] == f"verification run {index}":
                    samples.append((time.perf_counter() - begin) * 1000)
                    break
                time.sleep(0.015)
            else:
                raise RuntimeError("Timed out waiting for background log ingestion")
    return {"append_to_api_median": round(median(samples), 2), "append_to_api_max": round(max(samples), 2)}


def sustained_recovery(folder, batches=24):
    watched = folder / "sustained.log"
    watched.touch()
    workspace = folder / "sustained-workspace"
    size, pause = 250, 0.5
    latencies = []

    def append(first, count):
        with watched.open("a") as stream:
            stream.writelines(f"INFO sustained: sequence {index}\n" for index in range(first, first + count))

    def await_count(client, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = client.get("/api/dashboard?mode=live").json()
            if result["events"] == expected:
                return
            time.sleep(0.02)
        raise RuntimeError(f"Did not observe {expected} unique events")

    time_start, cpu_start = time.perf_counter(), time.process_time()
    with TestClient(create_app(workspace)) as client:
        client.post("/api/sources", json={"path": str(watched)}).raise_for_status()
        for batch in range(batches):
            scheduled = time_start + batch * pause
            time.sleep(max(0, scheduled - time.perf_counter()))
            before = time.perf_counter()
            append(batch * size, size)
            await_count(client, (batch + 1) * size)
            latencies.append((time.perf_counter() - before) * 1000)
    sustained_seconds = time.perf_counter() - time_start
    cpu = time.process_time() - cpu_start
    with watched.open("a") as stream:
        stream.write("INFO sustained: during downtime\nINFO sustained: partial")
    with TestClient(create_app(workspace)) as client:
        await_count(client, batches * size + 1)
        with watched.open("a") as stream:
            stream.write(" completed\n")
        await_count(client, batches * size + 2)
        watched.rename(watched.with_suffix(".log.1"))
        append(batches * size + 2, 1)
        await_count(client, batches * size + 3)
        rows = client.app.state.store.rows("SELECT count(*) AS total,count(DISTINCT message) AS unique_count FROM events")[0]
    if rows["total"] != rows["unique_count"] or rows["total"] != batches * size + 3:
        raise RuntimeError(f"Recovery lost or duplicated records: {rows}")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    disk = sum(file.stat().st_size for file in workspace.glob("signaldeck.sqlite3*"))
    return {
        "sustained_records": batches * size, "sustained_seconds": round(sustained_seconds, 2),
        "sustained_batch_visibility_median": round(median(latencies), 2),
        "sustained_batch_visibility_p95": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 2),
        "sustained_cpu_core_utilization": round(cpu / sustained_seconds * 100, 1),
        "sustained_process_peak_rss": round(rss / ((1024 if sys.platform == "darwin" else 1) * 1024), 1),
        "sustained_database_mib": round(disk / 1024**2, 2),
        "recovery_unique_records": rows["unique_count"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extended-stream", action="store_true", help="Also test a 30,000-event, one-minute paced stream.")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-system.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="signaldeck-system-") as temporary:
        folder = Path(temporary)
        store, measurements = benchmark(folder)
        measurements.update(run_demo(store, folder))
        measurements.update(parsing_oracle())
        measurements.update(background_latency(folder))
        measurements.update(sustained_recovery(folder))
        if args.extended_stream:
            extended = folder / "extended"
            extended.mkdir()
            measurements.update({f"extended_{key}": value for key, value in sustained_recovery(extended, 120).items()})
    result = {
        "measurements": measurements,
        "unit_notes": {
            "events_per_second": "events/s", "cpu_core_utilization": "% of one core",
            "process_peak_rss": "MiB", "full_rescan_parse_median": "ms", "incremental_append_median": "ms",
            "poll_to_store_p95": "ms (immediate explicit poll)",
            "demo_detection_precision": "%", "demo_detection_recall": "%", "demo_detection_f1": "%",
            "demo_detection_false_positive_rate": "%", "demo_pairwise_group_precision": "%",
            "demo_pairwise_group_recall": "%", "demo_json_parse_coverage": "%",
            "agent_queries_passed": "of 6", "historical_match_rank": "on one controlled query",
            "hdfs_oracle_lines": "labelled records", "hdfs_parser_field_accuracy": "%",
            "hdfs_template_pair_precision": "%", "hdfs_template_pair_recall": "%",
            "append_to_api_median": "ms over six writes", "append_to_api_max": "ms over six writes",
            "sustained_records": "events", "sustained_seconds": "seconds",
            "sustained_batch_visibility_median": "ms", "sustained_batch_visibility_p95": "ms",
            "sustained_cpu_core_utilization": "% of one core",
            "sustained_process_peak_rss": "MiB (benchmark process lifetime)",
            "sustained_database_mib": "MiB including SQLite sidecar files",
            "recovery_unique_records": "after append during shutdown, partial line and rotation",
        },
        "workload": "24,000 appended plain-text records and six controlled scenarios; 12 baseline requests and 5 scenario requests per session.",
        "limitations": [
            "The rescan parses the whole file in memory; the incremental path reads, parses, scores, and commits one appended line.",
            "Explicit polling excludes the background scan interval from latency. Browser refresh and model generation add separate latency.",
            "Grouping labels pair requests from the same injected scenario and session. The comparison does not establish production accuracy.",
        ],
    }
    if args.extended_stream:
        result["unit_notes"].update({
            key: result["unit_notes"][key.removeprefix("extended_")]
            for key in measurements if key.startswith("extended_")
        })
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
