"""Reserved fresh holdout for the live detectors: new applications, failures and workload changes.

Written and fixed before any scoring. Run collection once after the detector is frozen, then score once.
Ground truth comes from independent checks (process return codes, client-side content checks),
recorded separately from the monitored logs.

Workloads (all real processes on loopback or temporary files, about 100 s, concurrent):
* tar-backup: the system tar archives a growing dataset. Legitimate change: the dataset grows
  (bytes field). Silent regression: compression switches to a slower level with no change marker.
  Failure: the destination becomes read-only (tar exits nonzero; exit code logged).
* asset-server: a Python HTTP app writing Combined Log Format with request time. Expected 404s on
  /favicon.ico. Failures: the required /manifest.json disappears (404 burst) and the backing store
  raises (500 burst). Legitimate change: a client switches to /manifest.json?full=1 with larger bodies.
* sqlite-backup: the sqlite3 CLI copies a database. Release marker: a new release adds an index
  build step (slower, healthy). Failure: another connection holds a write lock (locked warnings).
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("tar-backup", "asset-server", "sqlite-backup")
DETECTOR_FILES = ("adaptive", "workload", "detection", "live_features", "parsing", "store", "app")
DURATION = 100


def emit(stream, **fields):
    stream.write(json.dumps(fields, separators=(",", ":")) + "\n")
    stream.flush()


def pace(start, offset):
    time.sleep(max(0, start + offset - time.monotonic()))


def tar_backup(log, truth, work, start):
    data, dest = work / "data", work / "dest"
    data.mkdir()
    dest.mkdir()
    rng = os.urandom
    for index in range(20):
        (data / f"f{index}.txt").write_bytes(rng(1024) * 20)
    index, offset = 0, 0.0
    while offset < DURATION:
        pace(start, offset)
        phase, level = "healthy", "1"
        if 35 <= offset < 60:
            phase = "dataset growth"
            if len(list(data.iterdir())) < 120:
                for extra in range(20, 120):
                    (data / f"f{extra}.txt").write_bytes(rng(1024) * 20)
        elif offset >= 60 and len(list(data.iterdir())) > 20:
            for extra in range(20, 120):
                (data / f"f{extra}.txt").unlink(missing_ok=True)
        if 66 <= offset < 84:
            phase, level = "silent slower compression", "9"
        if 88 <= offset < 92:
            phase = "read-only destination"
            dest.chmod(stat.S_IRUSR | stat.S_IXUSR)
        else:
            dest.chmod(stat.S_IRWXU)
        trace = f"tar-{index}"
        target = dest / f"{trace}.tgz"
        begin = time.time()
        result = subprocess.run(["tar", "-cf", str(target), "--options", f"gzip:compression-level={level}", "-z", "-C", str(data), "."],
                                capture_output=True, text=True, timeout=20)
        end = time.time()
        size = target.stat().st_size if target.exists() else 0
        emit(log, timestamp=end, service="tar-backup", request_id=trace, level="INFO", route="/backup",
             message="backup finished" if result.returncode == 0 else (result.stderr.strip()[:200] or "backup failed"),
             duration_ms=(end - begin) * 1000, exit_code=result.returncode,
             input_bytes=sum(path.stat().st_size for path in data.iterdir()))
        regression = phase == "silent slower compression"
        emit(truth, trace=trace, started=begin, phase=phase, failed=result.returncode != 0 or regression,
             kind="regression" if regression else "failure" if result.returncode else
             "legitimate change" if phase == "dataset growth" else "normal")
        target.unlink(missing_ok=True)
        index += 1
        offset += .4


class AssetHandler(BaseHTTPRequestHandler):
    state = {"manifest": True, "store": True}
    log = None

    def do_GET(self):
        begin = time.monotonic()
        path = self.path.split("?", 1)[0]
        if path == "/favicon.ico":
            status, body = 404, b"not found"
        elif path == "/manifest.json" and not self.state["manifest"]:
            status, body = 404, b"not found"
        elif path == "/manifest.json":
            body = json.dumps({"files": list(range(20000 if "full=1" in self.path else 200))}).encode()
            status = 200
        elif path == "/asset":
            status, body = (200, b"x" * 4096) if self.state["store"] else (500, b"store unavailable")
        else:
            status, body = 404, b"not found"
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        stamp = datetime.now(timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
        print(f'127.0.0.1 - - [{stamp}] "GET {self.path} HTTP/1.1" {status} {len(body)} "-" "holdout" '
              f"{time.monotonic() - begin:.6f}", file=self.log, flush=True)

    def log_message(self, *args):
        pass


def asset_server(log, truth, work, start):
    AssetHandler.log = log
    server = ThreadingHTTPServer(("127.0.0.1", 0), AssetHandler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        index, offset = 0, 0.0
        while offset < DURATION:
            pace(start, offset)
            phase = "healthy"
            AssetHandler.state.update(manifest=not 40 <= offset < 45, store=not 70 <= offset < 75)
            if 40 <= offset < 45:
                phase = "manifest missing"
            elif 70 <= offset < 75:
                phase = "store failure"
            elif 52 <= offset < 64:
                phase = "full manifest clients"
            kind = index % 3
            trace = f"asset-{index}"
            if index % 13 == 0:
                path, expect = "/favicon.ico", 404
            elif kind == 0:
                path, expect = "/manifest.json" + ("?full=1&" if phase == "full manifest clients" else "?"), 200
            else:
                path, expect = "/asset?", 200
            path = path + ("" if path.endswith(("?", "&")) else "?") + f"request_id={trace}"
            begin = time.time()
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                client.request("GET", path)
                response = client.getresponse()
                response.read()
            finally:
                client.close()
            failed = response.status != expect
            emit(truth, trace=trace, started=begin, phase=phase, failed=failed, status=response.status,
                 kind="failure" if failed else "legitimate change" if phase == "full manifest clients" else "normal")
            index += 1
            offset += .08
    finally:
        server.shutdown()
        server.server_close()


def sqlite_backup(log, truth, work, start):
    source, copy = work / "source.db", work / "copy.db"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)")
        db.executemany("INSERT INTO items(name) VALUES(?)", [(f"item-{i}",) for i in range(30000)])
    index, offset = 0, 0.0
    locker = None
    while offset < DURATION:
        pace(start, offset)
        release = "2" if offset >= 50 else "1"
        phase = "release 2 adds index build" if release == "2" else "healthy"
        if 30 <= offset < 36:
            phase = "write lock held"
            if locker is None:
                locker = sqlite3.connect(copy, timeout=0, isolation_level=None)
                locker.execute("BEGIN EXCLUSIVE")
        elif locker is not None:
            locker.execute("ROLLBACK")
            locker.close()
            locker = None
        trace = f"sqlite-{index}"
        script = f".timeout 0\n.restore '{source}'\n"
        if release == "2":
            script += "DROP INDEX IF EXISTS items_name; CREATE INDEX items_name ON items(name);\n"
        begin = time.time()
        result = subprocess.run(["sqlite3", str(copy)], input=script, capture_output=True, text=True, timeout=20)
        end = time.time()
        text = (result.stderr or result.stdout).strip()
        emit(log, timestamp=end, service="sqlite-backup", request_id=trace, route="/restore", release=release,
             level="WARN" if result.returncode else "INFO", message=text[:200] or "restore complete",
             duration_ms=(end - begin) * 1000)
        emit(truth, trace=trace, started=begin, phase=phase, failed=result.returncode != 0,
             kind="failure" if result.returncode else "legitimate change" if release == "2" else "normal")
        index += 1
        offset += .25


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def detector_digest():
    return {name: digest(ROOT / "signaldeck" / f"{name}.py") for name in DETECTOR_FILES}


def collect(output):
    output.mkdir(parents=True, exist_ok=False)
    frozen = detector_digest()
    for tool in ("tar", "sqlite3"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"{tool} is required")
    with TemporaryDirectory(prefix="signaldeck-holdout-") as folder, ThreadPoolExecutor(3) as pool:
        start = time.monotonic() + 1
        jobs = []
        for name, operation in zip(SOURCES, (tar_backup, asset_server, sqlite_backup), strict=True):
            work = Path(folder) / name
            work.mkdir()
            log = (output / f"{name}.log").open("w", buffering=1)
            truth = (output / f"{name}-outcomes.jsonl").open("w", buffering=1)
            jobs.append((pool.submit(operation, log, truth, work, start), log, truth))
        for job, log, truth in jobs:
            try:
                job.result()
            finally:
                log.close()
                truth.close()
        (Path(folder) / "tar-backup" / "dest").chmod(stat.S_IRWXU)
    (output / "detector.json").write_text(json.dumps(frozen, indent=2) + "\n")
    manifest = {file.name: digest(file) for file in sorted(output.iterdir()) if file.is_file()}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def score(capture):
    from scripts.evaluate_adaptive_detection import ARMS, flags_by_trace, ingest
    from scripts.validate_live_detector import confusion, read_jsonl
    manifest = json.loads((capture / "manifest.json").read_text())
    for name, expected in manifest.items():
        if digest(capture / name) != expected:
            raise ValueError(f"Capture changed: {name}")
    if json.loads((capture / "detector.json").read_text()) != detector_digest():
        raise RuntimeError("The detector changed after the holdout was collected")
    result = {"scope": "Fresh holdout, collected once after the detector was frozen.", "capture_sha256": manifest, "arms": {}}
    with TemporaryDirectory(prefix="signaldeck-holdout-score-") as folder:
        for arm in ARMS:
            expected_all, flagged_all, report = [], [], {}
            for name in SOURCES:
                lines = (capture / f"{name}.log").read_text().splitlines()
                _, rows = ingest(lines, arm, Path(folder) / f"{arm}-{name}.sqlite3", name)
                flags = flags_by_trace(rows)
                outcomes = read_jsonl(capture / f"{name}-outcomes.jsonl")
                phases = defaultdict(list)
                for item in outcomes:
                    flag = bool(flags[item["trace"]]["anomaly"] or flags[item["trace"]]["incident"])
                    phases[item["phase"]].append((item, flag))
                    expected_all.append(item["failed"])
                    flagged_all.append(flag)
                report[name] = {phase: {"kind": dict(Counter(item["kind"] for item, _ in items)),
                                        "flagged": confusion([item["failed"] for item, _ in items], [flag for _, flag in items]),
                                        "incidents": len({i for item, flag in items for i in flags[item["trace"]]["incident"]})}
                                for phase, items in phases.items()}
            result["arms"][arm] = {"aggregate": confusion(expected_all, flagged_all), "workloads": report}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--score", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-fresh-holdout.json")
    args = parser.parse_args()
    if args.score:
        args.output.write_text(json.dumps(score(args.capture), indent=2) + "\n")
    else:
        collect(args.capture)
