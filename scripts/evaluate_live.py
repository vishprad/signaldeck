"""Evaluate watched files against fixture labels and independently tagged BGL records."""
import argparse
import hashlib
import itertools
import json
import re
import time
from collections import Counter
from pathlib import Path
from tarfile import open as open_tar
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fastapi.testclient import TestClient

from signaldeck.app import create_app
from signaldeck.detection import diagnostic_signal
from signaldeck.ingestion import tail
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
BGL_DIGEST = "2a819ea540909db682005c9cf948387a40729b5c2e9f19d430e29ce704825496"
HADOOP_DIGEST = "79e63c6521e90ae164754a29d13e04e0c6c5e782490a7fe1e2b124f4f5737ced"
HADOOP_HEADER = re.compile(r"^(\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d,\d+) (\w+) \[.*?\] ([\w.$]+): (.*)$")
OPENSTACK_DIGEST = "87c98c5ed03262e05cdb7a6f3717033df76d88fda0f7d2db23bd9fa4200f1879"
OPENSTACK_HEADER = re.compile(r"^\S+ (\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d\.\d+) \d+ (\w+) ([\w.]+) (.*)$")
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
INSTANCE = re.compile(rf"(?:\[instance:\s*|/servers/)({UUID})", re.I)
HTTP_RESPONSE = re.compile(r"\bstatus: (\d{3}) len: \d+ time: ([\d.]+)")
START = 1_780_000_000


def workload():
    """Expected outcomes come from the workload design, independently of detector verdicts."""
    for profile, base, width in (("api", 24, 5), ("batch", 260, 45), ("worker", 90, 27)):
        for i in range(96):
            duration = base + (i * 7 % (width * 2 + 1)) - width
            yield profile, i, "INFO", duration, False, None
        # Slow-by-design batch work and isolated, anticipated failures are distinct from anomalies.
        if profile == "api":
            for i in range(96, 160):
                yield profile, i, "INFO", 340 + i % 11, True, "sustained API slowdown"
        elif profile == "batch":
            for i in range(96, 115):
                yield profile, i, "INFO", 275 + i % 40, False, None
        else:
            for i in (102, 142, 182):
                yield profile, i, "ERROR", None, False, f"isolated retry {i}"
            for i in range(190, 199):
                # The first two failures establish a burst. Alerting is expected from the third.
                yield profile, i, "ERROR", None, i >= 192, "worker dependency burst"
    # Independent sources reuse a service name, request ID, and message template.
    for profile in ("checkout-east", "checkout-west"):
        for i in range(3):
            yield profile, i, "ERROR", None, False, profile


def confusion(expected, predicted, population):
    tp, fp, fn = len(expected & predicted), len(predicted - expected), len(expected - predicted)
    return {"true_positives": tp, "false_positives": fp, "misses": fn,
            "true_negatives": population - len(expected) - fp,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / len(expected) if expected else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
            "false_positive_rate": fp / (population - len(expected)) if population > len(expected) else None}


