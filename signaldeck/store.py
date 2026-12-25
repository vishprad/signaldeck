import json
import os
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Any

from .adaptive import AdaptiveContexts
from .detection import detect, diagnostic_signal
from .live_features import RollingContexts, contextual_rule
from .parsing import ERRORS, Event
from .workload import integrity_signal

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, mode TEXT NOT NULL,
    label TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'waiting',
    session TEXT NOT NULL DEFAULT '', created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoints (
    source INTEGER REFERENCES sources(id), path TEXT, device INTEGER, inode INTEGER,
    generation INTEGER, offset INTEGER, anchor BLOB, skipping INTEGER DEFAULT 0,
    PRIMARY KEY(source,path)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, source INTEGER NOT NULL REFERENCES sources(id), event_key TEXT NOT NULL UNIQUE,
    ts REAL NOT NULL, observed REAL NOT NULL, mode TEXT NOT NULL, session TEXT NOT NULL,
    severity TEXT NOT NULL, service TEXT NOT NULL, message TEXT NOT NULL, raw TEXT NOT NULL,
    template TEXT NOT NULL, parameters TEXT NOT NULL, trace TEXT NOT NULL, duration REAL,
    family TEXT NOT NULL, format TEXT NOT NULL, verdict TEXT NOT NULL, score REAL NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_mode_time ON events(mode,ts DESC,id DESC);
CREATE INDEX IF NOT EXISTS events_time ON events(ts DESC);
CREATE INDEX IF NOT EXISTS events_trace ON events(mode,session,trace,ts);
CREATE INDEX IF NOT EXISTS events_observed ON events(mode,observed DESC);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY, mode TEXT NOT NULL, session TEXT NOT NULL, service TEXT NOT NULL,
    source INTEGER REFERENCES sources(id),
    family TEXT NOT NULL, template TEXT NOT NULL, trace TEXT NOT NULL,
    title TEXT NOT NULL, severity TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    started REAL NOT NULL, updated REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1,
    analysis TEXT
);
CREATE INDEX IF NOT EXISTS incidents_activity ON incidents(mode,updated DESC);
CREATE TABLE IF NOT EXISTS incident_events (
    incident INTEGER REFERENCES incidents(id), event INTEGER REFERENCES events(id),
    PRIMARY KEY(incident,event)
);
CREATE TABLE IF NOT EXISTS incident_traces (
    mode TEXT NOT NULL, session TEXT NOT NULL, trace TEXT NOT NULL, incident INTEGER NOT NULL REFERENCES incidents(id),
    PRIMARY KEY(mode,session,trace,incident)
);
CREATE TABLE IF NOT EXISTS vectors (
    key TEXT PRIMARY KEY, vector TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS changes (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL
);
INSERT OR IGNORE INTO changes VALUES(1,0);
CREATE TABLE IF NOT EXISTS baseline_events (
    id INTEGER PRIMARY KEY, source INTEGER NOT NULL REFERENCES sources(id), service TEXT NOT NULL,
    action TEXT NOT NULL, keys INTEGER NOT NULL, detector TEXT NOT NULL, created REAL NOT NULL
);
"""
LABELS = {
    "database": "Database errors", "authentication": "Authentication failures",
    "dependency": "Dependency interruption", "latency": "Elevated service latency",
    "exception": "Application exception",
}
MAX_QUERY_ROWS = 200
LIVE_DETECTORS = ("adaptive", "rolling", "baseline")


class Store:
    def __init__(self, path: Path, *, observe_batch=None, rolling_live=False, live_detector=None):
        self.path = path
        self.observe_batch = observe_batch
        self.detector = live_detector or ("rolling" if rolling_live else "baseline")
        if self.detector not in LIVE_DETECTORS:
            raise ValueError(f"Unknown live detector {self.detector!r}; use one of {', '.join(LIVE_DETECTORS)}")
        # The rolling and baseline detectors stay unchanged as rollback options.
        self.live_contexts = RollingContexts() if self.detector == "rolling" else None
        self.adaptive = AdaptiveContexts() if self.detector == "adaptive" else None
        self.live_lock = Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect(write=True) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if "source" not in {row["name"] for row in db.execute("PRAGMA table_info(incidents)")}:
                db.execute("ALTER TABLE incidents ADD COLUMN source INTEGER REFERENCES sources(id)")
                db.execute(
                    "UPDATE incidents SET source=(SELECT min(e.source) FROM incident_events x "
                    "JOIN events e ON e.id=x.event WHERE x.incident=incidents.id "
                    "HAVING count(DISTINCT e.source)=1)"
                )
            db.execute("CREATE INDEX IF NOT EXISTS incidents_source_service ON incidents(source,service,updated DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS events_source_service ON events(source,service,ts DESC,id DESC)")
            db.execute("DROP INDEX IF EXISTS incidents_scope")
            db.execute("DROP INDEX IF EXISTS events_scope")
        os.chmod(path, 0o600)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if not write:
            db.execute("PRAGMA query_only=ON")
            deadline = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 20_000)
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, values=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, values)]

    def source(self, path, mode, label, session=""):
        with self.connect(write=True) as db:
            db.execute(
                "INSERT INTO sources(path,mode,label,session,created) VALUES(?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET active=1",
                (str(path), mode, label, session, time.time()),
            )
            touch(db)
            return dict(db.execute("SELECT * FROM sources WHERE path=?", (str(path),)).fetchone())

    def update_source(self, source_id, **changes):
        allowed = {"active", "state"}
        if not changes.keys() <= allowed or not changes:
            raise ValueError("Invalid source update")
        with self.connect(write=True) as db:
            assignments = ", ".join(f"{key}=?" for key in changes)
            result = db.execute(f"UPDATE sources SET {assignments} WHERE id=?", (*changes.values(), source_id))
            if result.rowcount:
                touch(db)
            return bool(result.rowcount)

    def ingest(self, source, records: list[tuple[str, Event]], checkpoint=None) -> int:
        contexts = self.live_contexts or self.adaptive
        if contexts is None or source["mode"] != "live":
            return self._ingest(source, records, checkpoint, None)
        with self.live_lock:
            try:
                if self.adaptive is not None:
                    return self._ingest(source, records, checkpoint, None, self.adaptive)
                return self._ingest(source, records, checkpoint, self.live_contexts)
            except BaseException:
                # Uncommitted observations must not enter future references.
                contexts.discard_source(source["id"])
                raise

    def signal_coverage(self, source_id, sample=500) -> dict:
        """Which detection inputs recent records of a source carry, so blind spots are visible."""
        rows = self.rows(
            "SELECT count(*) AS records,"
            "sum(json_extract(parameters,'$.status') IS NOT NULL OR json_extract(parameters,'$.status_code') IS NOT NULL) AS status,"
            "sum(duration IS NOT NULL) AS durations,"
            "sum(coalesce(json_extract(parameters,'$.bytes'),json_extract(parameters,'$.size_bytes'),"
            "json_extract(parameters,'$.input_bytes'),json_extract(parameters,'$.output_bytes')) IS NOT NULL) AS sizes,"
            "sum(coalesce(json_extract(parameters,'$.outcome'),json_extract(parameters,'$.success'),"
            "json_extract(parameters,'$.exit_code'),json_extract(parameters,'$.returncode')) IS NOT NULL) AS outcomes,"
            "sum(coalesce(json_extract(parameters,'$.verified'),json_extract(parameters,'$.checksum_ok'),"
            "json_extract(parameters,'$.integrity'),json_extract(parameters,'$.expected_version')) IS NOT NULL) AS integrity,"
            "sum(coalesce(json_extract(parameters,'$.deployment'),json_extract(parameters,'$.release'),"
            "json_extract(parameters,'$.config_version')) IS NOT NULL) AS markers,"
            "sum(severity<>'UNKNOWN') AS levels "
            "FROM (SELECT * FROM events WHERE source=? ORDER BY id DESC LIMIT ?)", (source_id, sample),
        )[0]
        return {key: (value or 0) for key, value in rows.items()}

    def accept_baseline(self, source_id, service) -> int:
        """Let degraded workloads of one service adopt their current regime, and record who changed it."""
        if self.adaptive is None:
            raise ValueError("Baseline acceptance requires the adaptive live detector.")
        with self.live_lock:
            keys = self.adaptive.accept(source_id, service)
        with self.connect(write=True) as db:
            db.execute("INSERT INTO baseline_events(source,service,action,keys,detector,created) VALUES(?,?,?,?,?,?)",
                       (source_id, service, "accept", keys, self.adaptive.name, time.time()))
            touch(db)
        return keys

    def _ingest(self, source, records, checkpoint, rolling, adaptive=None):
        if not records and checkpoint is None:
            return 0
        observed = time.time()
        inserted = 0
        source_id = source["id"]
        scope = source["mode"], source["session"]
        history: dict[str, deque[dict[str, Any]]] = {}
        observations: list[Any] | None = [] if self.observe_batch is not None else None
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            for key, event in records:
                cached = history.get(event.service)
                if cached is None or (cached and cached[-1]["ts"] > event.ts):
                    recent = db.execute(
                        "SELECT ts,severity,duration,template,coalesce(json_extract(parameters,'$.legacy_verdict'),verdict) AS verdict, "
                        "json_extract(parameters,'$.diagnostic') AS diagnostic "
                        "FROM events "
                        "WHERE source=? AND service=? AND ts<=? ORDER BY ts DESC,id DESC LIMIT 96",
                        (source_id, event.service, event.ts),
                    ).fetchall()
                    history[event.service] = deque(map(dict, reversed(recent)), maxlen=96)
                samples = history[event.service]
                diagnostic = diagnostic_signal(event.message)
                if adaptive is not None:
                    diagnostic = diagnostic or integrity_signal(event.message)
                verdict, score, reason = detect(event, samples, diagnostic)  # type: ignore[arg-type]  # any sequence works
                parameters = {**event.parameters, "diagnostic": diagnostic} if diagnostic else event.parameters
                if adaptive is not None:
                    parameters = {**parameters, "detector": adaptive.name}
                family = event.family or ("latency" if verdict == "anomaly" and "Latency" in reason else "")
                cursor = db.execute(
                    "INSERT OR IGNORE INTO events(source,event_key,ts,observed,mode,session,severity,service,"
                    "message,raw,template,parameters,trace,duration,family,format,verdict,score,reason) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (source_id, key, event.ts, observed, *scope, event.severity, event.service,
                     event.message, event.raw, event.template, json.dumps(parameters), event.trace,
                     event.duration, family, event.format, verdict, score, reason),
                )
                if not cursor.rowcount:
                    continue
                inserted += 1
                if observations is not None:
                    observations.append((event, diagnostic, verdict))
                samples.append({"ts": event.ts, "severity": event.severity,
                                "template": event.template, "duration": event.duration, "verdict": verdict, "diagnostic": diagnostic})
                if rolling is not None:
                    values = rolling.observe(source_id, event, diagnostic)
                    if verdict != "anomaly" and contextual_rule(values):
                        latency, rate, fast = values[6:9]
                        if latency >= 6:
                            rolling_score = latency
                            rolling_reason = "Latency exceeded the rolling service or route reference."
                            family = event.family or "latency"
                        elif max(rate, fast) >= 3:
                            rolling_score = max(rate, fast)
                            rolling_reason = "Operational error signals exceeded the older rolling service reference."
                        else:
                            rolling_score = values[12]
                            rolling_reason = "An unusual event transition followed a related trace signal."
                        db.execute(
                            "UPDATE events SET verdict='anomaly',score=?,reason=?,family=?,"
                            "parameters=json_set(parameters,'$.legacy_verdict',?) WHERE id=?",
                            (round(rolling_score, 2), rolling_reason, family, verdict, cursor.lastrowid),
                        )
                        verdict = "anomaly"
                failure, repeat_gap = False, None
                if adaptive is not None and (decision := adaptive.observe(source_id, event, diagnostic, (verdict, score, reason))):
                    if (decision.verdict, decision.score, decision.reason, decision.family) != (verdict, score, reason, family):
                        db.execute(
                            "UPDATE events SET verdict=?,score=?,reason=?,family=?,parameters=json_set(parameters,"
                            "'$.legacy_verdict',?,'$.interpreted_outcome',?,'$.workload_key',?) WHERE id=?",
                            (decision.verdict, decision.score, decision.reason, decision.family, verdict,
                             decision.outcome, decision.workload, cursor.lastrowid),
                        )
                    verdict, family = decision.verdict, decision.family
                    failure, repeat_gap = decision.failure, decision.repeat_gap
                if event.severity in ERRORS or verdict == "anomaly" or failure:
                    correlate(db, scope, source_id, cursor.lastrowid, event, family, repeat_gap)
            if checkpoint is not None:
                db.execute(
                    "INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source,path) DO UPDATE SET "
                    "device=excluded.device,inode=excluded.inode,generation=excluded.generation,"
                    "offset=excluded.offset,anchor=excluded.anchor,skipping=excluded.skipping",
                    checkpoint,
                )
                db.execute("UPDATE sources SET state='monitoring' WHERE id=?", (source["id"],))
            if inserted:
                touch(db)
        if observations:
            self.observe_batch(source_id, observations)
        return inserted

    def events(self, mode="all", start=0, end=None, severity="", service="", q="", verdict="", limit=100, before=None):
        clauses = ["ts>=?"]
        params = [start]
        for field, value in (("mode", mode if mode != "all" else ""), ("severity", severity),
                             ("service", service), ("verdict", verdict)):
            if value:
                clauses.append(f"{field}=?")
                params.append(value)
        if end is not None:
            clauses.append("ts<?")
            params.append(end)
        if before is not None:
            clauses.append("(ts,id)<(?,?)")
            params.extend(before)
        if q:
            clauses.append("(instr(lower(message),lower(?))>0 OR instr(lower(template),lower(?))>0)")
            params.extend((q, q))
        return self.rows(
            f"SELECT * FROM events WHERE {' AND '.join(clauses)} "
            "ORDER BY ts DESC,id DESC LIMIT ?", (*params, min(limit, MAX_QUERY_ROWS)),
        )

    def incident(self, incident_id):
        rows = self.rows("SELECT * FROM incidents WHERE id=?", (incident_id,))
        if not rows:
            return None
        incident = rows[0]
        events = self.rows(
            "SELECT e.* FROM incident_events x JOIN events e ON x.event=e.id WHERE x.incident=? "
            "ORDER BY e.ts,e.id LIMIT 200", (incident_id,),
        )
        incident["events"] = events
        incident["context"] = self.incident_context(incident)
        incident["analysis"] = json.loads(incident["analysis"]) if incident["analysis"] else None
        return incident

    def incident_context(self, incident, *, preceding=False, seconds=60):
        end = incident["started"] if preceding else incident["updated"] + 30
        comparison = "<" if preceding else "<="
        if incident["source"] is None:
            # Keep legacy mixed-source incidents readable while excluding them from future correlation.
            sources = "source IN (SELECT e.source FROM incident_events x JOIN events e ON e.id=x.event WHERE x.incident=?)"
            source = incident["id"]
        else:
            sources = "source=?"
            source = incident["source"]
        return list(reversed(self.rows(
            "SELECT id,source,ts,service,severity,message,raw,trace FROM events "
            f"WHERE {sources} AND ts>=? AND ts{comparison}? "
            "AND (service=? OR trace IN (SELECT trace FROM incident_traces WHERE incident=?)) "
            "AND id NOT IN (SELECT event FROM incident_events WHERE incident=?) ORDER BY ts DESC,id DESC LIMIT 30",
            (source, incident["started"] - seconds, end, incident["service"], incident["id"], incident["id"]),
        )))

    def overview(self, mode, minutes):
        now = time.time()
        filters = " WHERE mode=?" if mode != "all" else ""
        values = (mode,) if filters else ()
        recent = " AND " if filters else " WHERE "
        latest = self.rows("SELECT max(ts) AS ts FROM events" + filters, values)[0]["ts"]
        end = now if mode not in {"historical", "replay"} or latest is None else latest
        width = minutes * 60 // 30
        last_bucket = int(end) // width
        start = (last_bucket - 29) * width
        buckets = self.rows(
            "SELECT CAST(ts/? AS INTEGER) AS bucket,count(*) AS logs,"
            "sum(severity IN ('ERROR','CRITICAL')) AS errors,sum(verdict='anomaly') AS anomalies "
            "FROM events" + filters + recent + "ts>=? AND ts<? GROUP BY bucket",
            (width, *values, start, (last_bucket + 1) * width),
        )
        counts: defaultdict[int, dict[str, Any]] = defaultdict(lambda: {"logs": 0, "errors": 0, "anomalies": 0})
        for row in buckets:
            counts[row.pop("bucket")] = row
        chart = [{"ts": i * width, **counts[i]} for i in range(last_bucket - 29, last_bucket + 1)]
        services = self.rows(
            "SELECT service,count(*) AS logs,sum(severity IN ('ERROR','CRITICAL')) AS errors,"
            "sum(verdict='anomaly') AS anomalies FROM events" + filters + recent +
            "ts>=? AND ts<? GROUP BY service ORDER BY errors DESC,logs DESC LIMIT 12",
            (*values, start, (last_bucket + 1) * width),
        )
        incidents = self.rows(
            "SELECT id,title,service,severity,status,started,updated,count,mode FROM incidents"
            + filters + " ORDER BY updated DESC,id DESC LIMIT 8", values,
        )
        rate = self.rows("SELECT count(*) AS n FROM events" + filters + recent + "observed>=?", (*values, now - 60))[0]["n"]
        opened = self.rows("SELECT count(*) AS n FROM incidents" + filters + recent + "status<>'resolved'", values)[0]["n"]
        return {
            "start": start, "end": end, "bucket_width": width, "chart": chart, "services": services,
            "events": sum(r["logs"] for r in chart), "errors": sum(r["errors"] for r in chart),
            "anomalies": sum(r["anomalies"] for r in chart), "incidents": incidents,
            "ingested_per_minute": rate, "open_incidents": opened,
        }


def touch(db):
    db.execute("UPDATE changes SET version=version+1 WHERE singleton=1")


TRACE_IDLE_SECONDS = 90
REPEAT_GAP_SECONDS = 5


def correlate(db, scope, source_id, event_id, event, family, repeat_gap=None):
    gap = repeat_gap or REPEAT_GAP_SECONDS
    related = None
    if event.trace:
        related = db.execute(
            "SELECT i.id,i.severity,i.count FROM incident_traces t JOIN incidents i ON i.id=t.incident "
            "WHERE t.mode=? AND t.session=? AND t.trace=? AND i.source=? AND i.status<>'resolved' "
            "AND EXISTS (SELECT 1 FROM incident_events x JOIN events e ON e.id=x.event "
            "WHERE x.incident=i.id AND e.trace=t.trace AND e.ts BETWEEN ? AND ?) "
            "ORDER BY i.updated DESC LIMIT 1",
            (*scope, event.trace, source_id, event.ts - TRACE_IDLE_SECONDS, event.ts + TRACE_IDLE_SECONDS),
        ).fetchone()
    if related is None:
        related = db.execute(
            "SELECT i.id,i.severity,i.count FROM incidents i WHERE i.source=? AND i.service=? "
            "AND i.status<>'resolved' AND i.updated>=? AND i.started<=? AND i.template=? "
            "AND EXISTS (SELECT 1 FROM incident_events x JOIN events e ON e.id=x.event "
            "WHERE x.incident=i.id AND e.service=i.service AND e.template=i.template AND e.ts BETWEEN ? AND ? "
            "AND (json_extract(e.parameters,'$.host') IS NULL OR ? IS NULL OR json_extract(e.parameters,'$.host')=?) "
            "AND (json_extract(e.parameters,'$.route') IS NULL OR ? IS NULL OR json_extract(e.parameters,'$.route')=?)) "
            "ORDER BY i.updated DESC LIMIT 1",
            (source_id, event.service, event.ts - gap, event.ts + gap, event.template,
             event.ts - gap, event.ts + gap,
             event.parameters.get("host"), event.parameters.get("host"),
             event.parameters.get("route"), event.parameters.get("route")),
        ).fetchone()
    weight = {"low": 0, "medium": 1, "high": 2, "critical": 3}
    severity = (
        "critical" if event.severity == "CRITICAL" else
        "high" if event.severity == "ERROR" and related and related["count"] >= 2 else
        "medium" if event.severity == "ERROR" else "low"
    )
    if related:
        incident_id = related["id"]
        if weight[related["severity"]] > weight[severity]:
            severity = related["severity"]
        db.execute(
            "UPDATE incidents SET started=min(started,?),updated=max(updated,?),count=count+1,"
            "severity=?,analysis=NULL WHERE id=?", (event.ts, event.ts, severity, incident_id),
        )
    else:
        title = LABELS.get(family, f"{event.service} reported an error")
        incident_id = db.execute(
            "INSERT INTO incidents(mode,session,source,service,family,template,trace,title,severity,started,updated) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (*scope, source_id, event.service, family, event.template, event.trace, title, severity, event.ts, event.ts),
        ).lastrowid
    db.execute("INSERT INTO incident_events VALUES(?,?)", (incident_id, event_id))
    if event.trace:
        db.execute("INSERT OR IGNORE INTO incident_traces VALUES(?,?,?,?)", (*scope, event.trace, incident_id))
