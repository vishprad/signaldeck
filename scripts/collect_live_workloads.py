"""Capture fresh, local application logs and independent client outcomes."""
import argparse
import concurrent.futures
import hashlib
import json
import socket
import sqlite3
import subprocess
import time
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

REQUESTS = 245
INTERVAL = .2
HTTP_FAULTS = range(178, 196)
SQL_LOCK = range(178, 193)
SQL_UNAVAILABLE = range(212, 222)
HTTP_LATENCY_SLO = .075

NODE = """
const http = require('node:http');
const port = Number(process.argv[1]);
let upstream = http.createServer((req, res) => {
  const route = req.url.split('/')[1];
  const wait = route === 'reports' ? 35 : 5;
  setTimeout(() => res.writeHead(route === 'missing' ? 404 : 200).end('ok'), wait);
});
upstream.listen(port + 1, '127.0.0.1');
const proxy = http.createServer((req, res) => {
  const started = performance.now();
  const log = (level, message, extra = {}) => console.log(JSON.stringify({
    timestamp: Date.now(), service: 'http-edge', level, route: req.url,
    request_id: req.headers['x-request-id'], message, ...extra
  }));
  log('INFO', 'Incoming request');
  const forward = http.get({ host: '127.0.0.1', port: port + 1, path: req.url }, upstreamResponse => {
    upstreamResponse.resume();
    upstreamResponse.on('end', () => {
      res.writeHead(upstreamResponse.statusCode).end('ok');
      log('INFO', 'Response complete', {status: upstreamResponse.statusCode, duration_ms: performance.now() - started});
    });
  });
  forward.on('error', error => {
    res.writeHead(502).end('upstream unavailable');
    log('WARN', error.message, {status: 502, duration_ms: performance.now() - started});
  });
});
process.on('SIGUSR2', () => upstream.close());
process.on('SIGUSR1', () => upstream.listen(port + 1, '127.0.0.1'));
proxy.listen(port, '127.0.0.1', () => console.error('ready'));
"""


def sleep_until(start, index, interval):
    time.sleep(max(0.0, start + index * interval - time.monotonic()))


def scaled(window, interval):
    return range(round(window.start * INTERVAL / interval), round(window.stop * INTERVAL / interval))


def emit(stream, **row):
    stream.write(json.dumps(row, separators=(",", ":")) + "\n")


def outcome(stream, identifier, started, result, **extra):
    emit(stream, id=identifier, started=started, ended=time.time(), result=result, **extra)


def free_adjacent_ports():
    for _ in range(40):
        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            port = first.getsockname()[1]
            try:
                second.bind(("127.0.0.1", port + 1))
            except OSError:
                continue
            return port
    raise OSError("Could not reserve a pair of local ports")


def http_workload(output, interval):
    faults = scaled(HTTP_FAULTS, interval)
    from signal import SIGUSR1, SIGUSR2
    port = free_adjacent_ports()
    with (output / "node.jsonl").open("w") as app, (output / "node-labels.jsonl").open("w") as labels:
        with subprocess.Popen(["node", "-e", NODE, str(port)], stdout=app, stderr=subprocess.PIPE, text=True) as node:
            try:
                if node.stderr.readline().strip() != "ready":
                    raise RuntimeError("Node test service did not start")
                start = time.monotonic()
                for index in range(round(REQUESTS * INTERVAL / interval)):
                    sleep_until(start, index, interval)
                    if index == faults.start:
                        node.send_signal(SIGUSR2)
                        time.sleep(.03)
                    if index == faults.stop:
                        node.send_signal(SIGUSR1)
                        time.sleep(.03)
                    identifier = f"edge-{index}"
                    route = f"/{'missing' if index % 23 == 0 else 'reports' if index % 5 == 0 else 'items'}/{index % 13}"
                    request_start = time.time()
                    client = HTTPConnection("127.0.0.1", port, timeout=2)
                    try:
                        client.request("GET", route, headers={"x-request-id": identifier})
                        response = client.getresponse()
                        response.read()
                    finally:
                        client.close()
                    outcome(labels, identifier, request_start, response.status, injected=index in faults,
                            failure=response.status >= 500, slow=time.time() - request_start > HTTP_LATENCY_SLO)
            finally:
                node.terminate()


def sqlite_workload(output, temporary, interval):
    lock, unavailable_window = scaled(SQL_LOCK, interval), scaled(SQL_UNAVAILABLE, interval)
    db_path = temporary / "source.sqlite3"
    writer = sqlite3.connect(db_path, isolation_level=None)
    writer.execute("CREATE TABLE inventory (item INTEGER PRIMARY KEY, quantity INTEGER)")
    writer.execute("INSERT INTO inventory VALUES(1, 0)")
    unavailable = temporary / "absent" / "source.sqlite3"
    with writer, (output / "sqlite.jsonl").open("w") as app, (output / "sqlite-labels.jsonl").open("w") as labels:
        start = time.monotonic()
        for index in range(round(REQUESTS * INTERVAL / interval)):
            sleep_until(start, index, interval)
            if index == lock.start:
                writer.execute("BEGIN IMMEDIATE")
            elif index == lock.stop:
                writer.execute("ROLLBACK")
            identifier = f"stock-{index}"
            began = time.time()
            base = {"service": "inventory-queue", "request_id": identifier, "route": "/stock/write"}
            emit(app, timestamp=began, level="INFO", message="Inventory task dequeued", **base)
            target = unavailable if index in unavailable_window else db_path
            result = subprocess.run(["sqlite3", "-batch", "-cmd", ".timeout 35", str(target),
                                     "UPDATE inventory SET quantity=quantity+1 WHERE item=1;"],
                                    capture_output=True, text=True, check=False, timeout=2)
            finished = time.time()
            emit(app, timestamp=finished, level="NOTICE" if not result.returncode else "WARN",
                 message=result.stderr.strip() if result.returncode else "Inventory write committed",
                 duration_ms=(finished - began) * 1000, **base)
            outcome(labels, identifier, began, result.returncode, injected=index in lock or index in unavailable_window,
                    failure=result.returncode != 0, slow=False)
    writer.close()


def collect(output, interval):
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="signaldeck-workload-") as folder, concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs = (pool.submit(http_workload, output, interval), pool.submit(sqlite_workload, output, Path(folder), interval))
        for job in jobs:
            job.result()
    manifest = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(output.glob("*.jsonl"))}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--interval", type=float, default=INTERVAL)
    args = parser.parse_args()
    if not .08 <= args.interval <= .5:
        parser.error("interval must be between 0.08 and 0.5 seconds")
    collect(args.output, args.interval)
