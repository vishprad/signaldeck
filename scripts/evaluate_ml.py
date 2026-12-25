"""Compare models on complete HDFS traces with duplicate-template groups held together."""
import argparse
import hashlib
import itertools
import json
import math
import re
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from sklearn.ensemble import IsolationForest
from sklearn.feature_extraction import FeatureHasher
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_recall_curve
from sklearn.preprocessing import StandardScaler

REVISION = "289e18b1e4b45eae891d24b2d0f2c021a4e4d6c9"
SHA256 = "6df4b8cc5ac8444edd89afb8065ce0b3b069cc98b173d9c0211f3336d59cb731"
VOLATILE = re.compile(r"blk_-?\d+|(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?|/(?:[\w.-]+/)+[\w.-]+|\b-?\d+\b")
SEED = 42


def template(line):
    return VOLATILE.sub("<v>", " ".join(line.lower().split()))


@lru_cache(maxsize=65_536)
def template_id(pattern):
    return hashlib.blake2s(pattern.encode(), digest_size=8).hexdigest()


def feature_rows(path):
    seen = set()
    for batch in pq.ParquetFile(path).iter_batches(batch_size=1024, columns=["block_id", "text", "label"]):
        for row in batch.to_pylist():
            if row["block_id"] in seen:
                raise ValueError("Duplicate block IDs in source shard")
            seen.add(row["block_id"])
            lines = row["text"].splitlines()
            patterns = [template(line) for line in lines]
            ids = [template_id(pattern) for pattern in patterns]
            # Collapse repeats for grouping. Exact and run-length variants stay in the same partition.
            shape = tuple(key for key, _ in itertools.groupby(ids))
            family = hashlib.blake2s("|".join(shape).encode(), digest_size=8).hexdigest()
            counts = Counter(f"event:{key}" for key in ids)
            counts.update(f"pair:{a}/{b}" for a, b in itertools.pairwise(ids))
            severity = sum(line.split(" ", 1)[0].upper() in {"WARN", "ERROR", "FATAL"} for line in lines)
            yield family, row["block_id"], int(row["label"]), ids, counts, severity, patterns[:3]


def partition(family):
    bucket = int(family, 16) % 100
    return "train" if bucket < 60 else "validation" if bucket < 80 else "test"


def signature(row, *, transitions):
    # Event counts determine all retained aggregate features except the explicit severity count.
    counts = ((key, count) for key, count in row[4].items() if transitions or key.startswith("event:"))
    return row[5], tuple(sorted(counts))


def grouped_splits(rows):
    parents = {}
    seen = {}

    def root(family):
        parents.setdefault(family, family)
        while parents[family] != family:
            parents[family] = parents[parents[family]]
            family = parents[family]
        return family

    for row in rows:
        previous = seen.setdefault(signature(row, transitions=False), row[0])
        left, right = sorted((root(row[0]), root(previous)))
        parents[right] = left
    return {family: root(family) for family in parents}


def overlap(rows, groups, *, transitions):
    observed = {}
    for row in rows:
        key = signature(row, transitions=transitions)
        split = partition(groups.get(row[0], row[0]))
        observed.setdefault(key, Counter())[split] += 1
    shared = [counts for counts in observed.values() if len(counts) > 1]
    return {"signatures_across_partitions": len(shared), "test_blocks_sharing_signature":
            sum(counts["test"] for counts in shared if counts["train"] or counts["validation"])}


def metrics(labels, scores, cutoff):
    tn, fp, fn, tp = map(int, confusion_matrix(labels, scores >= cutoff, labels=[0, 1]).ravel())
    return {
        "precision": tp / max(1, tp + fp), "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn), "false_positive_rate": fp / max(1, fp + tn),
        "confusion_matrix": [[tn, fp], [fn, tp]],
    }


def threshold(labels, scores):
    precision, recall, thresholds = precision_recall_curve(labels, scores)
    f1 = 2 * precision[:-1] * recall[:-1] / np.maximum(1e-9, precision[:-1] + recall[:-1])
    tied = np.flatnonzero(f1 == max(f1))
    return float(thresholds[tied[-1]])