def score(store, truth):
    rows = store.rows("SELECT id,trace,verdict,severity,message FROM events WHERE mode='live'")
    assert len(rows) == len(truth)
    trace_by_id = {row["id"]: "case-" + row["message"].rsplit("case-", 1)[1] for row in rows}
    anomalies = {trace_by_id[row["id"]] for row in rows if row["verdict"] == "anomaly"}
    errors = {trace_by_id[row["id"]] for row in rows if row["severity"] in {"ERROR", "CRITICAL"}
              and row["verdict"] in {"known error", "anomaly"}}
    links = {trace_by_id[row["event"]]: row["incident"]
             for row in store.rows("SELECT incident,event FROM incident_events")}
    expected_groups = {key: label["group"] for key, label in truth.items() if label["group"]}
    expected_labels = {key for key, label in truth.items() if label["anomaly"]}
    expected_errors = {key for key, label in truth.items() if label["error"]}
    common = set(expected_groups) & links.keys()
    pairs = list(itertools.combinations(sorted(common), 2))
    incorrect_merges = [(a, b) for a, b in pairs
                        if links[a] == links[b] and expected_groups[a] != expected_groups[b]]
    return {
        "events": len(rows), "statistical_anomaly_labels": len(expected_labels),
        "declared_error_labels": len(expected_errors),
        "statistical_anomaly": confusion(expected_labels, anomalies, len(truth)),
        "declared_error": confusion(expected_errors, errors, len(truth)),
        "incorrect_merges_pairs": len(incorrect_merges),
        "cross_source_merge_pairs": sum(truth[a]["profile"] != truth[b]["profile"] for a, b in incorrect_merges),
        "incorrect_splits_pairs": sum(links[a] != links[b] and expected_groups[a] == expected_groups[b]
                                      for a, b in pairs),
        "unlinked_expected_events": len(expected_groups.keys() - links.keys()),
        "unexpected_linked_events": len(links.keys() - expected_groups.keys()),
        "profiles": {
            profile: confusion({key for key in expected_labels if truth[key]["profile"] == profile},
                               {key for key in anomalies if truth[key]["profile"] == profile},
                               sum(record["profile"] == profile for record in truth.values()))
            for profile in sorted({case["profile"] for case in truth.values()})
        },
    }


def controlled(folder):
    paths, truth = {}, {}
    with TestClient(create_app(folder / "controlled")) as client:
        for index, (profile, offset, level, duration, unusual, group) in enumerate(workload()):
            if profile not in paths:
                path = folder / f"{profile}.log"
                path.touch()
                client.post("/api/sources", json={"path": str(path)}).raise_for_status()
                paths[profile] = path
            identifier = f"case-{index}"
            service = "checkout" if profile.startswith("checkout") else profile
            event = {"timestamp": START + offset, "level": level, "service": service,
                     "request_id": "shared" if service == "checkout" else identifier,
                     "message": "Dependency unavailable" if level == "ERROR" else "Request finished",
                     "duration_ms": duration}
            # Evaluation IDs are labels in a separate map, not trace identifiers used by grouping.
            event["message"] += f" fixture {identifier}"
            with paths[profile].open("a") as stream:
                stream.write(json.dumps(event) + "\n")
            truth[identifier] = {"profile": profile, "anomaly": unusual, "error": level == "ERROR", "group": group}
        store = client.app.state.store
        wait_ingested(store, len(truth))
        return score(store, truth)


def mixed_incidents(folder):
    """Previously unscored overlap, recurrence, and trace reuse cases."""
    store = Store(folder / "mixed.sqlite3")
    path = folder / "mixed.jsonl"
    source = store.source(path, "live", "Mixed service events")
    cases = (
        (0, "jobs", "Database connection failed", "req-a", "/items", "database"),
        (1, "jobs", "Database migration failed", "req-b", "/migration", "migration"),
        (2, "gateway", "Upstream failed the request", "req-a", "", "database"),
        (3, "jobs", "Database connection failed", "req-c", "/items", "database"),
        (4, "gateway", "Upstream failed the request", "req-c", "", "database"),
        (4, "jobs", "Database connection failed", "req-d", "/billing", "billing"),
        (5, "jobs", "Database connection failed", "req-e", "/items", "database"),
        (38, "gateway", "Upstream failed the request", "req-b", "", "migration"),
        (44, "jobs", "Database connection failed", "req-f", "/items", "later outage"),
        (45, "gateway", "Upstream failed the request", "req-f", "", "later outage"),
        (160, "jobs", "Database connection failed", "req-a", "/items", "reused identifier"),
        (162, "gateway", "Upstream failed the request", "req-a", "", "reused identifier"),
        (180, "worker", "Dependency connection refused", "", "/batch", "worker retries"),
        (182, "worker", "Dependency connection refused", "", "/batch", "worker retries"),
    )
    truth = {}
    with path.open("w") as file:
        for i, (offset, service, message, trace, route, group) in enumerate(cases):
            identifier = f"case-{i}"
            file.write(json.dumps({"timestamp": START + offset, "service": service, "level": "ERROR",
                                   "message": f"{message} fixture {identifier}", "trace_id": trace,
                                   **({"route": route} if route else {})}) + "\n")
            truth[identifier] = {"profile": "mixed", "group": group, "error": True, "anomaly": False}
    assert tail(store, source, path) == len(cases)
    return score(store, truth)


