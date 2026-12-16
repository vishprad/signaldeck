# SignalDeck case study

## From file offsets to incident evidence

A local log stream can contain a partial line, then rotate while it is being read. SignalDeck stores the event and checkpoint together in SQLite. This keeps position and evidence consistent after a retry. The tailer reads bounded blocks and tracks file identity and an anchor near the last byte read. Rotation tests exercise a renamed file receiving one final append and a copy-truncated file that has already regrown.

The order demo executes SQLite queries, real credential comparisons, JSON decoding, a dependency queue timeout, and delayed request handling. Tests exercise failure signals across the database, orders service, and gateway. Ground-truth scenario labels are written to a separate file. The monitor processes ordinary operational logs with request IDs. Five failed database requests produced 15 supporting events in one incident.

A first correlation pass grouped the database events but split downstream events because it kept only the first request identifier for a recurring incident. The correlator now indexes each linked request identifier. New downstream observations can follow their request to the same incident, even after more requests have joined.

## Model choice and held-out errors

The HDFS comparison uses complete block sequences and keeps matching normalized run-collapsed sequences together. Logistic regression learned which event and transition features predict labelled abnormal blocks. The Isolation Forest learned to distinguish unusual feature patterns among blocks labelled normal, and the statistical and frequency baselines offered simpler comparisons.

Validation selected logistic regression. It scored **0.9898 F1** on 28,123 held-out blocks. It flagged 338 of 342 labelled anomalies and produced three false positives among 27,781 normal blocks. All seven misclassified blocks contained familiar event templates. Three of the four missed blocks contained warning or error entries. The result demonstrates why template novelty or severity alone gives an incomplete signal. [Model definitions and results](metrics-ml.json)

For live logs, SignalDeck uses prior service behavior to recognize unusual latency and error bursts. The median absolute deviation estimates how far timings usually vary from their median. Completed HDFS block labels do not transfer directly to uneven application streams, and the benchmark cannot establish the live detector's accuracy.

## Retrieval and model constraints

On 12 hand-labelled questions, BM25 measured 0.9444 MRR and hybrid retrieval 0.9583. MiniLM alone tied hybrid on this set. Title-and-heading reranking reduced MRR to 0.9167. SignalDeck defaults to hybrid fusion and keeps the reranking comparison reproducible. The corpus and query set are small and were used during development. [Rankings and labelled questions](metrics-rag.json)

An early free-text explanation invented a 401 response while referencing real event IDs. The current model selects from verified event IDs and the checks available in the best retrieved runbook section. SignalDeck displays the exact logged message and runbook check with their source IDs. It marks possible contributors as tentative. Both logs-only and retrieved-document variants selected a matching hypothesis concept in four of four paired cases. Retrieval adds a sourced next check. The experiment measures selection and citation validity on those four cases. It leaves generalization and causal ranking open.

## Operational measurements

The benchmark wrote 24,000 text records and ingested **36,031 events/s** on the development Mac. A full-file parse took 264.12 ms median. Reading one newly appended line, parsing it, scoring it and committing it took 1.74 ms median. Six appended events became visible through the running API in 305.62 ms median. The CPU and memory measurements belong to the benchmark process. [Processing measurements](metrics-system.json)

The public HDFS 2K oracle check matched all expected severity, component and message fields and all template-group pairs. Live demo tests picked up 30 of 30 controlled failed or slow requests, with no incidents among 72 baseline requests. Pairwise incident grouping matched the controlled session labels in that workload. One historical search ranked the repeated database incident first, and the six assistant query fixtures passed. These controlled measurements leave mixed concurrent failures, other production workloads, and wider relevance judgement unmeasured. [Operational evaluation](metrics-system.json)

## Limits to discuss in an interview

- Plain-text template extraction depends on known formats and parameter patterns. Multiline stack traces can span multiple stored events. Unknown formats retain evidence with uncertain severity.
- Polling watches one directory level and examines up to 256 matching files per directory. A rotated file that disappears before polling may lose unread bytes. The app stores up to 16 KiB of displayed text per event and skips tailer lines above 32 KiB.
- Multiple applications can emit the same error within the grouping window. Correlation provides a candidate incident timeline and needs human interpretation. Low-volume services need history before some anomalies can be scored.
- The assistant recognizes common log-query and incident-investigation intents. It does not translate arbitrary English into arbitrary SQL. Exact text and service filters are available in Log explorer.
- Incident similarity searches up to 80 recent earlier candidates. The included troubleshooting corpus is small. Citation validation protects provenance, while choosing the most relevant cause and recommendation can still require review.
- The local demonstration and the HDFS benchmark are verified on one Mac. Team deployment, fleet-scale monitoring, and production calibration are outside this implementation.

## Resume bullets

- Built SignalDeck, a local AIOps application with checkpointed log ingestion, incident correlation, and a React investigation dashboard, measuring 36,031 events/s on a 24,000-record local ingestion workload.
- Compared statistical, frequency, Isolation Forest, and logistic regression detectors on LogHub HDFS traces using duplicate-grouped partitions. The validation-selected model achieved 0.990 F1 on 28,123 held-out blocks.
- Built a local troubleshooting assistant with MiniLM and BM25 retrieval, validated Llama evidence selection, and observable read-only tool calls. Hybrid retrieval achieved 0.958 MRR on a 12-query runbook benchmark.

## Design reference

TypeSync informed the emphasis on a demo that exercises the core interaction. Sysly informed the emphasis on native-feeling local workflows and measured runtime details. SignalDeck uses its own interface, identity, and data. [TypeSync project](https://portfolio.darshmahadevia.tech/projects/typesync) · [Sysly project](https://portfolio.darshmahadevia.tech/projects/sysly)