def evaluate_split(rows, groups, *, ablate=False):
    splits = {name: [] for name in ("train", "validation", "test")}
    for row in rows:
        splits[partition(groups.get(row[0], row[0]))].append(row)
    summary = {
        name: {"blocks": len(rows), "anomalies": sum(row[2] for row in rows),
               "groups": len({groups.get(row[0], row[0]) for row in rows})} for name, rows in splits.items()
    }
    if any(not 0 < item["anomalies"] < item["blocks"] for item in summary.values()):
        raise ValueError(f"Deterministic group split lacks both labels: {summary}")
    train, validation, test = (splits[name] for name in splits)
    train_normal = [row for row in train if row[2] == 0]
    vocabulary = Counter(key for row in train_normal for key in row[3])
    transitions = Counter(pair for row in train_normal for pair in itertools.pairwise(row[3]))
    expected_length = np.median([len(row[3]) for row in train_normal])
    mad = max(1.0, np.median([abs(len(row[3]) - expected_length) for row in train_normal]))
    frontend = FeatureHasher(n_features=128, input_type="dict", alternate_sign=False)

    def features(rows, *, without_transitions=False):
        items = ({key: count for key, count in row[4].items() if key.startswith("event:")}
                 if without_transitions else row[4] for row in rows)
        vectors = frontend.transform(items).toarray()
        stats = np.asarray([
            [len(row[3]), row[5], len(set(row[3])),
             sum(key not in vocabulary for key in row[3]),
             sum(pair not in transitions for pair in itertools.pairwise(row[3]))]
            for row in rows
        ])
        return np.log1p(np.column_stack((vectors, stats[:, :4] if without_transitions else stats)))

    def statistical(rows):
        return np.asarray([abs(len(row[3]) - expected_length) / mad + 2 * row[5] for row in rows])

    total = sum(vocabulary.values()) + len(vocabulary) + 1

    def frequency(rows):
        return np.asarray([
            sum(-math.log((vocabulary[key] + 1) / total) for key in row[3]) / max(1, len(row[3]))
            for row in rows
        ])

    training_vectors = features(train)
    labels = np.asarray([row[2] for row in train])
    forest = IsolationForest(n_estimators=80, max_samples=512, random_state=SEED, n_jobs=2)
    forest.fit(training_vectors[labels == 0])
    scale = StandardScaler()
    regression = LogisticRegression(max_iter=350, class_weight="balanced", random_state=SEED)
    regression.fit(scale.fit_transform(training_vectors), labels)

    def isolation(rows):
        return -forest.score_samples(features(rows))

    def supervised(rows):
        return regression.decision_function(scale.transform(features(rows)))

    test_labels = np.asarray([row[2] for row in test])
    validation_labels = np.asarray([row[2] for row in validation])
    methods = {"Robust length + severity": statistical, "Template frequency": frequency,
               "Isolation Forest": isolation, "Logistic regression": supervised}
    if ablate:
        event_vectors = features(train, without_transitions=True)
        event_scale = StandardScaler()
        event_regression = LogisticRegression(max_iter=350, class_weight="balanced", random_state=SEED)
        event_regression.fit(event_scale.fit_transform(event_vectors), labels)

        def event_only(rows):
            return event_regression.decision_function(event_scale.transform(features(rows, without_transitions=True)))

        methods["Logistic regression without transitions"] = event_only

    # Freeze each threshold and the model choice using validation before scoring test rows.
    results = {}
    for name, scorer in methods.items():
        v_scores = scorer(validation)
        cutoff = threshold(validation_labels, v_scores)
        results[name] = {"threshold": cutoff, "validation": metrics(validation_labels, v_scores, cutoff)}
    winner = max(results, key=lambda name: results[name]["validation"]["f1"])
    for name, scorer in methods.items():
        tic = time.perf_counter()
        scores = scorer(test)
        milliseconds = (time.perf_counter() - tic) * 1_000
        results[name].update(test_inference_ms=round(milliseconds, 2),
                             test=metrics(test_labels, scores, results[name]["threshold"]))
    winner_cutoff = results[winner]["threshold"]
    verdicts = methods[winner](test) >= winner_cutoff

    def errors(label, decision):
        grouped = Counter((len(row[3]), row[5], sum(key not in vocabulary for key in row[3]))
                          for row, predicted in zip(test, verdicts, strict=False)
                          if row[2] == label and predicted == decision)
        return [{"events": int(length), "warn_or_error": int(level), "unseen_events": int(unseen), "blocks": count}
                for (length, level, unseen), count in grouped.most_common(6)]

    return {
        "partitions": summary, "selected_on_validation": winner, "models": results,
        "test_error_profiles": {"false_positives": errors(0, True), "missed_anomalies": errors(1, False)},
    }


def run(path, output):
    started = time.perf_counter()
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != SHA256:
            raise ValueError("Benchmark shard checksum differs from the expected digest")
    rows = list(feature_rows(path))
    strict_groups = grouped_splits(rows)
    baseline = evaluate_split(rows, {})
    strict = evaluate_split(rows, strict_groups, ablate=True)
    audits = {
        label: {kind: overlap(rows, groups, transitions=transitions)
                for kind, transitions in (("full", True), ("without_transitions", False))}
        for label, groups in (("original", {}), ("strict", strict_groups))
    }
    if any(audit["signatures_across_partitions"] for audit in audits["strict"].values()):
        raise RuntimeError("Identical pre-hash feature signatures cross the strict split")
    result = {
        "dataset": "LogHub HDFS_v1 block-level dev shard", "revision": REVISION,
        "checksum": SHA256, "split_method": "Group normalized run-collapsed sequences and identical pre-hash event-count signatures",
        **strict, "original_split": baseline, "pre_hash_overlap": audits,
        "duration_seconds": round(time.perf_counter() - started, 2),
        "scope": "Block-level offline benchmark. The dashboard uses a separate online service baseline.",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(".local/hdfs-dev.parquet"))
    parser.add_argument("--output", type=Path, default=Path("docs/metrics-ml.json"))
    args = parser.parse_args()
    run(args.data, args.output)
