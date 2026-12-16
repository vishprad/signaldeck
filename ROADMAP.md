# SignalDeck progress

| Module | Verified implementation |
| --- | --- |
| Environment and startup | Apple M4, 16 GiB RAM, Python 3.13, Node 24 and local Ollama. One-command React build and backend launch. |
| Ingestion and parsing | Live file and directory monitoring, historical import, replay, persisted offsets, rotation and copy-truncate tests, partial-line handling, masking and HDFS parsing oracle. |
| Detection and incidents | Operational baselines, known errors, anomaly explanations, request and template grouping, timelines and report export. Controlled demo precision, recall and grouping measured. |
| Benchmark model comparison | Four methods measured with duplicate-grouped train, validation, and held-out HDFS partitions. Error profiles and confusion matrices recorded. |
| Hybrid retrieval and local analysis | Section-aware ingestion, persistent MiniLM vectors, BM25, reciprocal rank fusion, measured reranking, historical similarity, constrained local Llama selection and reference links. |
| Investigation assistant | Read-only log statistics, incident inspection, related context, similarity, documentation, local analysis and actual tool traces. |
| Interface | Overview, log explorer, sources, timeline, assistant and evaluation views. Desktop and mobile browser verification. |
| Portfolio | Reproducible scripts, measured results, data attribution, case study, verified résumé bullets, and recording instructions. |

The [case study](docs/CASE_STUDY.md) records the limits of the controlled and benchmark evidence.
