# SignalDeck case study

## From file offsets to incident evidence

A local log stream can contain a partial line, then rotate while it is being read. SignalDeck stores the event and checkpoint together in SQLite. This keeps position and evidence consistent after a retry. The tailer reads bounded blocks and tracks file identity and an anchor near the last byte read. Rotation tests exercise a renamed file receiving one final append and a copy-truncated file that has already regrown.

The order demo executes SQLite queries, real credential comparisons, JSON decoding, a dependency queue timeout, and delayed request handling. Tests exercise failure signals across the database, orders service, and gateway. Ground-truth scenario labels are written to a separate file. The monitor processes ordinary operational logs with request IDs. Five failed database requests produced 15 supporting events in one incident.

A first correlation pass grouped the database events but split downstream events because it kept only the first request identifier for a recurring incident. The correlator now indexes each linked request identifier. New downstream observations can follow their request to the same incident, even after more requests have joined.

## Model and evaluation choices

The original HDFS result reproduced at **0.9898 F1**, but 2,121 test blocks shared a pre-hash feature signature with training or validation. The stricter grouping removes that measured overlap. Validation selects the frequency baseline at **0.8053 test F1** on the changed split. The transition ablation compares two logistic regressions on that same strict split. [Offline results](metrics-ml.json)

The live pipeline uses a service baseline inside a registered source. On a controlled 389-event workload it detected all 71 expected statistical anomalies after flagged latency samples were excluded from the baseline. All 18 declared errors were found. The final same-source rules reduced 30 false pairs to zero on the controlled workload. The Hadoop development dataset recorded statistical signals in 8 of 44 fault-injection runs and diagnostic or error evidence helped raise coverage to 31. The independent OpenStack check flagged zero of four fault instances. [Live results](metrics-live.json)

## Evidence-backed investigation

The local model chooses event and runbook IDs. SignalDeck checks membership and prints the original stored quotations or documented check. An early free-text prototype could invent an HTTP status even when it cited a real event. The current design limits that failure mode, while an exact quotation can still point to the wrong cause. The held-out rubric measures evidence support, cause choice and recommendation applicability separately. [Investigation results](metrics-investigation.json)

## Operational evidence

The local benchmark measures 24,000 records in a backlog, a sustained stream with API visibility observations, and recovery across shutdown, a partial write and rename rotation. Browser tests add reconnect and evidence-backed generation through the real local model. [System measurements](metrics-system.json) · [Limitations and requirement status](RELIABILITY.md)

## Resume bullets

- Built SignalDeck, a local AIOps application with checkpointed file ingestion, incident correlation, and a React investigation dashboard. Verified recovery of 6,003 unique events after shutdown, partial write and rotation.
- Compared offline log detectors on a pinned LogHub HDFS shard. Eliminated measured pre-hash feature overlap across partitions and measured 0.805 F1 on 17,202 strictly held-out blocks.
- Built a local troubleshooting assistant with MiniLM, BM25, validated Llama evidence selection and observable bounded tools. Verified 12 of 12 supported held-out queries against stored results.

## Design reference

TypeSync informed the emphasis on a demo that exercises the core interaction. Sysly informed the emphasis on native-feeling local workflows and measured runtime details. SignalDeck uses its own interface, identity, and data. [TypeSync project](https://portfolio.darshmahadevia.tech/projects/typesync) · [Sysly project](https://portfolio.darshmahadevia.tech/projects/sysly)
