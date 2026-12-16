import json
import re
import time

from .store import touch

INCIDENT_PATTERN = re.compile(r"\b(?:incident\s*#?\s*|inc[- ]?)(\d+)\b", re.I)
TIME_PATTERN = re.compile(r"\b(?:last|past)\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b", re.I)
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
        response = {"answer": "", "trace": [], "rows": [], "sources": [], "analysis": None,
                    "similar": [], "query": None, "generation": None}

        def step(tool, operation, count, summary):
            started = time.perf_counter()
            result = operation()
            response["trace"].append({"tool": tool, "result": summary, "records": count(result),
                                      "elapsed_ms": round((time.perf_counter() - started) * 1_000, 2)})
            return result

        question_incident = INCIDENT_PATTERN.search(question)
        if question_incident:
            incident_id = int(question_incident[1])
        related = bool(re.search(r"\b(similar|previously|recurr\w*|history)\b", normalized))
        before = bool(re.search(r"\b(before|preceded|preceding)\b", normalized))
        analysis_intent = bool(re.search(r"\b(why|cause|happened|explain|investigate|troubleshoot|recommend\w*|summari[sz]\w*|analy[sz]\w*)\b", normalized))
        query_intent = bool(re.search(r"\b(logs?|errors?|count|how many|show|which service|events?|failures?)\b", normalized))
        if incident_id and (related or before or analysis_intent or not query_intent):
            incident = step("inspect_incident", lambda: self.store.incident(incident_id),
                            lambda item: len(item["events"]) if item else 0,
                            f"Loaded stored incident INC-{incident_id:04d} and its evidence.")
            if not incident:
                response["answer"] = "That incident could not be found."
                return response
            if before:
                response["rows"] = step(
                    "retrieve_preceding_events",
                    lambda: [row for row in incident["context"] if row["ts"] < incident["started"]],
                    len, "Read events in the preceding 60 seconds for the same service or request.",
                )
                response["answer"] = f'{len(response["rows"])} related events immediately precede the first incident signal.'
                if not re.search(r"\b(why|cause|explain|recommend)\b", normalized):
                    return response
            if related:
                response["similar"] = step(
                    "search_incident_history", lambda: self.retrieval.similar(incident),
                    len, "Ranked older stored incidents by template and embedding similarity.",
                )
                response["answer"] = f'{len(response["similar"])} earlier incidents matched.'
                if not analysis_intent:
                    return response
            return self.explain(question, incident, response, step, generate)
        if related or before or analysis_intent and not query_intent:
            response["answer"] = "Open an incident or include an incident ID to investigate its evidence."
            return response
        if not query_intent:
            response["answer"] = "Ask for logs, a count, the service with the most errors, or an investigation of a selected incident."
            return response
        return self.query(normalized, mode, response, step)

    def explain(self, question, incident, response, step, generate):
        events = incident["events"]
        if not events:
            response["answer"] = "There are no supporting events to analyze."
            return response
        if not response["rows"]:
            response["rows"] = events[:8]
        errors = [row for row in events if row["severity"] in {"ERROR", "CRITICAL"}]
        evidence_rows = (errors or events)[:5]
        # Preserve the earliest concrete application signal and a later, distinct downstream observation.
        if len(events) > 1 and events[-1]["id"] not in {row["id"] for row in evidence_rows}:
            evidence_rows.append(events[-1])
        evidence = [{"id": f'E-{row["id"]}', "service": row["service"], "severity": row["severity"],
                     "message": row["message"][:260], "duration_ms": row["duration"],
                     "status": json.loads(row["parameters"]).get("status"), "verdict": row["verdict"]} for row in evidence_rows]
        context = " ".join([incident["title"], evidence_rows[0]["message"][:300], incident["service"]])
        search = step("retrieve_runbooks", lambda: self.retrieval.search(context, limit=3),
                      lambda result: len(result[0]), "Searched local troubleshooting documentation.")
        response["sources"], response["retrieval"] = search
        references = [{"id": item["id"], "text": item["text"], "title": item["title"]}
                      for item in response["sources"]]
        first = evidence[0]
        response["answer"] = (
            f'{incident["count"]} linked signals were recorded. An early supporting event from '
            f'{first["service"]} reported “{first["message"]}” [{first["id"]}]. '
            "The cause remains a hypothesis."
        )
        if generate:
            result, status = step(
                "generate_local_analysis",
                lambda: self.model.analyze(evidence, references, question),
                lambda item: len(item[0]["evidence"]) if item[0] else 0,
                "Requested a structured explanation from the local model and checked its citation IDs.",
            )
            response["analysis"], response["generation"] = result, status
            if result:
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
        if mode != "all":
            conditions.append("mode=?")
            values.append(mode)
        if match := TIME_PATTERN.search(text):
            sign = match[2][0]
            seconds = min(30 * 86_400, int(match[1]) * {"m": 60, "h": 3600, "d": 86400}[sign])
            conditions.append("ts>=?")
            if mode in {"historical", "replay"}:
                latest = self.store.rows("SELECT max(ts) AS ts FROM events WHERE mode=?", (mode,))[0]["ts"]
                values.append((latest if latest is not None else time.time()) - seconds)
            else:
                values.append(time.time() - seconds)
        if family := next((key for key, pattern in FAMILY_PATTERNS.items() if re.search(pattern, text)), ""):
            conditions.append("family=?")
            values.append(family)
        most = bool(re.search(r"\b(top|most|which service)\b", text))
        count = bool(re.search(r"\b(count|how many|number of)\b", text))
        if most or re.search(r"\b(errors?|failures?)\b", text):
            conditions.append("severity IN ('ERROR','CRITICAL')")
        if re.search(r"\b(anomal(?:y|ies)|unusual)\b", text):
            conditions.append("verdict IN ('anomaly','unusual')")
        if match := re.search(r'\bservice\s+["\']([\w./-]{1,80})["\']', text):
            conditions.append("lower(service)=?")
            values.append(match[1])
        if match := re.search(r'\b(?:containing|matching)\s+["\']([^"\']{1,160})["\']', text):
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
            lambda: self.store.rows(statement, values), len, "Executed a bounded, parameterized read-only query.",
        )
        response["query"] = {"sql": statement, "parameters": values}
        if most and response["rows"]:
            found = response["rows"][0]
            response["answer"] = f'{found["service"]} recorded the most matching errors ({found["errors"]}).'
        elif count:
            response["answer"] = f'{response["rows"][0]["matches"]} matching log entries.'
        else:
            response["answer"] = f'{len(response["rows"])} matching log entries displayed (limit 30).'
        return response
