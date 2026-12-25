"""Labelled event-time scenarios for the adaptive detector: workload changes, regressions, failures, normal traffic.

Each scenario is a list of (line, label) pairs. A label marks whether the operation failed or
regressed (ground truth), its phase and whether the phase is a legitimate change. Timelines are
synthetic so that horizons longer than a live run can be covered; they are development evidence.
"""

import json
import random
from dataclasses import dataclass
from datetime import datetime, timezone

START = 1_790_000_000.0


@dataclass(frozen=True)
class Label:
    trace: str
    ts: float
    phase: str
    failed: bool
    kind: str  # normal | legitimate change | regression | failure | unobservable


def _json(ts, trace, **fields):
    record = {"timestamp": round(ts, 3), "service": "svc", "request_id": trace, "level": "INFO", "message": "request finished"}
    record.update(fields)
    return json.dumps(record, separators=(",", ":"))


def _access(ts, trace, path, status):
    stamp = datetime.fromtimestamp(ts, timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
    return f'127.0.0.1 - - [{stamp}] "GET {path}?request_id={trace} HTTP/1.1" {status} 120'


class Builder:
    def __init__(self, name, seed, rate=4.0):
        self.name, self.random, self.rate = name, random.Random(seed), rate
        self.ts, self.index, self.rows = START, 0, []

    def phase(self, seconds, phase, kind="normal", rate=None, make=None, failed=lambda index: False):
        step = 1 / (rate or self.rate)
        end = self.ts + seconds
        while self.ts < end:
            trace = f"{self.name}-{self.index}"
            fail = failed(self.index)
            self.rows.append((make(self.ts, trace, fail, self.random), Label(trace, self.ts, phase, fail, kind)))
            self.index += 1
            self.ts += step * self.random.uniform(.8, 1.2)
        return self


def timed(route="/encode", ms=5.0, size=8_200, jitter=.15, **extra):
    def make(ts, trace, fail, rng):
        fields = {"route": route, "status": 200, "duration_ms": round(ms * rng.uniform(1 - jitter, 1 + jitter), 3), **extra}
        if size is not None:
            fields["bytes"] = int(size * rng.uniform(.98, 1.02))
        return _json(ts, trace, **fields)
    return make


def scenarios():
    s = {}
    s["size step"] = (Builder("size", 1).phase(120, "small artifacts", make=timed())
                      .phase(300, "large artifacts", "legitimate change", make=timed(ms=160, size=6_200_000))
                      .phase(60, "return to small", "legitimate change", make=timed())).rows
    s["new route"] = (Builder("route", 2).phase(120, "existing route", make=timed())
                      .phase(120, "new route", "legitimate change", make=timed(route="/preview", ms=50, size=None))).rows
    s["new operation"] = (Builder("operation", 3).phase(120, "read operation", make=timed(operation="read", size=None))
                          .phase(120, "export operation", "legitimate change", make=timed(ms=90, operation="export", size=None))).rows
    s["traffic doubling"] = (Builder("traffic", 4).phase(120, "baseline traffic", make=timed())
                             .phase(180, "doubled traffic", "legitimate change", rate=8, make=timed())).rows
    s["release with slower healthy path"] = (
        Builder("release", 5).phase(120, "release 1", make=timed(release="1", size=None))
        .phase(300, "release 2", "legitimate change", make=timed(ms=60, release="2", size=None))).rows
    s["sustained regression"] = (
        Builder("regression", 6).phase(120, "healthy", make=timed(size=None))
        .phase(1200, "slower with no change marker", "regression", make=timed(ms=60, size=None), failed=lambda i: True)).rows

    def release_errors(ts, trace, fail, rng):
        fields = {"route": "/encode", "release": "2", "duration_ms": round(60 * rng.uniform(.85, 1.15), 3)}
        if fail and rng.random() < .1:
            return _json(ts, trace, level="ERROR", status=500, message="request failed", **fields)
        return _json(ts, trace, status=200, **fields)
    s["regression after release with errors"] = (
        Builder("release-errors", 7).phase(120, "release 1", make=timed(release="1", size=None))
        .phase(300, "release 2 slower with errors", "regression", make=release_errors, failed=lambda i: True)).rows

    def server_error(ts, trace, fail, rng):
        return _json(ts, trace, route="/api", status=503 if fail else 200, duration_ms=round(rng.uniform(4, 6), 3))
    s["5xx burst"] = (Builder("http5xx", 8).phase(120, "healthy", make=server_error)
                      .phase(10, "upstream returns 503", "failure", make=server_error, failed=lambda i: True)
                      .phase(60, "recovered", make=server_error)).rows

    def access(required_missing):
        def make(ts, trace, fail, rng):
            optional = int(trace.rsplit("-", 1)[1]) % 17 == 0
            if optional:
                return _access(ts, trace, "/optional", 404)
            return _access(ts, trace, "/release", 404 if required_missing else 200)
        return make
    s["required 404 vs optional 404"] = (
        Builder("http404", 9, rate=9).phase(120, "healthy with optional 404s", make=access(False))
        .phase(5, "required artifact missing", "failure", make=access(True), failed=lambda i: i % 17 != 0)
        .phase(60, "restored", make=access(False))).rows

    def gzip_line(message, level):
        def make(ts, trace, fail, rng):
            text = message if fail else "Archive verified"
            return _json(ts, trace, route="/verify", level=level if fail else "INFO", message=text,
                         duration_ms=round(rng.uniform(2, 4), 3))
        return make
    s["CRC error burst"] = (Builder("crc", 10, rate=6).phase(60, "healthy", make=gzip_line("", "INFO"))
                            .phase(6, "CRC failures", "failure", make=gzip_line("gzip: bad.gz: invalid compressed data--crc error", "ERROR"),
                                   failed=lambda i: True)
                            .phase(30, "recovered", make=gzip_line("", "INFO"))).rows
    s["truncated WARN burst"] = (Builder("truncated", 11, rate=6).phase(60, "healthy", make=gzip_line("", "INFO"))
                                 .phase(6, "truncated streams", "failure",
                                        make=gzip_line("gzip: part.gz: unexpected end of file", "WARN"), failed=lambda i: True)
                                 .phase(30, "recovered", make=gzip_line("", "INFO"))).rows

    def job(ts, trace, fail, rng):
        return _json(ts, trace, route="/job", message="job finished", exit_code=1 if fail else 0,
                     duration_ms=round(rng.uniform(40, 60), 3))
    s["nonzero exit codes"] = (Builder("exit", 12, rate=1).phase(120, "healthy jobs", make=job)
                               .phase(10, "failing jobs", "failure", make=job, failed=lambda i: True)
                               .phase(60, "recovered jobs", make=job)).rows

    def isolated(ts, trace, fail, rng):
        if fail:
            return _json(ts, trace, level="ERROR", route="/verify", message="gzip: absent.gz: No such file or directory",
                         duration_ms=1.0)
        return _json(ts, trace, route="/verify", message="Archive verified", duration_ms=round(rng.uniform(2, 4), 3))
    s["isolated failure"] = (Builder("isolated", 13).phase(120, "healthy", make=isolated)
                             .phase(.2, "single failure", "failure", make=isolated, failed=lambda i: True)
                             .phase(60, "healthy after", make=isolated)).rows

    def noisy(ts, trace, fail, rng):
        roll = rng.random()
        if roll < .03:
            return _json(ts, trace, level="WARN", route="/sync", message="upstream busy, retrying in 2 s",
                         duration_ms=round(rng.uniform(4, 8), 3), status=200)
        if roll < .08:
            return _json(ts, trace, route="/missing-optional", status=404, duration_ms=round(rng.uniform(1, 2), 3))
        return _json(ts, trace, route="/sync", status=200, duration_ms=round(rng.lognormvariate(1.6, .25), 3))
    s["prolonged normal traffic"] = Builder("normal", 14).phase(1800, "normal", make=noisy).rows

    def versioned(with_version):
        def make(ts, trace, fail, rng):
            fields = {"route": "/release", "status": 200, "duration_ms": round(rng.uniform(2, 3), 3)}
            if with_version:
                fields.update(version="7" if fail else "8", expected_version="8")
            return _json(ts, trace, **fields)
        return make
    s["stale content with version telemetry"] = (
        Builder("stale-versioned", 15).phase(120, "healthy", make=versioned(True))
        .phase(5, "stale artifact served", "failure", make=versioned(True), failed=lambda i: True)
        .phase(60, "fixed", make=versioned(True))).rows
    s["stale content without telemetry"] = (
        Builder("stale-plain", 16).phase(120, "healthy", make=versioned(False))
        .phase(5, "stale artifact served", "unobservable", make=versioned(False), failed=lambda i: True)
        .phase(60, "fixed", make=versioned(False))).rows
    return s
