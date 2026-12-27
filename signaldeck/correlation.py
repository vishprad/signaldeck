"""Group adverse events into incidents by trace, or by service, template, host and route within a time gap."""
import sqlite3

from .parsing import Event

LABELS = {
    "database": "Database errors", "authentication": "Authentication failures",
    "dependency": "Dependency interruption", "latency": "Elevated service latency",
    "exception": "Application exception",
}
TRACE_IDLE_SECONDS = 90  # A trace links events this close in time.
REPEAT_GAP_SECONDS = 5   # Default gap for repeats of one template; detectors may pass a longer one.


def correlate(db: sqlite3.Connection, scope: tuple[str, str], source_id: int, event_id: int, event: Event, family: str,
              repeat_gap: float | None = None) -> None:
    """Attach an adverse event to a related open incident, or open a new one."""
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
