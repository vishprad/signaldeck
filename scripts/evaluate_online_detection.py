"""Evaluate causal candidates on development fixtures and separately captured workloads."""
import argparse
import hashlib
import json
import resource
import time
from collections import Counter, defaultdict, deque
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from scripts.evaluate_live import ROOT, START, confusion, workload
from signaldeck.detection import detect, diagnostic_signal
from signaldeck.ingestion import tail
from signaldeck.live_features import BUCKET_SECONDS, FEATURES, SERVICE_LIMIT, RollingContexts, contextual_rule
from signaldeck.parsing import parse
from signaldeck.store import Store

METHODS = ("baseline", "contextual rule", "logistic regression", "isolation forest", "baseline + logistic")
DEPLOYED = "live deployment"
MODEL_SEED = 42
SUPERVISED_THRESHOLD = 0.65
ISOLATION_QUANTILE = 0.01
RUNS = 5


def development():
    events, labels, groups = [], [], []
    for index, (profile, offset, level, duration, positive, _) in enumerate(workload()):
        record = {"timestamp": START + offset, "service": profile, "level": level, "duration_ms": duration,
                  "message": "Dependency unavailable" if level == "ERROR" else "Request finished",
                  "request_id": f"event-{index}"}
        events.append(parse(json.dumps(record), START, profile))
        labels.append(positive)
        groups.append(profile)
    return events, np.asarray(labels), np.asarray(groups)


def features(events):
    baseline_history = defaultdict(lambda: deque(maxlen=96))
    contexts = RollingContexts()
    flags, vectors = [], []
    for event in events:
        diagnostic = diagnostic_signal(event.message)
        history = baseline_history[event.service]
        verdict, _, _ = detect(event, history, diagnostic)
        flags.append(verdict == "anomaly")
        history.append({"ts": event.ts, "severity": event.severity, "duration": event.duration, "template": event.template,
                        "verdict": verdict, "diagnostic": diagnostic})
        vectors.append(contexts.observe(0, event, diagnostic))
    return np.asarray(flags, dtype=bool), np.asarray(vectors)


def train(x, labels):
    classifier = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", random_state=MODEL_SEED))
    classifier.fit(x, labels)
    normal = x[~labels]
    forest = IsolationForest(n_estimators=48, max_samples=min(256, len(normal)), random_state=MODEL_SEED, n_jobs=1)
    forest.fit(normal)
    return classifier, forest, float(np.quantile(forest.score_samples(normal), ISOLATION_QUANTILE))


def predict(method, baseline, x, trained):
    if method == "baseline":
        return baseline
    if method == "contextual rule":
        return np.asarray([contextual_rule(tuple(row)) for row in x])
    classifier, forest, isolation_cutoff = trained
    if method == "isolation forest":
        return (x[:, 0] > 0) & (forest.score_samples(x) < isolation_cutoff)
    supervised = (x[:, 0] > 0) & (classifier.predict_proba(x)[:, 1] >= SUPERVISED_THRESHOLD)
    if method == "baseline + logistic":
        warm, declared, warn, diagnostic, server = x[:, :5].T > 0
        supervised = baseline | (supervised & warm & (declared | warn | diagnostic | server))
    return supervised


def scores(expected, predicted):
    return confusion(set(np.flatnonzero(expected)), set(np.flatnonzero(predicted)), len(expected))


def development_fit():
    events, labels, groups = development()
    original, x = features(events)
    flags = {method: np.zeros(len(labels), dtype=bool) for method in METHODS}
    for profile in sorted(set(groups)):
        mask = groups == profile
        models = train(x[~mask], labels[~mask])
        for method in METHODS:
            flags[method][mask] = predict(method, original[mask], x[mask], models)
    metrics = {method: scores(labels, observed) for method, observed in flags.items()}
    # Treat ties as eligible for independent testing. Improvement must come from a new workload.
    operating_point = metrics["baseline"]
    eligible = [method for method in METHODS[1:] if (metrics[method]["f1"] or 0) >= (operating_point["f1"] or 0)
                and metrics[method]["false_positive_rate"] <= operating_point["false_positive_rate"] + .01]
    best_candidate = max(METHODS[1:], key=lambda method: (metrics[method]["f1"] or 0, -metrics[method]["false_positive_rate"]))
    return (train(x, labels), {"leave_one_workload_out": metrics, "events": len(events), "profiles": sorted(set(groups)),
                              "eligible": eligible, "best_candidate_for_comparison": best_candidate})


