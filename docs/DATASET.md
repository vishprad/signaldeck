# HDFS anomaly benchmark

LogHub HDFS_v1 records a Hadoop distributed filesystem workload. The public block-level derivative concatenates a block's complete event sequence and exposes one normal or anomaly label per block. Its development shard is about 21 MB. The fetch script pins the source revision and checks SHA-256. The source is available for academic or research use subject to attribution. This repository references the dataset and does not redistribute log records. [LogHub license and data archive](https://zenodo.org/records/8196385) · [Block-level derivative and transformation](https://huggingface.co/datasets/shawhin/HDFS_v1_blocks)

Cite Jieming Zhu et al., *Loghub: A Large Collection of System Log Datasets for AI-driven Log Analytics*, ISSRE 2023, and Wei Xu et al., *Detecting Large-Scale System Problems by Mining Console Logs*, SOSP 2009. [LogHub citations](https://github.com/logpai/loghub/tree/master/HDFS)

The benchmark uses an independent 60/20/20 hash partition by normalized run-collapsed event sequence. A block stays intact. Identical and consecutive-repeat variants share a partition. Group sizes vary, so the block counts need not follow those ratios. The derivative omits original timestamps, which prevents a chronological split or comparison of time-dependent deployment behavior. Distinct groups can still share subsets of templates and could reflect the same underlying fleet condition. Inspect actual partition sizes and class prevalence in the generated metrics.

Vocabulary and models fit on training rows. The Isolation Forest uses training rows labelled normal. Logistic regression uses both training classes. The validation F1 chooses thresholds and selects the model family. The held-out partition is scored once per run.

This benchmark classifies completed HDFS block traces. The running monitor uses a service-level baseline that can score live events before a complete trace is available. HDFS metrics do not estimate its live performance.

## Parsing oracle

The fetch script also downloads the official LogHub HDFS 2K sample and its structured CSV at a pinned Git commit. The system evaluation aligns the raw lines with the oracle, checks component, severity and message, and measures template grouping by event pairs. Two lines form a predicted pair when their normalized template IDs match. Precision and recall compare those pairs with the oracle's EventId groups. The sample covers one log format. [HDFS 2K files and citations](https://github.com/logpai/loghub/tree/dd61d0952749ee7963bde24220d1be5ede023033/HDFS)
