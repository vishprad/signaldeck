# Live anomaly detection evaluation

This is the archived count-limited experiment. Its captures were used as development evidence for the [rolling detector evaluation](ROLLING_DETECTION.md). The current evaluation command uses the rolling implementation and writes a separate results file.

This pass compares the active detector with causal candidates. The application accepts native Hadoop-style log4j, OpenStack and classic Apache error headers. Experimental features and trained models run in the evaluation harness. The active statistical detector remains the default.

## Active detector and candidate features

The active path parses each event, queries or caches the 96 most recent preceding records for the same registered source and service, and limits that history to 15 minutes. It scores durations using a robust median and median absolute deviation. Error and diagnostic bursts use a 30-second window and require at least 20 older records. Single declared errors, diagnostics and unknown levels remain separate findings. At high event rates, 96 records may cover less than 30 seconds. At low rates, a 15-minute window may never collect the required history. Most Hadoop records carry no per-operation duration, and a 30-second per-service burst can dilute a request-specific problem among unrelated operations.

The candidate uses up to 256 earlier arrivals per service and still expires features after 15 minutes. It measures short and long signal rates, traffic volume, robust latency with a per-route reference when supported, normalized template novelty, conditional transition frequency, and short-lived trace history. It recognizes structured HTTP 5xx as an operational signal and treats 4xx separately. The candidate removes request prefixes and masks task identifiers and variable route segments. Raw identifiers select the context of prior observations and never enter the model as literal features. Windows exclude later timestamps, and equal-time events are ordered by arrival. The harness constructs context separately for each watched file. Current-event fields are available as soon as the event is ingested. Job outcomes, future log entries, final event counts, fault-injection flags and http client labels are unavailable to prediction.

The comparison includes the active detector, contextual statistical rules with sequence support, standardized class-weighted logistic regression, Isolation Forest trained on normal development observations, and a union of the baseline and supervised flags gated on warm history and a current adverse signal. The logistic cutoff is 0.65. The forest cutoff is the first percentile of normal development training scores for the fitted forest. The same thresholds were used on the fresh workloads. Grouped development folds leave out an entire fixture profile. The prior Hadoop job models are development evidence about completed jobs and were excluded from this real-time comparison.

## Adapter investigation

- **Hadoop.** Forty-four runs were labelled by injected fault, 37 have a matching `SUCCEEDED` history filename, and none have a matching `FAILED` or `KILLED` filename. The other seven lack an outcome in these filenames. Previously 13 injected runs had no selected signal. Among the excluded lines, 12 of those 13 have a nonzero process exit, all code 137. The same code appears in 11 of 11 normal runs. Standalone lines contain useful evidence such as connection timeouts and no route to host across 8 injected and 2 normal runs. Those lines supply diagnostic context. The exit code alone does not discriminate an injection or prove terminal application failure.
- **OpenStack.** The old instance adapter discarded 275 WARN lines from the abnormal file. Four describe a mismatch between database and hypervisor instance counts. There were also 41 power-state mismatches in the two nominally normal files. None of the 275 WARN lines directly mentions an independently labelled UUID or can be linked to a labelled instance through a unique same-request instance seen in the preceding 30 seconds. The earlier UUID-only result of 0/4 reflects the available attributable evidence and the detector's limits. The parser now preserves the logger, declared severity, existing request context and logged HTTP timing. It does not synthesize an instance or severity for unrelated and unstructured lines.

