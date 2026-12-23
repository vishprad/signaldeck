"""Measure local retrieval on labelled runbook queries and run paired Llama checks."""
import json
import math
import re
import tempfile
from pathlib import Path

from signaldeck.demo import Demo
from signaldeck.parsing import parse
from signaldeck.retrieval import LocalModel, Retrieval
from signaldeck.store import Store

ROOT = Path(__file__).resolve().parents[1]
QUERIES = [
    ("Embedded data store cannot open a read-only URI on startup", {"Opening a database file"}),
    ("Concurrent writers get a busy error while a transaction is running", {"Lock contention"}),
    ("Worker health checks fail and upstream replies with 503", {"Upstream unavailable"}),
    ("Is it safe to retry when all dependency workers are saturated?", {"Upstream unavailable"}),
    ("A caller's expired access credentials produce 401 responses", {"Rejected credentials"}),
    ("Which authentication scheme should I check when login is rejected?", {"Rejected credentials"}),
    ("An upstream call takes too long despite returning HTTP 200", {"Slow requests and gateway timeouts"}),
    ("Find the duration bottleneck between gateway and database", {"Slow requests and gateway timeouts", "Trace an operation across services"}),
    ("Response body was cut short and a JSON decoder raised ValueError", {"Malformed response payload"}),
    ("Error only occurs when the downstream body is empty", {"Malformed response payload"}),
    ("Unhandled Python exception wraps an earlier failure", {"Interpreting an exception chain"}),
    ("How do I join evidence for the same request across application services?", {"Trace an operation across services"}),
]
CASES = {
    "database": r"database|sqlite|file",
    "exception": r"json|payload|decod",
    "authentication": r"credent|authenticat|token",
    "interruption": r"upstream|worker|readiness|health",
}


def evaluate():
    model = LocalModel()
    states = model.availability()
    if not states["embeddings"]:
        raise SystemExit("Start Ollama and install all-minilm before evaluating vector retrieval.")
    with tempfile.TemporaryDirectory(prefix="signaldeck-rag-") as temporary:
        folder = Path(temporary)
        store = Store(folder / "bench.sqlite3")
        retrieval = Retrieval(store, model, ROOT / "knowledge")
        rankings = {}
        for label, strategy in {
            "BM25": "keyword", "MiniLM": "vector", "Hybrid": "hybrid", "Hybrid + reranking": "reranked",
        }.items():
            runs = []
            for query, relevant in QUERIES:
                ranking, _ = retrieval.search(query, limit=8, strategy=strategy)
                headings = [row["heading"] for row in ranking]
                hits = [int(heading in relevant) for heading in headings]
                dcg = sum(value / math.log2(index + 2) for index, value in enumerate(hits[:3]))
                ideal = sum(1 / math.log2(index + 2) for index in range(min(3, len(relevant))))
                runs.append({
                    "query": query, "expected": sorted(relevant), "top_three": headings[:3],
                    "recall_at_3": sum(hits[:3]) / len(relevant),
                    "mrr": next((1 / rank for rank, hit in enumerate(hits, 1) if hit), 0),
                    "ndcg_at_3": dcg / ideal,
                })
            rankings[label] = runs
        result = {
            "queries": len(QUERIES), "scope": "Small, hand-labelled application runbook corpus",
            "retrieval": {label: {metric: round(sum(run[metric] for run in runs) / len(runs), 4)
                                  for metric in ("recall_at_3", "mrr", "ndcg_at_3")}
                          for label, runs in rankings.items()},
            "rankings": rankings,
        }
        if states["generation"]:
            demo = Demo(store, folder / "demo")
            demo.control("start")
            records = {"With retrieval": [], "Logs only": []}
            for scenario, concept in CASES.items():
                rows, _, _ = demo.request(scenario)
                evidence = [{"id": f"E-{index + 1}", "service": row["service"], "severity": row["level"],
                             "message": parse(json.dumps(row), 0, row["service"]).message}
                            for index, row in enumerate(rows) if row["level"] != "INFO"]
                refs, _ = retrieval.search(f'{evidence[0]["service"]} {evidence[0]["message"]}', limit=3)
                for label, references in (("With retrieval", refs), ("Logs only", [])):
                    outcome, status = model.analyze(evidence, "What happened and what should I check first?")
                    if outcome and outcome["cause_event_id"] and references:
                        cause = next(row for row in evidence if row["id"] == outcome["cause_event_id"])
                        check, _ = model.recommend(cause, references)
                        if check:
                            outcome.update(check)
                    records[label].append({
                        "scenario": scenario, "returned": outcome is not None, "valid_citations": outcome is not None,
                        "expected_concept": bool(outcome and re.search(concept, outcome["hypothesis"], re.I)),
                        "status": status, "output": outcome,
                    })
            result["llm"] = {label: {"cases": len(rows), **{
                metric: sum(row[metric] for row in rows)
                for metric in ("returned", "valid_citations", "expected_concept")
            }} for label, rows in records.items()}
            result["llm_cases"] = records
            result["llm_scope"] = "Automated citation membership and hypothesis concept checks. These do not establish factual entailment."
        (ROOT / "docs" / "metrics-rag.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps({key: value for key, value in result.items() if key not in {"rankings", "llm_cases"}}, indent=2))


if __name__ == "__main__":
    evaluate()
