"""SQLite storage: schema, ingestion with detection, and the read queries behind the API."""
import json
import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Any, cast

from .adaptive import AdaptiveContexts
from .correlation import LABELS, REPEAT_GAP_SECONDS, TRACE_IDLE_SECONDS, correlate  # noqa: F401 - re-exported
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
MAX_QUERY_ROWS = 200
Row = dict[str, Any]  # One database row as returned to the API.
LIVE_DETECTORS = ("adaptive", "rolling", "baseline")


class Store:
    """SQLite-backed event and incident store; one instance per data folder, safe to share across threads."""
    def __init__(self, path: Path, *, observe_batch=None, rolling_live: bool = False, live_detector: str | None = None):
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
            self._migrate(db)
        os.chmod(path, 0o600)

    @staticmethod
    def _migrate(db):
        """Bring databases created by earlier versions up to the current schema."""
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

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """Open a connection; read-only connections are time-limited so a slow query cannot block the app."""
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

    def rows(self, sql: str, values: tuple | list = ()) -> list[Row]:
        """Run a read-only query and return plain dictionaries."""
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, values)]

    def source(self, path: Path | str, mode: str, label: str, session: str = "") -> Row:
        """Register a source (or reactivate an existing one with the same path) and return its row."""
        with self.connect(write=True) as db:
            db.execute(
                "INSERT INTO sources(path,mode,label,session,created) VALUES(?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET active=1",
                (str(path), mode, label, session, time.time()),
            )
            touch(db)
            return dict(db.execute("SELECT * FROM sources WHERE path=?", (str(path),)).fetchone())

    def update_source(self, source_id: int, **changes: int | str) -> bool:
        """Change a source's `active` flag or `state`; returns False when the source does not exist."""
        allowed = {"active", "state"}
        if not changes.keys() <= allowed or not changes:
            raise ValueError("Invalid source update")
        with self.connect(write=True) as db:
            assignments = ", ".join(f"{key}=?" for key in changes)
            result = db.execute(f"UPDATE sources SET {assignments} WHERE id=?", (*changes.values(), source_id))
            if result.rowcount:
                touch(db)
            return bool(result.rowcount)

    def ingest(self, source: Row, records: list[tuple[str, Event]], checkpoint: tuple | None = None) -> int:
        """Store and score a batch of parsed records; live sources go through the configured live detector."""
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

    def signal_coverage(self, source_id: int, sample: int = 500) -> dict[str, int]:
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

    def accept_baseline(self, source_id: int, service: str) -> int:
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
        """Insert records, score each one, update incidents and save the checkpoint in one transaction."""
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
                samples = self._service_history(db, history, source_id, event)
                diagnostic = diagnostic_signal(event.message)
                if adaptive is not None:
                    diagnostic = diagnostic or integrity_signal(event.message)
                verdict, score, reason = detect(event, samples, diagnostic)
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
                row_id = cast(int, cursor.lastrowid)  # set, since the insert added a row
                if observations is not None:
                    observations.append((event, diagnostic, verdict))
                samples.append({"ts": event.ts, "severity": event.severity,
                                "template": event.template, "duration": event.duration, "verdict": verdict, "diagnostic": diagnostic})
                if rolling is not None:
                    verdict, family = self._apply_rolling(db, rolling, source_id, row_id, event, diagnostic, verdict, family)
                failure, repeat_gap = False, None
                if adaptive is not None:
                    verdict, family, failure, repeat_gap = self._apply_adaptive(
                        db, adaptive, source_id, row_id, event, diagnostic, (verdict, score, reason), family)
                if event.severity in ERRORS or verdict == "anomaly" or failure:
                    correlate(db, scope, source_id, row_id, event, family, repeat_gap)
            if checkpoint is not None:
                self._save_checkpoint(db, source_id, checkpoint)
            if inserted:
                touch(db)
        if observations:
            self.observe_batch(source_id, observations)
        return inserted

    @staticmethod
    def _service_history(db, history, source_id, event):
        """Recent records of the event's service, reloaded when the batch moves back in time."""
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
        return history[event.service]

    @staticmethod
    def _apply_rolling(db, rolling, source_id, row_id, event, diagnostic, verdict, family):
        """Rolling detector (rollback option): may upgrade a legacy verdict to an anomaly."""
        values = rolling.observe(source_id, event, diagnostic)
        if verdict == "anomaly" or not contextual_rule(values):
            return verdict, family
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
            (round(rolling_score, 2), rolling_reason, family, verdict, row_id),
        )
        return "anomaly", family

    @staticmethod
    def _apply_adaptive(db, adaptive, source_id, row_id, event, diagnostic, legacy, family):
        """Adaptive detector: replaces the legacy verdict and says whether the record is a failure."""
        verdict, score, reason = legacy
        decision = adaptive.observe(source_id, event, diagnostic, legacy)
        if not decision:
            return verdict, family, False, None
        if (decision.verdict, decision.score, decision.reason, decision.family) != (verdict, score, reason, family):
            db.execute(
                "UPDATE events SET verdict=?,score=?,reason=?,family=?,parameters=json_set(parameters,"
                "'$.legacy_verdict',?,'$.interpreted_outcome',?,'$.workload_key',?) WHERE id=?",
                (decision.verdict, decision.score, decision.reason, decision.family, verdict,
                 decision.outcome, decision.workload, row_id),
            )
        return decision.verdict, decision.family, decision.failure, decision.repeat_gap

    @staticmethod
    def _save_checkpoint(db, source_id, checkpoint):
        db.execute(
            "INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source,path) DO UPDATE SET "
            "device=excluded.device,inode=excluded.inode,generation=excluded.generation,"
            "offset=excluded.offset,anchor=excluded.anchor,skipping=excluded.skipping",
            checkpoint,
        )
        db.execute("UPDATE sources SET state='monitoring' WHERE id=?", (source_id,))

    def events(self, mode: str = "all", start: float = 0, end: float | None = None, severity: str = "", service: str = "",
               q: str = "", verdict: str = "", limit: int = 100, before: tuple[float, int] | None = None) -> list[Row]:
        """Search events newest first; `before` is a (ts, id) cursor for the next page."""
        clauses = ["ts>=?"]
        params: list[Any] = [start]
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

    # -- queries used by the API --
    def list_sources(self, limit: int = 100) -> list[Row]:
        rows = self.rows("SELECT * FROM sources ORDER BY id DESC LIMIT ?", (limit,))
        for row in rows:
            row["signals"] = self.signal_coverage(row["id"])
        return rows

    def live_source_count(self) -> int:
        return self.rows("SELECT count(*) AS count FROM sources WHERE active=1 AND mode='live'")[0]["count"]

    def live_source_paths(self, *, exclude: Path | str | None = None) -> list[str]:
        return [row["path"] for row in self.rows("SELECT path FROM sources WHERE mode='live' AND path<>?", (str(exclude),))]

    def is_live_source(self, source_id: int) -> bool:
        return bool(self.rows("SELECT id FROM sources WHERE id=? AND mode='live'", (source_id,)))

    def list_incidents(self, mode: str = "all", q: str = "", severity: str = "", status: str = "") -> list[Row]:
        """Newest incidents first; `q` matches an incident ID (INC-12, 12) or title and service text."""
        filters = "WHERE (?='all' OR mode=?) AND (?='' OR severity=?) AND (?='' OR status=?)"
        q = q.strip()
        if match := re.fullmatch(r"(?:INC-)?0*(\d{1,12})", q, flags=re.I):
            search = "AND id=?"
            search_values: tuple[int | str, ...] = (int(match[1]),)
        else:
            search = "AND (?='' OR instr(lower(title || ' ' || service),lower(?))>0)"
            search_values = (q, q)
        return self.rows(
            f"SELECT id,title,service,severity,status,started,updated,count,mode FROM incidents {filters} {search} "
            "ORDER BY updated DESC,id DESC LIMIT 120",
            (mode, mode, severity, severity, status, status, *search_values),
        )

    def set_incident_status(self, incident_id: int, status: str) -> bool:
        with self.connect(write=True) as db:
            if not db.execute("UPDATE incidents SET status=? WHERE id=?", (status, incident_id)).rowcount:
                return False
            touch(db)
        return True

    def change_version(self) -> int:
        """Increments on every write that the UI should refresh for."""
        return self.rows("SELECT version FROM changes WHERE singleton=1")[0]["version"]

    def mark_changed(self) -> None:
        with self.connect(write=True) as db:
            touch(db)

    def incident(self, incident_id: int) -> Row | None:
        """An incident with its supporting events, nearby context and any saved analysis."""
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

    def incident_context(self, incident: Row, *, preceding: bool = False, seconds: float = 60) -> list[Row]:
        """Nearby events of the same service or trace that are not part of the incident."""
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

    def overview(self, mode: str, minutes: int) -> Row:
        """Dashboard data for the last `minutes`: 30 chart buckets, busiest services and recent incidents."""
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


def touch(db: sqlite3.Connection) -> None:
    """Signal connected browsers (via /api/updates) that data changed."""
    db.execute("UPDATE changes SET version=version+1 WHERE singleton=1")
