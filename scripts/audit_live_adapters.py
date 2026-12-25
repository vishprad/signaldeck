"""Audit recoverable evidence separately from fault and terminal-outcome labels."""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZipFile

from scripts.evaluate_live import (
    HADOOP_DIGEST,
    HADOOP_HEADER,
    INSTANCE,
    OPENSTACK_DIGEST,
    OPENSTACK_HEADER,
    ROOT,
    UUID,
    hadoop_labels_and_members,
)
from signaldeck.detection import diagnostic_signal
from signaldeck.parsing import REQUEST_CONTEXT

EXIT = re.compile(r"\bexit(?:\s+code|Code)\s*(?:is\s+|[:=]\s*)?(-?[1-9]\d*)\b", re.I)
POWER_MISMATCH = re.compile(r"found (\d+) instances in the database and (\d+) instances on the hypervisor")
ALL_UUID = re.compile(UUID, re.I)


def verified(path, expected):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {path.name}")


def hadoop(path, previous):
    verified(path, HADOOP_DIGEST)
    details = {}
    with ZipFile(path) as archive:
        labels, members = hadoop_labels_and_members(archive)
        for job in sorted(labels.keys() & members.keys()):
            counts, codes, signatures = Counter(), Counter(), set()
            for filename in sorted(members[job]):
                has_header = False
                for line in archive.read(filename).decode(errors="replace").splitlines():
                    if HADOOP_HEADER.match(line):
                        has_header = True
                        continue
                    category = diagnostic_signal(line)
                    exit_status = EXIT.search(line)
                    if category or exit_status:
                        counts["preceding_header" if has_header else "untimed"] += 1
                        if category:
                            counts[category] += 1
                            signatures.add(category)
                        if exit_status:
                            codes[exit_status[1]] += 1
            details[job] = {"injection": labels[job][1], "excluded": dict(counts), "exit_codes": dict(codes),
                            "diagnostic_classes": sorted(signatures)}
    missed = previous["fault_runs_without_selected_signals"]
    groups = {}
    for name, ids in (("injected", [job for job in details if details[job]["injection"] != "Normal"]),
                      ("normal", [job for job in details if details[job]["injection"] == "Normal"]),
                      ("previously_signal_free_injected", missed)):
        groups[name] = {"runs": len(ids),
                        "recoverable_diagnostic_runs": sum(bool(details[job]["diagnostic_classes"]) for job in ids),
                        "nonzero_process_exit_runs": sum(bool(details[job]["exit_codes"]) for job in ids),
                        "either_runs": sum(bool(details[job]["exit_codes"] or details[job]["diagnostic_classes"]) for job in ids),
                        "codes": dict(sum((Counter(details[job]["exit_codes"]) for job in ids), Counter()))}
    return {"groups": groups, "details": details, "job_history_outcomes": previous["fault_run_observability"]}


def openstack(path):
    verified(path, OPENSTACK_DIGEST)
    results = {}
    with open_tar(path) as archive:
        positive = set(re.findall(UUID, archive.extractfile("anomaly_labels.txt").read().decode()))
        for filename in ("openstack_normal1.log", "openstack_normal2.log", "openstack_abnormal.log"):
            counts, evidence, requests = Counter(), [], defaultdict(list)
            with archive.extractfile(filename) as logs:
                for line in logs:
                    text = line.decode(errors="replace").rstrip()
                    if not (match := OPENSTACK_HEADER.match(text)):
                        counts["nonheader"] += 1
                        continue
                    ts, level, service, body = match.groups()
                    parsed = INSTANCE.search(body)
                    request = REQUEST_CONTEXT.match(body)
                    req = request[1] if request else ""
                    # Only observations already seen in this request may support a contextual link.
                    previous = {identifier for stamp, identifier in requests.get(req, [])
                                if 0 <= (ts_seconds(ts) - stamp) <= 30}
                    direct = parsed[1].lower() if parsed else ""
                    context = direct or (next(iter(previous)) if len(previous) == 1 else "")
                    power = POWER_MISMATCH.search(body)
                    material = level in {"WARN", "WARNING", "ERROR", "CRITICAL", "FATAL"}
                    counts["records"] += 1
                    counts["direct_labelled"] += direct in positive
                    if material:
                        counts["adapter_excluded_severity"] += not direct or (filename == "openstack_abnormal.log") != (direct in positive)
                        counts["severity_context_linked_to_labelled"] += context in positive
                        counts["severity_mentions_labelled_uuid_anywhere"] += bool(positive.intersection(ALL_UUID.findall(body.lower())))
                    if power and power[1] != power[2]:
                        counts["power_mismatch"] += 1
                        if len(evidence) < 4:
                            evidence.append({"timestamp": ts, "service": service, "database": int(power[1]),
                                             "hypervisor": int(power[2]), "unique_recent_instance": bool(context),
                                             "linked_to_labelled_instance": context in positive})
                    if req and direct:
                        now = ts_seconds(ts)
                        requests[req] = [(stamp, identifier) for stamp, identifier in requests[req]
                                         if 0 <= now - stamp <= 30] + [(now, direct)]
            results[filename] = {"counts": dict(counts), "power_state_evidence": evidence}
    return results


def ts_seconds(stamp):
    from datetime import datetime
    return datetime.fromisoformat(stamp).replace(tzinfo=UTC).timestamp()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hadoop", type=Path, default=ROOT / ".local/Hadoop.zip")
    parser.add_argument("--openstack", type=Path, default=ROOT / ".local/OpenStack.tar.gz")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-live-adapters.json")
    args = parser.parse_args()
    previous = json.loads((ROOT / "docs/metrics-live.json").read_text())
    report = {"scope": "Previously examined development data.",
              "hadoop": hadoop(args.hadoop, previous["hadoop"]), "openstack": openstack(args.openstack)}
    args.output.write_text(json.dumps(report, indent=2) + "\n")
