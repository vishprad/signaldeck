import json
import re
import sqlite3
import time
from typing import Any

from .detection import diagnostic_signal
from .store import touch

INCIDENT_PATTERN = re.compile(r"\b(?:incident\s*#?\s*|inc[- ]?)(\d+)\b", re.I)
TIME_PATTERN = re.compile(r"\b(?:last|past)\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b", re.I)
DIAGNOSTIC_LINE = re.compile(r"^\s*(?:[\w.]*error|[\w.]*exception):\s*\S", re.I)
FAMILY_PATTERNS = {
    "database": r"\b(?:database|db|sqlite|postgres|mysql)\b",
    "authentication": r"\b(?:auth|authentication|credentials|login)\b",
    "latency": r"\b(?:slow|latency|timeout)\b",
    "dependency": r"\b(?:upstream|dependency|unavailable)\b",
}


class Investigator:
    def __init__(self, store, retrieval, model):
        self.store, self.retrieval, self.model = store, retrieval, model

    def ask(self, question, incident_id=None, mode="all", *, generate=True):
        question = question.strip()
        normalized = question.lower()
        response: dict[str, Any] = {"answer": "", "trace": [], "rows": [], "sources": [], "analysis": None,
                    "similar": [], "query": None, "generation": None}

        deadline = time.monotonic() + 45

        def step(tool, operation, count, summary, *, fallback=None, describe=None):
            started = time.perf_counter()
            try:
                if len(response["trace"]) >= 5 or time.monotonic() >= deadline:
                    raise TimeoutError("Investigation budget exhausted")
                result = operation()
                records = count(result)
                message = describe(result) if describe else summary
                status = "ok" if records else "empty"
                if tool == "generate_local_analysis" and not records:
                    status = "unavailable" if "unavailable" in message.lower() else "failed"
            except (OSError, sqlite3.Error, ValueError) as error:
                result, records = fallback, 0
                status, message = "failed", f"{tool.replace('_', ' ').capitalize()} failed ({type(error).__name__})."
            response["trace"].append({"tool": tool, "result": message, "records": records, "status": status,
                                      "elapsed_ms": round((time.perf_counter() - started) * 1_000, 2)})
            return result

        intent = re.sub(r"""["'][^"']*["']""", "", normalized)
        question_incident = INCIDENT_PATTERN.search(intent)
        if question_incident:
            incident_id = int(question_incident[1])
        related = bool(re.search(r"\b(similar|previously|recurr\w*|history)\b", intent))
        before = bool(re.search(r"\b(before|preceded|preceding|leading up to)\b", intent))
        analysis_intent = bool(re.search(
            r"\b(why|cause|explain|investigate|troubleshoot|recommend\w*|summari[sz]\w*|analy[sz]\w*|check first)\b", intent))
        query_intent = bool(re.search(r"\b(logs?|errors?|count|how many|show|which service|events?|anomalies|failures?)\b", intent))
        evidence_only = bool(re.search(r"\b(logs only|evidence only|no runbooks|without runbooks)\b", intent))
        if incident_id and (question_incident or related or before or analysis_intent or evidence_only or not query_intent):
            incident = step("inspect_incident", lambda: self.store.incident(incident_id),
                            lambda item: len(item["events"]) if item else 0,
                            "", describe=lambda item: f"Loaded incident INC-{incident_id:04d} and supporting events."
                            if item else f"Incident INC-{incident_id:04d} was not found.")
            if not incident:
                response["answer"] = (response["trace"][-1]["result"] if response["trace"][-1]["status"] == "failed"
                                      else "That incident could not be found.")
                return response
            if before:
                window = re.search(r"\b(\d{1,4})\s*(seconds?|minutes?|mins?|hours?|hrs?)\b", intent)
                seconds = min(3600, max(1, int(window[1]) * {"s": 1, "m": 60, "h": 3600}[window[2][0]])) if window else 60
                response["rows"] = step(
                    "retrieve_preceding_events",
                    lambda: self.store.incident_context(incident, preceding=True, seconds=seconds),
                    len, f"Read up to 30 related events from the preceding {seconds} seconds.", fallback=[],
                )
                response["answer"] = (response["trace"][-1]["result"] if response["trace"][-1]["status"] == "failed"
                                      else f'{len(response["rows"])} related events immediately precede the first incident signal.')
            if related:
                response["similar"] = step(
                    "search_incident_history", lambda: self.retrieval.similar(incident),
                    len, "", fallback=[],
                    describe=lambda rows: (f'Ranked earlier incidents using {rows[0]["method"]}.' if rows
                                           else "No earlier incidents qualified."),
                )
                finding = (response["trace"][-1]["result"] if response["trace"][-1]["status"] == "failed"
                           else f'{len(response["similar"])} earlier incidents matched.')
                response["answer"] = " ".join(filter(None, (response["answer"], finding)))
            if (before or related) and not analysis_intent:
                return response
            if query_intent and not analysis_intent and not evidence_only:
                response["rows"] = incident["events"][:30]
                response["answer"] = f'{incident["count"]} linked signals. Showing {len(response["rows"])} supporting events.'
                return response
            return self.explain(question, incident, response, step, generate, use_runbooks=not evidence_only)
        if related or before or analysis_intent and not query_intent:
            response["answer"] = "Open an incident or include an incident ID to investigate its evidence."
            return response
        if not query_intent:
            response["answer"] = "Ask for logs, a count, the service with the most errors, or an investigation of a selected incident."
            return response
        return self.query(normalized, mode, response, step)

    def explain(self, question, incident, response, step, generate, *, use_runbooks):
        events = incident["events"]
        if not events:
            response["answer"] = "There are no supporting events to analyze."
            return response
        errors = [row for row in events if row["severity"] in {"ERROR", "CRITICAL"}]
        evidence_rows = (errors or events)[:5]
        # Preserve the earliest concrete application signal and a later, distinct downstream observation.
        if len(events) > 1 and events[-1]["id"] not in {row["id"] for row in evidence_rows}:
            evidence_rows.append(events[-1])
        diagnostics = [
            row for row in incident["context"]
            if DIAGNOSTIC_LINE.match(row["message"])
            and any(
                row["source"] == event["source"] and row["service"] == event["service"]
                and (not row["trace"] or row["trace"] == event["trace"])
                and 0 < row["id"] - event["id"] <= 6 and 0 <= row["ts"] - event["ts"] <= 3
                for event in evidence_rows
            )
        ][:3]
        diagnostic_ids = {row["id"] for row in diagnostics}
        evidence_rows.extend(diagnostics)
        existing = {row["id"] for row in response["rows"]}
        response["rows"].extend(row for row in evidence_rows if row["id"] not in existing)
        evidence = [{"id": f'E-{row["id"]}', "service": row["service"], "severity": row["severity"],
                     "message": row["message"][:260], "duration_ms": row.get("duration"),
                     "status": json.loads(row.get("parameters", "{}")).get("status"), "verdict": row.get("verdict"),
                     "nearby_diagnostic": row["id"] in diagnostic_ids, "trace": row["trace"], "timestamp": row["ts"]}
                    for row in evidence_rows]
        first = evidence[0]
        finding = (
            f'{incident["count"]} linked signals were recorded. An early supporting event from '
            f'{first["service"]} reported “{first["message"]}” [{first["id"]}]. '
            "The cause remains a hypothesis."
        )
        response["answer"] = " ".join(filter(None, (response["answer"], finding)))
        if diagnostics:
            response["answer"] += " " + " ".join(
                f'A nearby log from the same source reports “{row["message"][:260]}” [E-{row["id"]}].'
                for row in diagnostics
            )
        result: Any = None
        if generate:
            result, status = step(
                "generate_local_analysis",
                lambda: self.model.analyze(evidence, question),
                lambda item: len(item[0]["evidence"]) if item[0] else 0,
                "", fallback=(None, "Local model request failed"),
                describe=lambda item: f"{item[1]}. Verified log evidence selection." if item[0] else item[1],
            )
            response["analysis"], response["generation"] = result, status
        if use_runbooks:
            cause = next((row for row in evidence if result and row["id"] == result.get("cause_event_id")), None)
            observed = next((row for row in evidence if result and row["id"] == result["evidence"][0]), None)
            diagnostic = cause or (observed if observed and (
                observed["nearby_diagnostic"] or diagnostic_signal(observed["message"])
            ) else None)
            query = (f'{diagnostic["service"]} {diagnostic["message"]}' if diagnostic else
                     " ".join([incident["title"], evidence_rows[0]["message"][:300],
                               *(row["message"][:180] for row in diagnostics), incident["service"]]))
            response["sources"], response["retrieval"] = step(
                "retrieve_runbooks", lambda: self.retrieval.search(query, limit=3),
                lambda item: len(item[0]), "", fallback=([], "Runbook search unavailable"),
                describe=lambda item: f"Searched local runbooks using {item[1]}.",
            )
            if diagnostic and response["sources"] and len(response["trace"]) < 5:
                check, _ = step(
                    "select_diagnostic_check", lambda: self.model.recommend(diagnostic, response["sources"]),
                    lambda item: int(bool(item[0])), "", fallback=(None, "Check selection failed"),
                    describe=lambda item: item[1],
                )
                if check:
                    result.update(check)
            if result and not any(row["status"] == "failed" for row in response["trace"]):
                with self.store.connect(write=True) as db:
                    saved = {"analysis": result, "sources": response["sources"], "retrieval": response["retrieval"]}
                    changed = db.execute(
                        "UPDATE incidents SET analysis=? WHERE id=? AND count=?",
                        (json.dumps(saved), incident["id"], incident["count"]),
                    ).rowcount
                    if changed:
                        touch(db)
        return response

    def query(self, text, mode, response, step):
        conditions, values = [], []
        intent = re.sub(r"""["'][^"']*["']""", "", text)
        if mode != "all":
            conditions.append("mode=?")
            values.append(mode)
        if match := TIME_PATTERN.search(intent):
            sign = match[2][0]
            seconds = min(30 * 86_400, int(match[1]) * {"m": 60, "h": 3600, "d": 86400}[sign])
            conditions.append("ts>=?")
            if mode in {"historical", "replay"}:
                latest = self.store.rows("SELECT max(ts) AS ts FROM events WHERE mode=?", (mode,))[0]["ts"]
                values.append((latest if latest is not None else time.time()) - seconds)
            else:
                values.append(time.time() - seconds)
        if family := next((key for key, pattern in FAMILY_PATTERNS.items() if re.search(pattern, intent)), ""):
            conditions.append("family=?")
            values.append(family)
        most = bool(re.search(r"\b(top|most|which service)\b", intent))
        count = bool(re.search(r"\b(count|how many|number of)\b", intent))
        if most or re.search(r"\b(errors?|failures?)\b", intent):
            conditions.append("severity IN ('ERROR','CRITICAL')")
        if re.search(r"\banomal(?:y|ies)\b", intent):
            conditions.append("verdict='anomaly'")
        elif re.search(r"\bunusual\b", intent):
            conditions.append("verdict IN ('anomaly','unusual')")
        if match := re.search(r'\bservice\s+["\']([\w./-]{1,80})["\']', text):
            conditions.append("lower(service)=?")
            values.append(match[1])
        if match := re.search(r'\b(?:contain(?:s|ing)?|matching)\s+["\']([^"\']{1,160})["\']', text):
            conditions.append("instr(lower(message),?)>0")
            values.append(match[1])
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        if most:
            statement = "SELECT service,count(*) AS errors FROM events" + where + " GROUP BY service ORDER BY errors DESC, service LIMIT 8"
        elif count:
            statement = "SELECT count(*) AS matches FROM events" + where
        else:
            statement = ("SELECT id,ts,service,severity,message,verdict FROM events" + where
                         + " ORDER BY ts DESC,id DESC LIMIT 30")
        response["rows"] = step(
            "calculate_event_statistics" if count or most else "query_logs",
            lambda: self.store.rows(statement, values), len, "Executed a bounded, parameterized read-only query.", fallback=[],
        )
        response["query"] = {"sql": statement, "parameters": values}
        if response["trace"][-1]["status"] == "failed":
            response["answer"] = response["trace"][-1]["result"]
        elif most and response["rows"]:
            found = response["rows"][0]
            response["answer"] = f'{found["service"]} recorded the most matching errors ({found["errors"]}).'
        elif count:
            response["answer"] = f'{response["rows"][0]["matches"]} matching log entries.'
        else:
            response["answer"] = f'{len(response["rows"])} matching log entries displayed (limit 30).'
        return response
