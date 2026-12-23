# SignalDeck reliability and accuracy

The final pass used the existing application and local Ollama runtime. The previous Hadoop, grouping and investigation cases are development evidence. The OpenStack instance streams and final five explanation fixtures were introduced for this pass. The application resumes from existing checkpoints. The correlation rules apply as new records arrive. Previously saved incident history retains its original event membership.

## Hadoop detection and observability

The archive labels runs by injected fault. Of the **44 fault-injection runs**, **37** contain a matching Hadoop job-history filename marked `SUCCEEDED`. Zero contain a matching filename marked `FAILED` or `KILLED`. Filenames provide outcome evidence and the seven runs with no matching outcome filename remain unresolved. Treating all 44 as failed jobs would score ordinary recovery as a missed failure.

| Job-level signal on the 55 development runs | Previous fault runs flagged | Final fault runs flagged | Final normal runs flagged |
| --- | ---: | ---: | ---: |
| Declared error severity | 19/44 | 19/44 | 2/11 |
| Statistical anomaly | 4/44 | 8/44 | 1/11 |
| Direct operational diagnostic | — | 23/44 | 2/11 |
| Any signal | 19/44 | 31/44 | 3/11 |

Of the original 40 statistical misses, 15 already contained source-declared errors. The new detector adds four statistical flags among those 40. Twenty-seven of the original misses contain at least one current signal. The final 13 signal-free runs include 12 with matching successful-history filenames. Twelve also have nonzero exit messages in untimestamped lines excluded by the adapter, which can describe individual container exits. The original 180,896 timestamped records have no structured request durations. The adapter excluded 212,537 nonempty lines, predominantly stack frames, and the artifact includes counts for direct diagnostics and exit messages among those lines. This preserves a distinction between observations available to the live detector and evidence recovered during archive analysis. Per-job results identify the exact runs in each category. [Live evaluation and per-job evidence](metrics-live.json)

The live detector retains the most recent 96 preceding events per registered source and service, with a 15-minute age limit. It uses a 30-second recent window and requires 20 older samples for a burst comparison. Eight eligible latency samples are needed for timing outliers, so Hadoop's timestamp-only records cannot drive latency detection. The earlier rate rule only scored declared errors, leaving operational symptoms at INFO or WARN outside that branch. The current rules expose specific resource, connection, worker-loss, and timeout messages as diagnostics. A single diagnostic is searchable and keeps its original severity. Repeated diagnostics of the same kind can trigger an anomaly against the earlier rate if there are at least four occurrences and the score reaches three. These are operating rules inside a bounded window. Busy and sparse loggers have different effective history, and the application does not infer the completion status of a Hadoop job from these flags.

The completed-job comparison used a leave-one-campaign-out split across seven cluster-start identifiers. Features include record and container counts, severity and diagnostic rates, and novel transitions calculated inside individual containers. Train folds supply normal references and fitted models. The comparison uses fixed operating rules and the 55 already examined Hadoop jobs. [Hadoop model comparison](metrics-job-models.json)

| Completed-job approach | Fault runs flagged | Normal runs flagged | F1 against injection labels |
| --- | ---: | ---: | ---: |
| Robust job statistics | 5/44 | 0/11 | 0.204 |
| Container transition novelty | 11/44 | 1/11 | 0.393 |
| Supervised logistic regression | 39/44 | 2/11 | 0.918 |
| Unsupervised Isolation Forest fitted on normal jobs | 35/44 | 3/11 | 0.854 |

The fitted models can exploit completed-run length, container counts, and workload differences. Their results justify additional research on labelled sessions and leave live deployment and calibration open. The strict offline HDFS_v1 benchmark is a different task. Its selected frequency baseline reached **0.8053 F1** on 17,202 held-out completed blocks with zero measured pre-hash feature overlap. [HDFS benchmark](metrics-ml.json)

