"""Score held-out retrieval, historical ranking, assistant answers and cited explanations."""
import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from signaldeck.assistant import Investigator
from signaldeck.ingestion import tail
from signaldeck.retrieval import LocalModel, Retrieval
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = (
    ("Database opens on my laptop but the read-only deployment says unable to open file", "Opening a database file"),
    ("Our embedded datastore returns busy whenever two writers overlap", "Lock contention"),
    ("Readiness probes are red across all upstream workers and the proxy returns 503", "Upstream unavailable"),
    ("A caller gets 401 after rotating a credential", "Rejected credentials"),
    ("HTTP succeeds but p95 request duration jumped after rollout", "Slow requests and gateway timeouts"),
    ("The client decoded a truncated response body and got unexpected end of JSON", "Malformed response payload"),
    ("The outer RuntimeError wraps the original Python exception", "Interpreting an exception chain"),
    ("Find messages belonging to a single distributed operation across services", "Trace an operation across services"),
    ("The development server cannot listen because a process already owns its port", "Port already in use"),
    ("A missing file gives unable to open on SQLite startup before the gateway returns 503", "Opening a database file"),
    ("My logs say address already in use when Vite starts", "Port already in use"),
    ("Two SQLite transactions leave one stuck on database is locked", "Lock contention"),
    ("Malformed payload with unexpected EOF is recorded by the decoder", "Malformed response payload"),
    ("A failed login returns HTTP 401 after the session expired", "Rejected credentials"),
    ("Upstream workers restart together and the load balancer sends service unavailable", "Upstream unavailable"),
    ("Which span in the request chain should I examine when requests time out?", "Slow requests and gateway timeouts"),
)
# Expected causal messages and acceptable checks are fixed independently of model choices.
CASES = (
    ("file", "SQLite cannot open database file in read-only mode", "Database lookup failed upstream",
     "Opening a database file", r"path|parent directory|permission|file exists"),
    ("contention", "SQLite database is locked while committing transaction", "Checkout operation failed",
     "Lock contention", r"transaction|write lock"),
    ("credentials", "Authentication rejected expired credentials with status 401", "Login failed",
     "Rejected credentials", r"credential|authentication scheme"),
    ("dependency", "Upstream worker readiness failed with connection refused", "HTTP 503 from downstream gateway",
     "Upstream unavailable", r"dependency|worker|upstream"),
    ("json", "JSONDecodeError: unexpected end of malformed response payload", "Order lookup failed",
     "Malformed response payload", r"payload|content.type|response|body"),
    ("python", "ValueError: invalid order total caused the handler exception", "RuntimeError: operation failed",
     "Interpreting an exception chain", r"application frame|exception cause|controlled input"),
    ("port", "Vite Error: Port 8123 is already in use", "Development server startup failed",
     "Port already in use", r"listen|port|process"),
    ("uncertain", "Unexpected termination", "Job ended", "", r"$^"),
)


# The first evidence-first implementation was scored on these development probes.
PROBE_CASES = (
    ("readonly", "SQLite unable to open database file after mounting a read-only volume",
     "Gateway error while loading catalogue", "Opening a database file", r"path|directory|permissions"),
    ("socket", "Vite could not listen: Error: Port 4101 is already in use",
     "Development process exited during startup", "Port already in use", r"listen|port|process"),
    ("decoder", "JSONDecodeError: response body ended halfway through the payload",
     "Downstream request returned a generic 500 error", "Malformed response payload", r"payload|content.type|response|body"),
    ("login", "Authentication rejected an expired access token with HTTP 401",
     "Client request failed after sign-in", "Rejected credentials", r"credential|authentication scheme"),
    ("worker", "Connection refused by the only available upstream worker",
     "Reverse proxy reported upstream unavailable", "Upstream unavailable", r"dependency|worker|upstream"),
    ("unknown", "Worker stopped unexpectedly", "Batch processing ended", "", r"$^"),
)


# Fixed before running the revised pipeline.
FINAL_CASES = (
    ("filemount", "SQLite database connection failed: unable to open database file under the service account",
     "Checkout failed at the edge gateway", "Opening a database file", r"path|directory|permissions"),
    ("write", "SQLite OperationalError: database is locked during a write transaction",
     "Database operation failed in the gateway", "Lock contention", r"transaction|write lock"),
    ("listen", "Vite error: local port 5320 is already in use",
     "Upstream server unavailable in gateway", "Port already in use", r"listen|port|process"),
    ("invalid", "JSONDecodeError: malformed response payload with an incomplete object",
     "Gateway received a downstream error", "Malformed response payload", r"payload|content.type|response|body"),
    ("ambiguous", "Task ended earlier than expected", "Service operation ended", "", r"$^"),
)


def put(store, directory, name, rows, start):
    path = directory / f"{name}.log"
    source = store.source(path, "live", name)
    path.write_text("".join(json.dumps({
        "timestamp": start + offset, "service": service, "level": level,
        "message": message, "request_id": trace,
    }) + "\n" for offset, service, level, message, trace in rows))
    assert tail(store, source, path) == len(rows)
    return store.rows("SELECT id FROM incidents ORDER BY id DESC LIMIT 1")[0]["id"]


