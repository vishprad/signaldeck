"""Compare the baseline, rolling and adaptive live detectors on development evidence.

Development evidence only: the independent-validation capture, the rolling-detection captures,
labelled event-time scenarios and an accelerated adaptation replay. The fresh holdout
(scripts/validate_fresh_holdout.py) is reserved and is not read here.
"""

import argparse
import json
import resource
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.adaptive_scenarios import START, scenarios
from scripts.validate_live_detector import SOURCES, confusion, measure, read_jsonl, workload
from signaldeck.parsing import parse
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("baseline", "rolling", "adaptive")
FLAGGED = "anomaly"


def ingest(lines, arm, database, name, service=None):
    """Ingest lines as one live source in event-time order, the way the watcher would."""
    store = Store(database, live_detector=arm)
    source = store.source(database.parent / f"{name}.log", "live", name)
    records, observed = [], START
    for index, line in enumerate(lines):
        event = parse(line, observed, service or name)
        # A live watcher stamps unparsed lines with observation time, slightly after the last record.
        observed = event.ts + .05
        records.append((f"{name}:{index}", event))
    for offset in range(0, len(records), 500):
        store.ingest(source, records[offset:offset + 500])
    rows = store.rows("SELECT e.id,e.ts,e.trace,e.verdict,e.reason,e.severity,e.message,x.incident FROM events e "
                      "LEFT JOIN incident_events x ON x.event=e.id ORDER BY e.id")
    return store, rows


def flags_by_trace(rows):
    flags = defaultdict(lambda: {"anomaly": False, "incident": set(), "verdicts": Counter()})
    for row in rows:
        if not row["trace"]:
            continue
        entry = flags[row["trace"]]
        entry["anomaly"] |= row["verdict"] == FLAGGED
        entry["verdicts"][row["verdict"]] += 1
        if row["incident"] is not None:
            entry["incident"].add(row["incident"])
    return flags


def score_scenario(rows, labels):
    flags = flags_by_trace(rows)
    phases = {}
    for label in labels:
        phase = phases.setdefault(label.phase, {"kind": label.kind, "start": label.ts, "labels": []})
        phase["labels"].append(label)
    report = {}
    for name, phase in phases.items():
        items = phase["labels"]
        flagged = [bool(flags[item.trace]["anomaly"] or flags[item.trace]["incident"]) for item in items]
        expected = [item.failed for item in items]
        false_flags = [item.ts for item, flag in zip(items, flagged, strict=False) if flag and not item.failed]
        detected = [item.ts for item, flag in zip(items, flagged, strict=False) if flag and item.failed]
        failed_ts = [item.ts for item in items if item.failed]
        incidents_failed = {i for item in items if item.failed for i in flags[item.trace]["incident"]}
        incidents_healthy = {i for item in items if not item.failed for i in flags[item.trace]["incident"]}
        end = items[-1].ts
        report[name] = {
            "kind": phase["kind"], "operations": len(items), "failed": sum(expected),
            "flagged": confusion(expected, flagged),
            "verdicts": dict(sum((flags[item.trace]["verdicts"] for item in items), Counter())),
            "episode_detected": bool(detected) if failed_ts else None,
            "first_detection_delay_ms": (min(detected) - min(failed_ts)) * 1000 if detected else None,
            "regression_flagged_in_final_third": (sum(flag for item, flag in zip(items, flagged, strict=False) if item.ts >= phase["start"] + (end - phase["start"]) * 2 / 3)
                                                  if phase["kind"] == "regression" else None),
            "adaptation_seconds": (max(false_flags) - phase["start"]) if false_flags else 0.0,
            "incidents_for_failures": len(incidents_failed),
            "incidents_with_healthy_operations": len(incidents_healthy),
        }
    return report


def run_scenarios(workdir):
    results = {}
    for name, rows in scenarios().items():
        lines = [line for line, _ in rows]
        labels = [label for _, label in rows]
        results[name] = {}
        for arm in ARMS:
            _, stored = ingest(lines, arm, workdir / f"{arm}-{name.replace(' ', '-')}.sqlite3", "svc")
            results[name][arm] = score_scenario(stored, labels)
    return results


