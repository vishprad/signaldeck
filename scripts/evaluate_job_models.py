"""Compare completed-job scores on development Hadoop campaigns."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from scripts.evaluate_live import HADOOP_HEADER, confusion, hadoop_labels_and_members
from signaldeck.detection import diagnostic_signal
from signaldeck.parsing import template_for

ROOT = Path(__file__).resolve().parents[1]
VOLATILE = re.compile(r"\b(?:application|attempt|container|task|job)_[\w]+|\b[\w-]+(?:\.[\w-]+){2,}\b", re.I)


def load(path):
    with ZipFile(path) as archive:
        labels, members = hadoop_labels_and_members(archive)
        for job in sorted(labels.keys() & members.keys()):
            levels, logger, transitions = Counter(), set(), Counter()
            diagnostics = 0
            for filename in members[job]:
                previous = None
                for line in archive.read(filename).decode(errors="replace").splitlines():
                    if not (entry := HADOOP_HEADER.match(line)):
                        continue
                    _, level, service, message = entry.groups()
                    levels[level] += 1
                    logger.add(service)
                    diagnostics += bool(diagnostic_signal(message))
                    template, _ = template_for(VOLATILE.sub("<id>", message))
                    transition = (service, template)
                    if previous is not None:
                        transitions[previous, transition] += 1
                    previous = transition
            total = levels.total()
            if total:
                yield {
                    "id": job, "campaign": job.rsplit("_", 1)[0], "positive": labels[job][1] != "Normal",
                    "features": [np.log1p(total), np.log1p(len(members[job])), len(logger),
                                 (levels["ERROR"] + levels["FATAL"]) / total, levels["WARN"] / total,
                                 diagnostics / total],
                    "transitions": transitions,
                }


def score_campaigns(jobs):
    predictions = {name: set() for name in ("robust job statistics", "container transition novelty",
                                             "supervised logistic regression", "unsupervised isolation forest")}
    campaigns = sorted({job["campaign"] for job in jobs})
    for campaign in campaigns:
        training = [job for job in jobs if job["campaign"] != campaign]
        held_out = [job for job in jobs if job["campaign"] == campaign]
        normal = [job for job in training if not job["positive"]]
        counts = Counter()
        for job in normal:
            counts.update(job["transitions"])

        def novelty(job):
            return sum(count for pair, count in job["transitions"].items() if pair not in counts) / max(  # noqa: B023 - used within this iteration
                1, job["transitions"].total())

        def features(job):
            return [*job["features"], novelty(job)]

        # Fixed operating rules. No threshold selection on the outer campaign.
        normal_features = np.array([job["features"] for job in normal])
        center = np.median(normal_features, axis=0)
        spread = np.maximum(1.4826 * np.median(abs(normal_features - center), axis=0),
                            [0.25, 0.25, 1, 0.005, 0.005, 0.005])
        x = [features(job) for job in held_out]
        supervised = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", random_state=42))
        supervised.fit([features(job) for job in training], [job["positive"] for job in training])
        isolation = IsolationForest(n_estimators=100, contamination="auto", random_state=42)
        isolation.fit([features(job) for job in normal])
        scores = (
            np.max(abs(np.array([job["features"] for job in held_out]) - center) / spread, axis=1) > 6,
            np.array([novelty(job) for job in held_out]) > 0.10,
            supervised.predict(x),
            isolation.predict(x) == -1,
        )
        for flags, cases in zip(scores, predictions.values(), strict=True):
            cases.update(job["id"] for job, flag in zip(held_out, flags, strict=True) if flag)
    positive = {job["id"] for job in jobs if job["positive"]}
    return {"jobs": len(jobs), "campaigns": len(campaigns),
            "scope": "Development-only leave-one-campaign-out comparison on completed jobs. No runtime classifier.",
            "models": {name: confusion(positive, cases, len(jobs)) for name, cases in predictions.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hadoop", type=Path, default=ROOT / ".local/Hadoop.zip")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-job-models.json")
    args = parser.parse_args()
    report = score_campaigns(list(load(args.hadoop)))
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