def rank_summary(cases):
    return {"cases": len(cases), "top_one": sum(row["rank"] == 1 for row in cases),
            "top_three": sum(0 < row["rank"] <= 3 for row in cases),
            "mean_reciprocal_rank": round(sum(1 / row["rank"] for row in cases if row["rank"]) / len(cases), 4)}


def retrieval_cases(retrieval):
    report = {}
    for strategy in ("keyword", "vector", "hybrid", "reranked"):
        cases = []
        for question, expected in QUESTIONS:
            result, method = retrieval.search(question, limit=5, strategy=strategy)
            headings = [item["heading"] for item in result]
            cases.append({"question": question, "expected": expected, "rank": headings.index(expected) + 1
                          if expected in headings else 0, "top_three": headings[:3], "method": method})
        report[strategy] = {**rank_summary(cases), "details": cases}
    return report


def fixture(directory, cases=CASES):
    store = Store(directory / "investigation.sqlite3")
    ids = {}
    for index, (case, origin, symptom, _, _) in enumerate(cases):
        base = 1780000000 + index * 300
        ids[case] = put(store, directory, case, [
            (-35, case, "INFO", "Earlier setup", "t1"),
            (-4, case, "INFO", "Request accepted", "t1"),
            (0, case, "ERROR", origin, "t1"),
            (2, "gateway", "ERROR", symptom, "t1"),
            *[(3, case, "INFO", "Later activity", "")] * 35,
        ], base)
    return store, ids


def answer_cases(store, ids, retrieval, model):
    investigator = Investigator(store, retrieval, model)
    questions = (
        ("How many database errors occurred?", None, lambda answer: answer["rows"] == [{"matches": 3}]),
        ("Which service generated the most errors?", None,
         lambda answer: answer["rows"][0] == {"service": "gateway", "errors": 8}),
        ('Show logs containing "database file"', None,
         lambda answer: [row["message"] for row in answer["rows"]] == [CASES[0][1]]),
        ('Show errors for service "credentials"', None,
         lambda answer: [row["message"] for row in answer["rows"]] == [CASES[2][1]]),
        ('How many log events contain "error"?', None, lambda answer: answer["rows"] == [{"matches": 4}]),
        ('Count logs containing "last 10 minutes"', None, lambda answer: answer["rows"] == [{"matches": 0}]),
        ("What happened immediately before this incident?", ids["file"],
         lambda answer: [row["message"] for row in answer["rows"]] == ["Earlier setup", "Request accepted"]),
        ("What happened in the 10 seconds before this incident?", ids["file"],
         lambda answer: [row["message"] for row in answer["rows"]] == ["Request accepted"]),
        (f'Show logs for incident {ids["credentials"]}', None,
         lambda answer: [row["message"] for row in answer["rows"]] == list(CASES[2][1:3])),
        ("Explain incident 999999", None, lambda answer: answer["answer"] == "That incident could not be found."),
        ("How many anomalies occurred?", None, lambda answer: answer["rows"] == [{"matches": 0}]),
        ("Can you fix my taxes?", None, lambda answer: not answer["trace"] and "Ask for logs" in answer["answer"]),
    )
    results = []
    for question, incident, verify in questions:
        answer = investigator.ask(question, incident, mode="live", generate=False)
        results.append({"question": question, "correct": bool(verify(answer)), "answer": answer["answer"],
                        "rows": [row.get("message", row.get("matches", row.get("service"))) for row in answer["rows"]],
                        "tools": [step["tool"] for step in answer["trace"]]})
    return {"cases": len(results), "correct": sum(row["correct"] for row in results), "details": results}


def history_cases(directory, model):
    store, earlier = fixture(directory)
    retrieval = Retrieval(store, model, ROOT / "knowledge")
    queries = (
        ("file", "Cannot open SQLite database file in read-only mode"),
        ("contention", "Database locked during SQLite transaction commit"),
        ("credentials", "Authentication failed because an expired credential returned 401"),
        ("dependency", "Upstream worker readiness check hit connection refused"),
        ("json", "Malformed response payload triggered JSONDecodeError at end of input"),
        ("python", "Handler exception wraps ValueError for an invalid order total"),
        ("port", "Vite startup error: port is already in use"),
    )
    cases = []
    for index, (expected, message) in enumerate(queries):
        latest = put(store, directory, expected + "-later", [(0, expected, "ERROR", message, "latest")],
                     1780010000 + index * 300)
        hits = [row["id"] for row in retrieval.similar(store.incident(latest))]
        relevant = earlier[expected]
        cases.append({"query": message, "rank": hits.index(relevant) + 1 if relevant in hits else 0,
                      "expected_id": relevant, "result_ids": hits})
        # Each query is independent of the other later comparative queries.
        with store.connect(write=True) as db:
            db.execute("DELETE FROM incident_traces WHERE incident=?", (latest,))
            db.execute("DELETE FROM incident_events WHERE incident=?", (latest,))
            db.execute("DELETE FROM incidents WHERE id=?", (latest,))
    unrelated = put(store, directory, "unrelated", [(0, "certificate", "ERROR",
                    "TLS handshake rejected an expired certificate", "new")], 1780019000)
    hits = retrieval.similar(store.incident(unrelated))
    return {**rank_summary(cases), "irrelevant_results_for_unrelated_query": len(hits), "details": cases}