def run_independent(capture, workdir):
    """Re-ingest the development capture with each arm and score it with the validation scorer."""
    reports = {}
    for arm in ARMS:
        all_rows, outcomes_all, details = [], [], {}
        for name in SOURCES:
            lines = (capture / f"{name}.log").read_text().splitlines()
            _, rows = ingest(lines, arm, workdir / f"{arm}-{name}.sqlite3", name)
            outcomes = read_jsonl(capture / f"{name}-outcomes.jsonl")
            merged = {}
            for row in rows:
                entry = merged.setdefault(row["id"], dict(row, label=name))
                if row["incident"] is not None:
                    entry["incident"], entry["first_seen_at"] = row["incident"], row["ts"]
                else:
                    entry.pop("incident", None)
            events = list(merged.values())
            details[name] = workload(events, outcomes)
            all_rows += events
            outcomes_all += outcomes
        anomaly = {row["trace"] for row in all_rows if row["verdict"] == FLAGGED}
        incident = {row["trace"] for row in all_rows if "incident" in row}
        expected = [item["failed"] for item in outcomes_all]
        episodes = [phase for result in details.values() for phase in result.values()
                    if phase["incident"]["true_positives"] + phase["incident"]["misses"] > 0]
        reports[arm] = {
            "anomaly": confusion(expected, [item["trace"] in anomaly for item in outcomes_all]),
            "incident": confusion(expected, [item["trace"] in incident for item in outcomes_all]),
            "failure_episodes": len(episodes),
            "episodes_linked_to_incidents": sum(phase["incident"]["true_positives"] > 0 for phase in episodes),
            "workloads": details,
        }
    return reports


def run_rolling_captures(folders, workdir):
    reports = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        reports[folder.name] = {}
        for app in ("node", "sqlite"):
            labels = read_jsonl(folder / f"{app}-labels.jsonl")
            lines = (folder / f"{app}.jsonl").read_text().splitlines()
            reports[folder.name][app] = {}
            for arm in ARMS:
                _, rows = ingest(lines, arm, workdir / f"{arm}-{folder.name}-{app}.sqlite3", app)
                flagged = {row["trace"] for row in rows if row["verdict"] == FLAGGED}
                reports[folder.name][app][arm] = confusion([row["failure"] for row in labels],
                                                           [row["id"] in flagged for row in labels])
    return reports


def adaptation_replay(capture, workdir):
    """Accelerated timeline of measured encoder records: a legitimate size step and a same-workload slowdown."""
    raw = read_jsonl(capture / "artifact-encoder.log")
    phase = {row["trace"]: row["phase"] for row in read_jsonl(capture / "artifact-encoder-outcomes.jsonl")}
    small = [row for row in raw if phase[row["request_id"]] == "small artifacts"]
    large = [row for row in raw if phase[row["request_id"]] == "legitimate size step"]
    slow_small = [dict(row, duration_ms=row["duration_ms"] * 60 + 150) for row in small]
    timelines = {
        "legitimate size step": [("initial small", 45, small), ("large 0–30 s", 30, large), ("large 30–900 s", 870, large),
                                 ("large 900–1,110 s", 210, large), ("return to small", 45, small)],
        "same-workload slowdown (negative control)": [("initial small", 45, small), ("slow 0–30 s", 30, slow_small),
                                                      ("slow 30–900 s", 870, slow_small), ("slow 900–1,110 s", 210, slow_small)],
    }
    results = {}
    for title, phases in timelines.items():
        lines, names = [], []
        for name, seconds, records in phases:
            for index in range(seconds * 4):
                order = len(lines)
                lines.append(json.dumps(dict(records[index % len(records)], timestamp=START + order / 4, request_id=f"r-{order}")))
                names.append(name)
        results[title] = {}
        for arm in ARMS:
            _, rows = ingest(lines, arm, workdir / f"{arm}-{len(results)}-replay.sqlite3", "artifact-encoder")
            counts = defaultdict(Counter)
            seen = set()
            for row, name in zip((r for r in rows if not (r["id"] in seen or seen.add(r["id"]))), names, strict=True):
                counts[name]["operations"] += 1
                counts[name]["anomalies"] += row["verdict"] == FLAGGED
                counts[name]["workload shift"] += row["verdict"] == "workload shift"
            results[title][arm] = {name: dict(value) for name, value in counts.items()}
    return results


