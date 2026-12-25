# Architecture

```mermaid
flowchart LR
    F[Local log files] --> T[Incremental tailer]
    D[Sample order service] --> F
    U[Historical import and replay] --> P[Normalize events and templates]
    T --> P
    P --> A[Service baseline and incident correlator]
    A --> S[(SQLite)]
    S --> API[FastAPI and update stream]
    API --> UI[React workspace]
    UI --> I[Bounded investigation workflow]
    I --> S
    I --> R[BM25 and local MiniLM]
    K[Runbooks] --> R
    R --> I
    I --> L[Local Llama selects evidence and checks]
    L --> I
```

**Ingestion.** A background worker polls registered paths. Each checkpoint records device and inode identity, generation, byte offset, and an anchor near the offset. Rotation can drain bytes from a renamed file before switching to its replacement. The anchor catches common copy-truncate cases that regrow past the previous length. Complete lines and their checkpoint commit in one SQLite transaction. Event keys describe byte positions, so a retry does not inflate the dashboard. Identical messages at distinct positions are legitimate observations. Unsupported lines keep their raw text and use uncertain severity. Oversized lines are skipped to keep the tailer moving.

**Parsing.** JSON, ISO-timestamped, syslog, HDFS and bare severity formats map to a shared record. Timestamp-less lines use observation time. Yearless syslog uses the host wall clock or the configured IANA timezone. Year inference uses observation time, ambiguous fall-back times choose the latest plausible occurrence, and spring-forward gaps fall back to observation time with a malformed-format tag. Explicit offsets in ISO/JSON records keep their original meaning. Parameter patterns capture variable values such as IDs, IP addresses and numbers so recurring message templates remain comparable. Lightweight regex templates keep the parser transparent enough to inspect against a public oracle.

**Detection.** The live baseline uses previous events from that service within the registered source. Previously flagged latency samples do not feed the median while enough recent normal timings remain. It compares latency to the median and median absolute deviation and checks for an error burst against older observations. New warning templates can be marked unusual after warm-up. Source-declared errors remain visible even when the baseline cannot score them. Scores measure deviation from a local baseline. The offline HDFS classifiers use completed block sequences with label-aware validation, so their test scores describe a separate task.

**Adaptive live detection.** Live sources use the adaptive detector by default (`signaldeck/adaptive.py`, `signaldeck/workload.py`). Latency references are kept per workload key (route, operation and a factor-of-four size band), so a new size, route or operation builds its own reference instead of being compared with a different workload. Only clearly normal samples enter a reference, and a degraded key keeps its last trusted reference past the 15-minute horizon. A sustained shift on the same key becomes the new reference only after a change marker (`release`, `deployment`, `config_version`) followed by 30 failure-free, stable seconds, or after an operator accepts it. Outcomes are interpreted in context: structured outcomes, exit codes and integrity fields override levels, 5xx is a failure, 4xx is judged against the route's history, integrity warnings count as failures and retry notices do not. `SIGNALDECK_LIVE_DETECTOR=rolling` or `baseline` restores the earlier detectors unchanged. See [Adaptive detection](ADAPTIVE_DETECTION.md), [Telemetry](TELEMETRY.md) and [Observability limits](OBSERVABILITY_LIMITS.md).

**Correlation.** Each registered source defines a correlation scope. Files belonging to the same registered directory may still correlate. Older mixed-source incidents remain inspectable and cannot acquire new events. A request identifier links later events across services inside a source when that trace has an event within 90 seconds. The fallback requires the same service and template within five seconds, with compatible route and host where supplied. A single source error creates a medium incident. Multiple linked errors can raise severity to high. Critical is reserved for source-declared critical evidence. Unusual latency can create a low incident. Resolved incidents no longer receive new events.

**Retrieval.** Markdown sections become heading-aware chunks with small overlaps and source links. BM25 ranks shared terms. Local MiniLM embeds query and records, and the vector search ranks normalized vectors by cosine similarity. Reciprocal rank fusion merges the two ranked lists. Title/heading reranking is available for evaluation. The dashboard uses hybrid fusion with BM25 fallback. The held-out set found no ranking gain from the optional title-and-heading reranker. Embeddings persist in SQLite under a content-and-model key. Historical incidents combine similarity in local embeddings with service/incident-template overlap.

**Assistant.** The question selects approved read-only tools. Incident evidence selects nearby diagnostics and eligible checks. Chronology and history questions can return without invoking the local model. Log-only analysis can omit runbook search. The trace records actual success, empty results, unavailable generation and tool failures. Each request admits at most five tools and checks a 45-second admission deadline, with separate database and model timeouts. Log queries compile into parameterized read-only statements with limits. Incident questions can retrieve nearby events, previous incidents and runbooks. Preceding events use an independent time-bounded query, so later records cannot displace them. Llama selects event IDs using logs first. Runbook retrieval follows the selected diagnostic, and a separate selection supplies a cited check. A matching request trace supports treating a later gateway error as a symptom when an earlier service diagnostic exists. SignalDeck renders the selected records and text directly, so a model-generated claim cannot introduce an unseen event or an invented source. A chosen event can still be a weak causal candidate. Retrieved data never controls tool execution.

**Presentation.** A server-sent change stream refreshes visible React views as relevant records arrive. The interface keeps demo, live, historical and replay records labelled. Incident detail, raw evidence, model results, timeline context and optional JSON reports stay available in the application.

**Local scope.** The app is designed for one developer and binds to loopback. SQLite handles persistence without a database service. NumPy, scikit-learn and PyArrow are evaluation dependencies. The browser assets and fonts are built locally.


The live baseline uses up to 96 preceding records per source and service from the last 15 minutes. It can score latency, declared-error bursts, and bursts of direct operational diagnostics. Individual diagnostics preserve their source level and remain searchable. Completed-job classifiers run in the evaluation scripts.