The fresh OpenStack challenge includes 50,494 timestamped records tied to **1,875 instances**, with four independently labelled fault instances. Both the prior and revised live detectors flagged **0/4 fault instances** and **0/1,871 normal instances**. Each fault instance exposed 27 INFO records, with two available duration samples and only HTTP 200 and 204 among parsed statuses. The test scores only UUID-linked events. Other activity in the abnormal file can carry useful context with missing or different identifiers. The results support retaining the current scope of live claims and leave independent real-world event-level recall open. [OpenStack dataset](https://github.com/logpai/loghub/tree/master/OpenStack) · [Recorded evaluation](metrics-live.json)

## Incident correlation

Within a source, an existing request identifier can link different services when the trace itself has an event within 90 seconds. Without a matching trace, recurrence requires the same service and template within five seconds and compatible host and route where both are present. This avoids linking an isolated retry to a later burst solely because the two messages fall under the same error family. Concurrent operations with the same template, resource and no distinguishing trace remain ambiguous.

| Pairwise exercise | Previous merges / splits | Final merges / splits | Unlinked expected events |
| --- | ---: | ---: | ---: |
| Original controlled workload, same source | 30 / 0 | 0 / 0 | 0 |
| Original controlled workload, different sources | 0 / 0 | 0 / 0 | 0 |
| New overlapping-trace, route, gap and identifier-reuse fixture | 33 / 0 | 0 / 0 | 0 |

The fresh grouping fixture uses fourteen labelled events. The existing 389-event workload still yields 71 expected statistical flags and 18 expected source errors, with zero false positives in either class. Pair errors are counted over linked labelled events. Unlinked expected events are reported independently. [Evaluation code](../scripts/evaluate_live.py) · [Pairwise results](metrics-live.json)

## Evidence-first investigation

The earlier shared Llama call received the logs and candidate checks together. Its two additional cause misses chose generic gateway symptoms when the supporting logs had an earlier storage or runtime exception. The current workflow selects and validates event IDs from logs first. If an earlier diagnostic shares the request trace, a later gateway symptom stays visible as an observation and the earlier diagnostic remains eligible as a cause. The documentation stage retrieves guides for the chosen diagnostic and can supply a cited check or abstain. A direct observed diagnostic can support a check when the initiating cause is still uncertain.

| Explanation set | Previous supported cause with RAG / logs only | Final supported cause with RAG / logs only | Final applicable checks with RAG |
| --- | ---: | ---: | ---: |
| Eight existing development cases | 6/8 / 8/8 | 8/8 / 8/8 | 7/8 |
| Five fresh authored cases | — | 5/5 / 5/5 | 4/5 |

The fifth fresh case contains an ambiguous termination. Both variants abstained from naming a cause, and retrieval supplied no check. Across the five cases the paired hypotheses matched exactly, all cited event quotations matched the stored evidence, and there were zero irrelevant checks. The original 16 runbook search questions are now development questions. Hybrid and keywords each achieved 0.9688 MRR, while the optional reranker tied hybrid. Historical retrieval and the 12 supported query cases still use their earlier fixtures. Larger-scale relevance and human-rated causal correctness remain unmeasured. [Investigation artifact](metrics-investigation.json) · [Retrieval comparison](metrics-rag.json)

The assistant trace now verifies log-only evidence selection, document retrieval, and check selection as separate operations. Runbook content enters only the check selection. Read-only SQL, a five-tool admission limit, and request timeouts bound the workflow. Stored citations and user-visible reports retain their ordinary structure.

## Processing efficiency and recovery

| Local measurement | Previous | Final |
| --- | ---: | ---: |
| Direct 24,000-record backlog throughput | 34,348 events/s | 31,215 events/s |
| One-line tail and commit, median | 1.82 ms | 1.59 ms |
| File append to API visibility, median | 309.69 ms | 306.99 ms |
| Paced 6,000-event stream, median / p95 visibility | 196.76 / 321.42 ms | 197.94 / 321.67 ms |
| Paced stream CPU share of one core | 19.0% | 13.3% |
| Benchmark process peak RSS at recovery | 61.9 MiB | 63.9 MiB |
| Unique events after restart, partial append and rotation | 6,003/6,003 | 6,003/6,003 |

Backlog throughput was about 9% lower in the recorded run. These are single-machine measurements affected by local load. The additional scan for operational diagnostics adds work per event. The data do not isolate its share of the difference.

The extended run ingested 30,000 events in 59.61 s with 204.77 ms median and 336.62 ms p95 batch visibility, 23.4% of one CPU core, 63.9 MiB peak benchmark-process RSS, and a 19.25 MiB SQLite footprint. After the recovery sequence, all 30,003 events were present exactly once. CPU and memory exclude Chrome and the separate Ollama runtime. The enabled Chrome run measured 4.20 seconds for the forced reconnect exercise and 1.67 seconds from Ask to a visible sourced check with a warm model. [System artifact](metrics-system.json)

## Current status of the six partial requirements

| Requirement | Status after this pass |
| --- | --- |
| **3. ML-based anomaly detection** | **Partial.** The real-log diagnosis, scoped live rules, development method comparison, and independent challenge are verified. OpenStack missed all four fault instances. Production event-level recall and calibrated thresholds remain unverified. |
| **5. Incident correlation and reconstruction** | **Verified on both labelled grouping workloads.** Zero measured false merges, false splits, or unlinked events in either workload. Natural multi-service incident ground truth remains unavailable. |
| **9. Advanced hybrid RAG** | **Partial.** Document retrieval, fusion, caching, citations, and the recommendation stage are verified. Bundled guides and authored relevance cases bound the evidence. Historical matches remain available through the separate history tool. |
| **10. Local LLM analysis** | **Verified for the tested workflow.** The original and fresh explanation rubrics, local model browser test, cited next checks, and abstention all ran. Broader causal correctness requires independent review. |
| **14. Professional interactive dashboard** | **Strengthened, partial.** The Evaluation view shows diagnostic signals, independent results, Hadoop model comparisons, and fresh explanation counts. The evidence panel supports modal keyboard operation, Escape, and focus restoration. Chrome covers these flows, including mobile layout. Cross-browser and full accessibility certification remain open. |
| **15. Comprehensive evaluation and monitoring** | **Strengthened, partial.** Development and independent artifacts record both detection and correlation errors, paired RAG quality, throughput and latency, sustained recovery, and model-enabled browser timings. Full production workloads and long-duration resource monitoring remain open. |

The nine previously verified requirements retain their recorded scope. These are **1 ingestion**, **2 supported parsing**, **4 offline model comparison**, **6 live monitoring and replay**, **7 demonstration application**, **8 historical similarity fixtures**, **11 supported natural-language queries**, **12 bounded tool execution**, and **13 reporting**. The final browser exercise also covers source ingestion, reconnection, local AI citations, keyboard evidence navigation, and export.

See the [reproduction commands](../README.md) and [data provenance](DATASET.md).