class LogsOnly:
    def search(self, *args, **kwargs):
        return [], "Logs-only control"


def explanation_cases(store, ids, retrieval, model, suite=CASES):
    results = {}
    for label, retriever in (("With retrieval", retrieval), ("Logs only", LogsOnly())):
        investigator = Investigator(store, retriever, model)
        cases = []
        for key, origin, _, heading, check in suite:
            answer = investigator.ask("What happened and what should I check first?", ids[key], mode="live")
            analysis = answer["analysis"] or {}
            references = {row["id"]: row for row in answer["sources"]}
            events = {f'E-{row["id"]}': row["message"] for row in answer["rows"]}
            summary = analysis.get("summary", "")
            hypothesis = analysis.get("hypothesis", "")
            suggestion = analysis.get("next_check", "")
            cited_events = re.findall(r"\[(E-\d+)\]", summary + " " + hypothesis)
            cited_sections = analysis.get("sources", [])
            quoted_claims = re.findall(r'“(.*?)” \[(E-\d+)\]', summary + " " + hypothesis)
            factual_quotes = (bool(quoted_claims) and len(quoted_claims) == len(cited_events)
                              and all(events.get(identifier, "")[:260] == quote for quote, identifier in quoted_claims))
            cause_supported = (origin in hypothesis and factual_quotes if heading else
                               "uncertain" in hypothesis.lower() and factual_quotes)
            observation_correct = origin in summary and factual_quotes
            check_grounded = bool(suggestion and len(cited_sections) == 1
                                  and suggestion in references.get(cited_sections[0], {}).get("text", ""))
            check_correct = bool(heading and check_grounded and references[cited_sections[0]]["heading"] == heading
                                 and re.search(check, suggestion, re.I))
            cases.append({"case": key, "returned": bool(analysis), "factual_quotes": factual_quotes,
                          "observation_correct": observation_correct, "cause_supported": cause_supported,
                          "check_grounded": check_grounded, "check_correct": check_correct,
                          "irrelevant_check": bool(suggestion and not check_correct),
                          "status": answer["generation"], "analysis": analysis})
        keys = ("returned", "factual_quotes", "observation_correct", "cause_supported",
                "check_grounded", "check_correct", "irrelevant_check")
        results[label] = {"cases": len(cases), **{key: sum(row[key] for row in cases) for key in keys}, "details": cases}
    return results


def cause_agreement(explanations):
    retrieved, logs_only = (explanations[k]["details"] for k in ("With retrieval", "Logs only"))
    return {
        "cases": len(retrieved),
        "identical_hypotheses": sum((a["analysis"] or {}).get("hypothesis") is not None and
                                   a["analysis"]["hypothesis"] == (b["analysis"] or {}).get("hypothesis")
                                   for a, b in zip(retrieved, logs_only, strict=True)),
    }


def run():
    with TemporaryDirectory(prefix="signaldeck-held-out-") as temporary:
        folder = Path(temporary)
        store, ids = fixture(folder)
        model = LocalModel()
        status = model.availability()
        retrieval = Retrieval(store, model, ROOT / "knowledge")
        history = folder / "history"
        history.mkdir()
        probes = folder / "probes"
        probes.mkdir()
        probe_store, probe_ids = fixture(probes, PROBE_CASES)
        probe_retrieval = Retrieval(probe_store, model, ROOT / "knowledge")
        probe = (explanation_cases(probe_store, probe_ids, probe_retrieval, model, PROBE_CASES)
                 if status["generation"] else {})
        fresh = folder / "final"
        fresh.mkdir()
        fresh_store, fresh_ids = fixture(fresh, FINAL_CASES)
        fresh_retrieval = Retrieval(fresh_store, model, ROOT / "knowledge")
        explanations = explanation_cases(store, ids, retrieval, model) if status["generation"] else {}
        final = (explanation_cases(fresh_store, fresh_ids, fresh_retrieval, model, FINAL_CASES)
                 if status["generation"] else {})
        return {
            "models": status, "retrieval": retrieval_cases(retrieval),
            "queries": answer_cases(store, ids, retrieval, model),
            "similarity": history_cases(history, model),
            "explanations": explanations,
            "cause_agreement": cause_agreement(explanations) if explanations else {},
            "development_probe_explanations": probe,
            "fresh_explanations": final,
            "fresh_cause_agreement": cause_agreement(final) if final else {},
            "scope": "Prior authored cases are development evidence. The final five are new authored fixture cases; production relevance remains unmeasured.",
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/metrics-investigation.json")
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print({key: value.get("correct", value.get("top_one")) for key, value in report.items() if isinstance(value, dict)})