def read_labels(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def workload_scores(events, labels, flags):
    event_ids = {event.trace for event in events}
    if event_ids != {row["id"] for row in labels}:
        raise ValueError("Independent workload outcomes do not match the observed requests")
    flagged = {}
    for event, alert in zip(events, flags, strict=True):
        if alert:
            flagged.setdefault(event.trace, event.ts)
    expected = np.asarray([row["failure"] for row in labels])
    injected = np.asarray([row["injected"] for row in labels])
    raised = np.asarray([row["id"] in flagged for row in labels])
    delay = [max(0.0, flagged[row["id"]] - row["started"]) for row in labels if row["failure"] and row["id"] in flagged]
    starts, episodes = [], []
    for index, failure in enumerate(expected):
        if failure:
            if not index or not expected[index - 1]:
                starts.append(labels[index]["started"])
                episodes.append([])
            if raised[index]:
                episodes[-1].append(flagged[labels[index]["id"]])
    return {"client_failures": scores(expected, raised), "injection_windows": scores(injected, raised),
            "healthy_slo_exceedances": sum(row["slow"] and not row["failure"] for row in labels),
            "matched_failure_delay_ms": quantiles([sample * 1000 for sample in delay]),
            "failure_episode_first_signal_ms": [max(0.0, min(alerts) - start) * 1000 if alerts else None
                                                 for alerts, start in zip(episodes, starts, strict=True)]}


def quantiles(values):
    if not values:
        return None
    return {"n": len(values), "median": float(median(values)), "p95": float(np.quantile(values, .95)),
            "min": min(values), "max": max(values)}


def app_ingest(source, service, target, observer=None, *, rolling=False):
    app = Store(target, observe_batch=observer, rolling_live=rolling)
    entry = app.source(source, "live", service)
    inserted = 0
    while delta := tail(app, entry, source):
        inserted += delta
    stored = app.rows("SELECT verdict,format FROM events ORDER BY id")
    if inserted != len(stored):
        raise ValueError("Watch-file ingestion did not persist all records")
    return stored


class Shadow:
    def __init__(self, methods, trained, *, retain=False):
        self.contexts = RollingContexts()
        self.methods, self.trained, self.retain = methods, trained, retain
        self.records = self.warm = self.transition_support = 0
        self.predictions = defaultdict(list)
        self.counts = Counter()
        self.events = []

    def __call__(self, source, batch):
        baseline = np.asarray([verdict == "anomaly" for _, _, verdict in batch])
        values = np.asarray([self.contexts.observe(source, event, diagnostic) for event, diagnostic, _ in batch])
        self.records += len(batch)
        self.warm += int(values[:, 0].sum())
        self.transition_support += int(values[:, FEATURES.index("transition_supported")].sum())
        for method in self.methods:
            flags = predict(method, baseline, values, self.trained)
            self.counts[method] += int(flags.sum())
            if self.retain:
                self.predictions[method].extend(flags)
        if self.retain:
            self.events.extend(event for event, _, _ in batch)


def timed_ingest(source, service, target, trained, method):
    observer = Shadow((method,), trained) if method not in {"baseline", DEPLOYED} else None
    stored = app_ingest(source, service, target, observer, rolling=method == DEPLOYED)
    if observer is not None:
        assert observer.records == len(stored)
        return len(stored), observer.counts[method]
    return len(stored), sum(row["verdict"] == "anomaly" for row in stored)


def benchmark(source, service, trained):
    # Both arms parse once through the real watcher and commit the same records.
    methods = (*METHODS, DEPLOYED)
    measurements = {method: defaultdict(list) for method in methods}
    for run in range(RUNS):
        order = methods[run:] + methods[:run]
        for method in order:
            with TemporaryDirectory(prefix="signaldeck-online-speed-") as folder:
                wall, cpu = time.perf_counter(), time.process_time()
                records, alerts = timed_ingest(source, service, Path(folder) / "bench.sqlite3", trained, method)
                elapsed = time.perf_counter() - wall
                target = measurements[method]
                target["wall_ms"].append(elapsed * 1000)
                target["cpu_ms"].append((time.process_time() - cpu) * 1000)
                target["events_per_second"].append(records / elapsed)
                target["records"].append(records)
                target["alerts"].append(alerts)
    return {method: {name: values if name in {"records", "alerts"} else quantiles(values)
                     for name, values in samples.items()} for method, samples in measurements.items()}


def memory(source, service, trained, method):
    import sys
    scale = 1024 if sys.platform == "darwin" else 1
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale
    with TemporaryDirectory(prefix="signaldeck-online-memory-") as folder:
        records, _ = timed_ingest(source, service, Path(folder) / "bench.sqlite3", trained, method)
        after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale
    return {"peak_mib": after / 1024, "prior_peak_mib": before / 1024, "records": records}


def holdout(folder, apache, trained):
    manifest = json.loads((folder / "manifest.json").read_text())
    for name, digest in manifest.items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Held-out capture changed: {name}")
    evaluations = {}
    workloads = ("node", "sqlite", "apache") if apache is not None else ("node", "sqlite")
    for app in workloads:
        source = apache if app == "apache" else folder / f"{app}.jsonl"
        observer = Shadow(METHODS, trained, retain=True)
        with TemporaryDirectory(prefix="signaldeck-online-parity-") as temporary:
            stored = app_ingest(source, app, Path(temporary) / "live.sqlite3", observer)
            deployed = app_ingest(source, app, Path(temporary) / "rolling.sqlite3", rolling=True)
        assert observer.records == len(stored)
        sample = observer.events
        flags = {method: np.asarray(values) for method, values in observer.predictions.items()}
        flags[DEPLOYED] = np.asarray([row["verdict"] == "anomaly" for row in deployed])
        if not np.array_equal(flags[DEPLOYED], flags["baseline"] | flags["contextual rule"]):
            raise ValueError(f"Deployed verdicts diverged from the baseline/contextual union for {app}")
        report = {"events": len(sample), "formats": dict(Counter(row["format"] for row in stored)),
                  "warm_events": observer.warm, "events_with_transition_support": observer.transition_support}
        if app != "apache":
            labels = read_labels(folder / f"{app}-labels.jsonl")
            report["client_requests"] = len(labels)
            report["capture_span_seconds"] = labels[-1]["ended"] - labels[0]["started"]
            report["largest_inter_request_gap_seconds"] = max(right["started"] - left["started"]
                                                               for left, right in zip(labels, labels[1:], strict=False))
            report["methods"] = {method: workload_scores(sample, labels, alerts) for method, alerts in flags.items()}
        else:
            report["methods"] = {method: {"alerts": int(alerts.sum()), "alert_fraction": float(alerts.mean())}
                                 for method, alerts in flags.items()}
            report["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        evaluations[app] = report
    return {"capture_sha256": manifest, "workloads": evaluations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdout", type=Path)
    parser.add_argument("--repeat", type=Path)
    parser.add_argument("--apache", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-rolling-detection.json")
    parser.add_argument("--memory-method", choices=(*METHODS, DEPLOYED))
    args = parser.parse_args()
    trained, development_report = development_fit()
    if args.memory_method:
        print(json.dumps(memory(args.apache, "apache", trained, args.memory_method)))
    else:
        report = {"features": FEATURES, "development": development_report,
                  "config": {"seed": MODEL_SEED, "supervised_threshold": SUPERVISED_THRESHOLD,
                             "isolation_fit_quantile": ISOLATION_QUANTILE, "bucket_seconds": BUCKET_SECONDS, "service_limit": SERVICE_LIMIT}}
        if args.holdout:
            report["holdout"] = holdout(args.holdout, args.apache, trained)
            if args.apache:
                report["development"]["apache_reference"] = report["holdout"]["workloads"].pop("apache")
            if args.repeat:
                report["repeat_capture"] = holdout(args.repeat, None, trained)
            timing_source = (args.repeat or args.holdout) / "node.jsonl"
            report["holdout"]["timing_source"] = {"name": timing_source.name,
                                                     "sha256": hashlib.sha256(timing_source.read_bytes()).hexdigest()}
            report["holdout"]["timing"] = benchmark(timing_source, "node", trained)
            import subprocess
            import sys
            report["holdout"]["memory"] = {
                method: json.loads(subprocess.check_output([sys.executable, "-m", "scripts.evaluate_online_detection",
                                   "--memory-method", method, "--apache", str(timing_source)], text=True))
                for method in (*METHODS, DEPLOYED)
            }
        args.output.write_text(json.dumps(report, indent=2) + "\n")