The per-run evidence and file-level counts are in [the adapter audit](metrics-live-adapters.json). Dataset references are [LogHub Hadoop](https://github.com/logpai/loghub/tree/master/Hadoop) and [LogHub OpenStack](https://github.com/logpai/loghub/tree/master/OpenStack).

## Fresh evaluation

Candidate code and thresholds were fixed before inspecting the fresh captures. The labelled holdout runs two actual applications on loopback or temporary storage. A Node HTTP proxy issues real upstream requests and experiences an upstream process listener outage. Independent HTTP client responses define failures. Ordinary 404s and slower successful routes are included. A worker executes real writes with the SQLite CLI while a separate connection briefly holds an exclusive writer reservation or a configured database path becomes unavailable. Process exit codes supply the independent outcome. Each workload runs 245 requests. The write commands, client results and injection schedule are collected separately from detector inputs.

These are real observed failures under controlled local perturbations. The labels support request-level precision, recall, F1 and false-positive rate against client-visible failures. They do not establish production anomaly labels. Detection delay is measured from the request's wall-clock start to the first matching flagged log timestamp, and for each failure episode from its first failed operation. It excludes collector polling and notification time. Ordinary HTTP requests independently exceeding the client SLO are recorded separately.

The fresh Apache holdout is a public, unlabelled HTTP server error-log capture. It tests parsing, throughput and alert burden on unfamiliar real logs. Alert fractions on Apache cannot be reported as false-positive rates. The watcher processed 1,999 complete records and retained the unterminated final line pending further input. [LogHub Apache dataset](https://github.com/logpai/loghub/tree/master/Apache)

## Results and detector selection

| Method | Development F1 | First capture precision | First capture recall | First capture F1 | First capture false-positive rate | Repeat recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Active statistical detector | 1.000 | 100% | 7.0% (3/43) | 0.130 | 0% | 0/43 |
| Contextual statistical rules | 1.000 | 100% | 81.4% (35/43) | 0.897 | 0% | 0/43 |
| Logistic regression | 0.000 | 37.7% | 60.5% (26/43) | 0.464 | 9.6% | 0/43 |
| Isolation Forest | 0.000 | 100% | 88.4% (38/43) | 0.938 | 0% | 0/43 |
| Baseline plus gated logistic regression | 0.993 | 100% | 60.5% (26/43) | 0.754 | 0% | 0/43 |

Development is event-level on 389 authored events, including 71 labelled anomalies. Each capture column pools request outcomes from two workloads. Each contains 43 real client-visible failures and 447 successful or expected-404 operations. All five methods raised zero flags in the repeat. Their repeat precision and latency are undefined, F1 is zero, and the measured false-positive rate is zero. The first-capture numbers are retained as sensitivity evidence. They are unsuitable for the main conclusion because the workload had scheduling gaps of up to 103 seconds and took 438 seconds. The uninterrupted repeat took 48.8 seconds and the largest request gap was 235 ms.

### Why the gain disappeared

Each request emits two records. The planned rate is ten records per second, so the active history can cover roughly 9.6 seconds and the candidate history about 25.6 seconds. Both rate paths then lack observations older than the 30-second exclusion window. The candidate warmed up on 430 Node and 428 SQLite events in the interrupted capture and zero events in either steady workload. In the interrupted capture its direct alerting came from signal-rate and latency features. No alert depended solely on the sequence branch. The 256-record candidate shifts the starvation point and leaves the rate dependence in place. Fixing it requires a separate older time reference, for example fixed-duration buckets with rate counts and a bounded duration sample, before a new independent validation round.

The only development-qualified candidate was the contextual rule. In the interrupted capture it flagged the Node outage after 4.06 seconds and the two SQLite episodes after 3.85 seconds and 10.8 ms. The baseline missed the Node episode and reached the SQLite episodes after 3.85 and 37.5 seconds. These are log-event timing measurements under the documented scheduling gaps. The uninterrupted run produced no onset delays because all three episodes were missed. Isolation Forest raised 30 flags on unfamiliar Apache logs and all other arms raised zero. The Apache sample has no labels for judging those flags.

**Keep the existing detector.** The repeat invalidated the apparent accuracy gain. The more expensive candidates offer no established benefit under sustained traffic. The native parsing changes are useful independently of model selection. No new model is loaded by the application.

### Processing cost

| Method | Median wall time (ms) | Wall time range (ms) | Median CPU time (ms) | Peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: |
| Active statistical detector | 176.4 | 173.3–180.3 | 173.7 | 159.1 |
| Contextual statistical rules | 358.0 | 357.0–394.3 | 355.9 | 161.0 |
| Logistic regression | 357.2 | 355.5–362.5 | 354.7 | 161.0 |
| Isolation Forest | 361.2 | 360.3–368.8 | 358.4 | 161.1 |
| Baseline plus gated logistic regression | 357.8 | 354.7–360.0 | 355.3 | 160.8 |

These figures cover the complete 1,999-record Apache sample. A separate profiling pass attributed most added work to reparsing and recomputing history-based features. Similar CPU and wall times and similar candidate timings indicate a shared feature cost. Model fitting was outside the timed region. [Full measurements and capture checksums](metrics-online-detection.json)

## Reproducing the comparison

Run from the repository root with the development requirements and the system `node` and `sqlite3` binaries. Capture into a new directory if repeating collection. Keep the machine awake during capture. The `caffeinate` command below is specific to macOS. Client and event latencies vary between captures. The raw capture digests are verified before scoring. The public sample URL pins the source revision. Its SHA-256 is recorded in the result.

```sh
mkdir -p .local/online
curl -fLsS https://raw.githubusercontent.com/logpai/loghub/dd61d0952749ee7963bde24220d1be5ede023033/Apache/Apache_2k.log -o .local/online/Apache_2k.log
.venv/bin/python -m scripts.audit_live_adapters
.venv/bin/python -m scripts.collect_live_workloads .local/online/fresh
caffeinate -i -s .venv/bin/python -m scripts.collect_live_workloads .local/online/fresh-repeat
.venv/bin/python -m scripts.evaluate_online_detection --holdout .local/online/fresh --repeat .local/online/fresh-repeat --apache .local/online/Apache_2k.log
```

The timed runs use the real watch-file reader and SQLite ingestion. Each shadow run additionally parses and scores the same captured file separately and uses batched model inference. Every arm runs five times with rotated order, a fresh store per run, verified record counts and recorded CPU and wall time. Peak RSS is measured in a separate process per method and includes the Python evaluation environment. This benchmark measures shadow evaluation cost. The cost of an integrated production path and alert delivery latency remains unmeasured. The runs used a ten-core Apple Mac with macOS 26.7.3, Python 3.13.5, scikit-learn 1.8.0, Node 24.18.0 and SQLite CLI 3.51.0.
