import json
import os
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from pathlib import Path

from .detection import detect
from .parsing import ERRORS, Event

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
CREATE INDEX IF NOT EXISTS events_scope ON events(mode,session,service,ts DESC);
CREATE INDEX IF NOT EXISTS events_trace ON events(mode,session,trace,ts);
CREATE INDEX IF NOT EXISTS events_observed ON events(mode,observed DESC);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY, mode TEXT NOT NULL, session TEXT NOT NULL, service TEXT NOT NULL,
    family TEXT NOT NULL, template TEXT NOT NULL, trace TEXT NOT NULL,
    title TEXT NOT NULL, severity TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    started REAL NOT NULL, updated REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1,
    analysis TEXT
);
CREATE INDEX IF NOT EXISTS incidents_scope ON incidents(mode,session,service,updated DESC);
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
"""
LABELS = {
    "database": "Database errors", "authentication": "Authentication failures",
    "dependency": "Dependency interruption", "latency": "Elevated service latency",
    "exception": "Application exception",
}
MAX_QUERY_ROWS = 200


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect(write=True) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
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
        if not records and checkpoint is None:
            return 0
        observed = time.time()
        inserted = 0
        scope = source["mode"], source["session"]
        history = {}
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            for key, event in records:
                cached = history.get(event.service)
                if cached is None or (cached and cached[-1]["ts"] > event.ts):
                    recent = db.execute(
                        "SELECT ts,severity,duration,template FROM events "
                        "WHERE mode=? AND session=? AND service=? AND ts<=? ORDER BY ts DESC LIMIT 96",
                        (*scope, event.service, event.ts),
                    ).fetchall()
                    history[event.service] = deque(map(dict, reversed(recent)), maxlen=96)
                samples = history[event.service]
                verdict, score, reason = detect(event, [row for row in samples if row["ts"] <= event.ts])
                family = event.family or ("latency" if verdict == "anomaly" and "Latency" in reason else "")
                cursor = db.execute(
                    "INSERT OR IGNORE INTO events(source,event_key,ts,observed,mode,session,severity,service,"
                    "message,raw,template,parameters,trace,duration,family,format,verdict,score,reason) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (source["id"], key, event.ts, observed, *scope, event.severity, event.service,
                     event.message, event.raw, event.template, json.dumps(event.parameters), event.trace,
                     event.duration, family, event.format, verdict, score, reason),
                )
                if not cursor.rowcount:
                    continue
                inserted += 1
                samples.append({"ts": event.ts, "severity": event.severity,
                                "template": event.template, "duration": event.duration})
                if event.severity in ERRORS or verdict == "anomaly":
                    correlate(db, scope, cursor.lastrowid, event, family)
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
        context = self.rows(
            "SELECT id,ts,service,severity,message,raw,trace FROM events WHERE mode=? AND session=? "
            "AND ts>=? AND ts<=? AND (service=? OR trace IN (SELECT trace FROM incident_traces WHERE incident=?)) "
            "AND id NOT IN (SELECT event FROM incident_events WHERE incident=?) ORDER BY ts DESC LIMIT 30",
            (incident["mode"], incident["session"], incident["started"] - 60,
             incident["updated"] + 30, incident["service"], incident_id, incident_id),
        )
        incident["events"] = events
        incident["context"] = list(reversed(context))
        incident["analysis"] = json.loads(incident["analysis"]) if incident["analysis"] else None
        return incident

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
        counts = defaultdict(lambda: {"logs": 0, "errors": 0, "anomalies": 0})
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


def correlate(db, scope, event_id, event, family):
    related = None
    if event.trace:
        related = db.execute(
            "SELECT i.id,i.severity,i.count FROM incident_traces t JOIN incidents i ON i.id=t.incident "
            "WHERE t.mode=? AND t.session=? AND t.trace=? AND i.status<>'resolved' "
            "AND i.updated>=? AND i.started<=? ORDER BY i.updated DESC LIMIT 1",
            (*scope, event.trace, event.ts - 90, event.ts + 90),
        ).fetchone()
    if related is None:
        related = db.execute(
            "SELECT id,severity,count FROM incidents WHERE mode=? AND session=? AND service=? "
            "AND status<>'resolved' AND updated>=? AND started<=? AND ((?<>'' AND family=?) OR template=?) "
            "ORDER BY updated DESC LIMIT 1",
            (*scope, event.service, event.ts - 90, event.ts + 90, family, family, event.template),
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
            "INSERT INTO incidents(mode,session,service,family,template,trace,title,severity,started,updated) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (*scope, event.service, family, event.template, event.trace, title, severity, event.ts, event.ts),
        ).lastrowid
    db.execute("INSERT INTO incident_events VALUES(?,?)", (incident_id, event_id))
    if event.trace:
        db.execute("INSERT OR IGNORE INTO incident_traces VALUES(?,?,?,?)", (*scope, event.trace, incident_id))
