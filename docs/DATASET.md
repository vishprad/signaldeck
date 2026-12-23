# HDFS anomaly benchmark

LogHub HDFS_v1 records a Hadoop distributed filesystem workload. The public block-level derivative concatenates a block's complete event sequence and exposes one normal or anomaly label per block. Its development shard is about 21 MB. The fetch script pins the source revision and checks SHA-256. The source is available for academic or research use subject to attribution. This repository references the dataset and does not redistribute log records. [LogHub license and data archive](https://zenodo.org/records/8196385) · [Block-level derivative and transformation](https://huggingface.co/datasets/shawhin/HDFS_v1_blocks)

Cite Jieming Zhu et al., *Loghub: A Large Collection of System Log Datasets for AI-driven Log Analytics*, ISSRE 2023, and Wei Xu et al., *Detecting Large-Scale System Problems by Mining Console Logs*, SOSP 2009. [LogHub citations](https://github.com/logpai/loghub/tree/master/HDFS)

The original split uses a deterministic 60/20/20 bucket assignment by normalized run-collapsed sequence. The stricter experiment joins those groups whenever two blocks have identical pre-hash event counts and severity counts. Joining via the coarser signature also protects the transition ablation, which removes transition counts and transition novelty. Connected groups stay together. A few groups contain many blocks, so the actual split is uneven. The current result measures generalization to those groups and cannot isolate the causal effect of removing leakage from the effect of changing which workloads are held out.

Vocabulary, feature scaling and estimators fit on training rows. The Isolation Forest uses training rows labelled normal. The script chooses thresholds and the winner on validation before scoring any test results. Both versions of logistic regression use the same strict split for the ablation. The artifact reports cross-partition signatures, affected test blocks, class counts, false positives and missed anomalies. The derivative omits original timestamps, so the evaluation cannot establish temporal generalization.

This experiment classifies complete HDFS block traces. Independent live evaluation uses the incremental pipeline and separate case labels.

## Parsing oracle

The fetch script also downloads the official LogHub HDFS 2K sample and its structured CSV at a pinned Git commit. The system evaluation aligns the raw lines with the oracle, checks component, severity and message, and measures template grouping by event pairs. Two lines form a predicted pair when their normalized template IDs match. Precision and recall compare those pairs with the oracle's EventId groups. The sample covers one log format. [HDFS 2K files and citations](https://github.com/logpai/loghub/tree/dd61d0952749ee7963bde24220d1be5ede023033/HDFS)

## Live workloads and labels

The controlled stream labels known errors, statistical anomalies and target incident groups separately. It exercises ordinary request traffic, a sustained slowdown, expected retries, an error burst and two independent sources with colliding request IDs. Labels are maintained outside the detector. The benchmark drives live HTTP source registration and the background file reader.

The research [Hadoop application archive](https://github.com/logpai/loghub/blob/dd61d0952749ee7963bde24220d1be5ede023033/Hadoop/README.md) provides independent normal and injected-fault labels for WordCount and PageRank application runs. The evaluation reads the timestamp, logger, source severity and message from log headers, sorts the records within each job, and feeds label-free JSON through the normal live tailer. Each job has its own registered source. Stack trace continuation lines and unrecognized headers are excluded. The score unit is a job with at least one signal. Job labels cannot establish which individual lines were anomalous or which incident they should join.

The [LogHub BGL sample](https://github.com/logpai/loghub/blob/dd61d0952749ee7963bde24220d1be5ede023033/BGL/README.md) contains externally tagged alerts and non-alerts from a real Blue Gene/L system. The evaluator reports both raw ingestion and an adapter that retains the native timestamp, service, severity and message while removing the alert tag. An external alert tag is distinct from a severity label or an event-level latency judgement. These are bounded public workloads. None establishes fleet-wide accuracy.


## Independent OpenStack check

The pinned OpenStack archive contains normal streams and a file from a fault-injection run. The evaluator includes timestamped records associated with an instance through an explicit instance field or server route. Normal streams supply negative instances. Only UUIDs from the separately provided anomaly label file supply positive instances. The adapter extracts WSGI timing and status where present. It excludes unlinked events and unlabelled instances in the abnormal file. The live rules were frozen before scoring this archive. [LogHub OpenStack data and labels](https://github.com/logpai/loghub/tree/master/OpenStack) · [Archive](https://zenodo.org/records/8196385)