def wait_ingested(store, count):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if store.rows("SELECT count(*) AS n FROM events")[0]["n"] == count:
            return
        time.sleep(0.02)
    raise RuntimeError(f"Timed out waiting for {count} events")


def bgl(folder, path):
    if not path.is_file():
        return {"status": "missing dataset"}
    if hashlib.sha256(path.read_bytes()).hexdigest() != BGL_DIGEST:
        raise ValueError("BGL sample checksum mismatch")
    labels = set()
    chronological = []
    for index, line in enumerate(path.read_text().splitlines()):
        tag, timestamp, _, node, _, _, _, component, level, text = line.split(None, 9)
        identifier = f"line-{index}"
        if tag != "-":
            labels.add(identifier)
        chronological.append((int(timestamp), index, {"timestamp": int(timestamp), "service": f"{node}/{component}",
                                "level": level, "message": text, "request_id": identifier}))
    normalized = [row for _, _, row in sorted(chronological)]
    report = {}
    for form in ("raw", "label-free JSON"):
        store = Store(folder / f"bgl-{form}.sqlite3")
        file = folder / "bgl.log"
        data = path.read_text() if form == "raw" else "\n".join(map(json.dumps, normalized))
        file.write_text(data.rstrip("\n") + "\n")
        source = store.source(file, "live", "BGL")
        ingested = 0
        while delta := tail(store, source, file):
            ingested += delta
        rows = store.rows("SELECT id,trace,verdict,severity FROM events ORDER BY id")
        assert ingested == len(normalized) == len(rows)
        def ids(predicate):
            return {row["trace"] or f'line-{row["id"] - 1}' for row in rows if predicate(row)}  # noqa: B023 - used within this iteration
        report[form] = {
            "records": ingested, "external_alert_labels": len(labels),
            "source_declared_errors_vs_alert_tags": confusion(
                labels, ids(lambda r: r["severity"] in {"ERROR", "CRITICAL"}), ingested),
            "statistical_flags_vs_alert_tags": confusion(labels, ids(lambda r: r["verdict"] == "anomaly"), ingested),
            "finding_counts": dict(Counter(row["verdict"] for row in rows)),
        }
    return report


def hadoop_labels_and_members(archive):
    labels, logs = {}, {}
    for line in archive.read("abnormal_label.txt").decode().splitlines():
        if line.startswith("### "):
            application = line.removeprefix("### ")
        elif line in {"Normal:", "Machine down:", "Network disconnection:", "Disk full:"}:
            fault = line.rstrip(":")
        elif line.startswith("+ application_"):
            labels[line[2:].strip()] = (application, fault)
    for name in archive.namelist():
        if name.endswith(".log"):
            logs.setdefault(name.split("/")[0], []).append(name)
    return labels, logs


