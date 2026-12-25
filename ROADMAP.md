# SignalDeck progress

| Module | Current evidence |
| --- | --- |
| Local runtime | Python, React, SQLite and free local Ollama on the development Mac. The core workflow also runs with the model unavailable. |
| Ingestion and parsing | Background live files, persistent checkpoints, import and replay, rotation and recovery regressions, plus a 2,000-line parsing oracle and timezone tests. |
| Detection and incidents | Controlled event-level known errors, anomalies and group-pair measures. Independent job-level Hadoop scores expose missed failures. Source-level isolation prevents cross-source merges in the tested cases. Workload-aware adaptive live detector with guarded adaptation, contextual status and outcome interpretation, and rolling/baseline rollback ([evaluation](docs/ADAPTIVE_DETECTION.md)). |
| Offline HDFS | Original and strict feature-grouped splits, four base approaches, a transition ablation and validation-only threshold and model selection. |
| Investigation | Held-out runbook and history ranking, answers checked against exact records, paired citation and cause checks, and bounded tool failure traces. |
| Dashboard | Chrome tests cover live file input, reconnect, import, replay, demo, powered and offline investigations, citation links, status and report export. |
| Open limits | See the original 15 requirements and explicit verification limits in the [reliability report](docs/RELIABILITY.md). |