def resources(capture, arm, repeats=5):
    lines = {name: (capture / f"{name}.log").read_text().splitlines() for name in SOURCES}
    normal = [line for line, _ in scenarios()["prolonged normal traffic"]]
    wall, cpu, count, state = [], [], 0, None
    for _ in range(repeats):
        with TemporaryDirectory(prefix="signaldeck-adaptive-perf-") as folder:
            begin, cpu_begin = time.perf_counter(), time.process_time()
            count = 0
            for name, content in [*lines.items(), ("normal", normal)]:
                store, rows = ingest(content, arm, Path(folder) / f"{name}.sqlite3", name)
                count += len({row["id"] for row in rows})
                if arm == "adaptive" and name == "normal":
                    state = store.adaptive.size()
            wall.append((time.perf_counter() - begin) * 1000)
            cpu.append((time.process_time() - cpu_begin) * 1000)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"records": count, "wall_ms": measure(wall), "cpu_ms": measure(cpu),
            "events_per_second": count / (sorted(wall)[len(wall) // 2] / 1000),
            "per_event_ms": sorted(wall)[len(wall) // 2] / count,
            "peak_rss_mib": peak / (1024 * 1024 if sys.platform == "darwin" else 1024),
            "retained_state_samples_after_normal_run": state}


def promotion(result):
    """Criteria for making the adaptive detector the default, checked on development evidence."""
    checks = {}
    rolling_captures = result["rolling_captures"]
    checks["no recall loss on rolling captures"] = all(
        (arms["adaptive"]["recall"] or 0) >= (arms["rolling"]["recall"] or 0)
        for folder in rolling_captures.values() for arms in folder.values())
    checks["false-positive rate not higher on rolling captures"] = all(
        arms["adaptive"]["false_positive_rate"] <= arms["rolling"]["false_positive_rate"]
        for folder in rolling_captures.values() for arms in folder.values())
    independent = result["independent_capture"]
    checks["independent capture: recall up and FPR down"] = (
        independent["adaptive"]["incident"]["recall"] > independent["rolling"]["incident"]["recall"]
        and independent["adaptive"]["incident"]["false_positive_rate"] < independent["rolling"]["incident"]["false_positive_rate"])
    scenario = result["scenarios"]
    checks["legitimate changes not flagged"] = all(
        phase["flagged"]["false_positives"] == 0
        for runs in scenario.values() for phase in runs["adaptive"].values() if phase["kind"] in {"legitimate change", "normal"})
    checks["regressions flagged through their final third"] = all(
        phase["regression_flagged_in_final_third"] > 0
        for runs in scenario.values() for phase in runs["adaptive"].values() if phase["kind"] == "regression")
    replay = result["adaptation_replay"]["same-workload slowdown (negative control)"]["adaptive"]
    checks["slowdown control flagged after the reference horizon"] = replay["slow 900–1,110 s"]["anomalies"] == replay["slow 900–1,110 s"]["operations"]
    perf = result["resources"]
    checks["throughput within 20% of rolling"] = perf["adaptive"]["events_per_second"] >= .8 * perf["rolling"]["events_per_second"]
    return {"checks": checks, "promote": all(checks.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, default=ROOT / ".local/independent-validation/dev")
    parser.add_argument("--rolling", type=Path, nargs="*", default=[ROOT / ".local/rolling/steady", ROOT / ".local/rolling/dense"])
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-adaptive-detection.json")
    parser.add_argument("--resource-arm", choices=ARMS)
    args = parser.parse_args()
    if args.resource_arm:
        print(json.dumps(resources(args.capture, args.resource_arm)))
        return
    with TemporaryDirectory(prefix="signaldeck-adaptive-eval-") as folder:
        workdir = Path(folder)
        result = {
            "scope": "Development evidence only. The fresh holdout is reserved.",
            "independent_capture_sha256": json.loads((args.capture / "manifest.json").read_text()),
            "independent_capture": run_independent(args.capture, workdir),
            "rolling_captures": run_rolling_captures(args.rolling, workdir),
            "scenarios": run_scenarios(workdir),
            "adaptation_replay": adaptation_replay(args.capture, workdir),
        }
    # Separate processes so peak memory is attributable to one arm.
    result["resources"] = {arm: json.loads(subprocess.run(
        [sys.executable, "-m", "scripts.evaluate_adaptive_detection", "--capture", str(args.capture), "--resource-arm", arm],
        check=True, capture_output=True, text=True, cwd=ROOT).stdout) for arm in ARMS}
    result["promotion"] = promotion(result)
    args.output.write_text(json.dumps(result, indent=2, default=list) + "\n")
    print(json.dumps(result["promotion"], indent=2))


if __name__ == "__main__":
    main()