def hadoop(folder, path):
    if not path.is_file():
        return {"status": "missing dataset"}
    if hashlib.sha256(path.read_bytes()).hexdigest() != HADOOP_DIGEST:
        raise ValueError("Hadoop archive checksum mismatch")
    store = Store(folder / "hadoop.sqlite3")
    jobs = {}
    with ZipFile(path) as archive:
        labels, logs = hadoop_labels_and_members(archive)
        for job in sorted(labels.keys() & logs.keys()):
            records = []
            excluded = 0
            excluded_diagnostics = 0
            excluded_nonzero_exits = 0
            history_states = set()
            history_job = "job_" + job.removeprefix("application_")
            categories = Counter()
            for name in sorted(logs[job]):
                for line in archive.read(name).decode(errors="replace").splitlines():
                    if history_job in line and ".jhist" in line:
                        history_states.update(state for state in ("SUCCEEDED", "FAILED", "KILLED")
                                              if f"-{state}-" in line)
                    if match := HADOOP_HEADER.match(line):
                        stamp, level, service, message = match.groups()
                        records.append((stamp, {"timestamp": stamp, "level": level, "service": service, "message": message}))
                        if category := diagnostic_signal(message):
                            categories[category] += 1
                    elif line.strip():
                        excluded += 1
                        excluded_diagnostics += bool(diagnostic_signal(line))
                        excluded_nonzero_exits += bool(re.search(r"\bexit code (?:is |: ?)?-?[1-9][0-9]*\b", line, re.I))
            if not records:
                continue
            records.sort(key=lambda item: item[0])
            watched = folder / f"{job}.jsonl"
            watched.write_text("".join(json.dumps(row) + "\n" for _, row in records))
            source = store.source(watched, "live", job)
            ingested = 0
            while delta := tail(store, source, watched):
                ingested += delta
            if ingested != len(records):
                raise RuntimeError(f"{job} ingested {ingested} of {len(records)} records")
            row = store.rows("SELECT sum(severity IN ('ERROR','CRITICAL')) AS errors, "
                             "sum(verdict='anomaly') AS anomalies FROM events WHERE source=?", (source["id"],))[0]
            jobs[job] = {
                "application": labels[job][0], "injected_fault": labels[job][1], "records": ingested,
                "unparsed_nonempty_lines": excluded, "diagnostic_messages": sum(categories.values()),
                "excluded_lines_with_diagnostics": excluded_diagnostics,
                "excluded_lines_with_nonzero_exit": excluded_nonzero_exits,
                "matching_job_history_states": sorted(history_states),
                "diagnostic_categories": dict(categories), "logger_count": len({event["service"] for _, event in records}),
                "containers": len(logs[job]), **row,
            }
    positive = {job for job, row in jobs.items() if row["injected_fault"] != "Normal"}
    signals = score_sessions(jobs, positive)
    signal_free = sorted(job for job in positive if not any(jobs[job][key] for key in
                                                           ("errors", "anomalies", "diagnostic_messages")))
    by_fault = {}
    for fault in sorted({row["injected_fault"] for row in jobs.values()}):
        group = [row for row in jobs.values() if row["injected_fault"] == fault]
        by_fault[fault] = {"jobs": len(group), **{
            key: sum(row[key] > 0 for row in group) for key in ("errors", "anomalies", "diagnostic_messages")
        }}
    return {"jobs": len(jobs), "externally_labelled_fault_runs": len(positive),
            "records": sum(row["records"] for row in jobs.values()), "logs_with_structured_duration": 0,
            "labels_without_ingested_logs": sorted(labels.keys() - jobs.keys()),
            **signals, "by_fault": by_fault, "fault_runs_without_selected_signals": signal_free,
            "fault_run_observability": {
                "matching_succeeded_history_filename": sum("SUCCEEDED" in jobs[job]["matching_job_history_states"] for job in positive),
                "matching_failed_or_killed_history_filename": sum(
                    bool({"FAILED", "KILLED"} & set(jobs[job]["matching_job_history_states"])) for job in positive
                ),
                "signal_free_with_succeeded_history_filename": sum(
                    "SUCCEEDED" in jobs[job]["matching_job_history_states"] for job in signal_free
                ),
                "signal_free_with_excluded_nonzero_exit": sum(jobs[job]["excluded_lines_with_nonzero_exit"] > 0 for job in signal_free),
            },
            "details": jobs,
            "unit": "Job with one or more signals. Labels describe fault injection, without verifying terminal job failure."}


def score_sessions(rows, positive):
    groups = {
        "declared_error_signals": {key for key, row in rows.items() if row["errors"]},
        "statistical_signals": {key for key, row in rows.items() if row["anomalies"]},
        "diagnostic_signals": {key for key, row in rows.items() if row["diagnostic_messages"]},
    }
    groups["any_observed_signal"] = set.union(*groups.values())
    return {name: confusion(positive, values, len(rows)) for name, values in groups.items()}


def openstack(folder, path):
    """External challenge on whole instance streams. Labels select abnormal instances for scoring."""
    if not path.is_file():
        return {"status": "missing dataset"}
    with path.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != OPENSTACK_DIGEST:
            raise ValueError("OpenStack archive checksum mismatch")
    store = Store(folder / "openstack.sqlite3")
    sessions = {}
    with open_tar(path) as archive:
        with archive.extractfile("anomaly_labels.txt") as labels:
            positive = set(re.findall(UUID, labels.read().decode()))
        streams = {}
        for name in ("openstack_normal1.log", "openstack_normal2.log", "openstack_abnormal.log"):
            with archive.extractfile(name) as log:
                for line in log:
                    header = OPENSTACK_HEADER.match(line.decode(errors="replace"))
                    if not header:
                        continue
                    stamp, level, service, message = header.groups()
                    instance = INSTANCE.search(message)
                    if not instance:
                        continue
                    identifier = instance[1].lower()
                    if (name == "openstack_abnormal.log") != (identifier in positive):
                        continue
                    row = {"timestamp": stamp, "service": service, "level": level, "message": message.rstrip()}
                    if response := HTTP_RESPONSE.search(message):
                        row.update(status=int(response[1]), duration_ms=float(response[2]) * 1000)
                    streams.setdefault(identifier, []).append(row)
        for identifier, rows in streams.items():
            watched = folder / f"vm-{identifier}.jsonl"
            watched.write_text("".join(json.dumps(row) + "\n" for row in sorted(rows, key=lambda row: row["timestamp"])))
            source = store.source(watched, "live", identifier)
            while tail(store, source, watched):
                pass
            sessions[identifier] = store.rows(
                "SELECT count(*) AS records,sum(severity IN ('ERROR','CRITICAL')) AS errors, "
                "sum(verdict='anomaly') AS anomalies,"
                "sum(json_extract(parameters,'$.diagnostic') IS NOT NULL) AS diagnostic_messages "
                "FROM events WHERE source=?", (source["id"],))[0]
            assert sessions[identifier]["records"] == len(rows)
    return {"instances": len(sessions), "labelled_fault_instances": len(sessions.keys() & positive),
            "missing_labelled_instances": sorted(positive - sessions.keys()),
            "records": sum(row["records"] for row in sessions.values()),
            "fault_instance_observability": [
                {"records": len(streams[key]), "duration_records": sum("duration_ms" in row for row in streams[key]),
                 "source_severities": dict(Counter(row["level"] for row in streams[key])),
                 "http_statuses": dict(Counter(row["status"] for row in streams[key] if "status" in row))}
                for key in sorted(positive & sessions.keys())
            ],
            **score_sessions(sessions, sessions.keys() & positive),
            "unit": "Whole UUID-linked instance stream from normal files or explicitly labelled abnormal VMs."}


def run(bgl_path, hadoop_path, openstack_path):
    with TemporaryDirectory(prefix="signaldeck-live-eval-") as temporary:
        folder = Path(temporary)
        return {"controlled": controlled(folder), "mixed_incidents": mixed_incidents(folder), "bgl": bgl(folder, bgl_path),
                "hadoop": hadoop(folder, hadoop_path), "openstack": openstack(folder, openstack_path)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bgl", type=Path, default=ROOT / ".local/BGL_2k.log")
    parser.add_argument("--hadoop", type=Path, default=ROOT / ".local/Hadoop.zip")
    parser.add_argument("--openstack", type=Path, default=ROOT / ".local/OpenStack.tar.gz")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-live.json")
    args = parser.parse_args()
    report = run(args.bgl, args.hadoop, args.openstack)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
