# Live rolling detection

The [subsequent independent validation](INDEPENDENT_LIVE_VALIDATION.md) tested the unchanged detector on new applications and found an adaptation defect during a legitimate latency shift.

New live events use the existing detector with an additional rolling contextual rule. The legacy detector still supplies existing detections and remains available by launching SignalDeck with `SIGNALDECK_LIVE_DETECTOR=baseline`. Demo, replay and historical import use their existing detector. No trained model is loaded at runtime, and stored verdicts are not rewritten.

## Retention and warm-up

Each registered source and service has an independent event-time reference. The detector retains up to 181 five-second buckets across a 15-minute horizon. Recent rates use exact event and adverse-signal counts within those buckets. The short window is the current partial bucket. The long window includes the preceding six buckets and the current partial bucket, so it covers 30–35 seconds once enough time has passed. The older reference excludes that recent window. The rate and template features become ready once the older reference contains at least 20 usable observations. Latency needs eight eligible samples and uses a route reference when available. Cold and late events retain legacy handling before any contextual finding is added. Learned candidates abstain during rate warm-up.

Detected anomalous buckets are kept in the recent counts and excluded when they age into the older reference. The duration reference also excludes adverse and detected extreme observations. After a prolonged idle period or outage, the usable older reference can expire and needs to warm up again. At a process restart, the rolling reference starts cold and the existing stored-history detector can still score arrivals. A rolled-back write clears affected rolling state rather than allowing uncommitted observations to enter future baselines.

Each bucket retains at most 16 sampled durations and 32 distinct keys per template, transition, trace-event and trace-signal counter. The runtime keeps at most 128 active source/service histories and evicts the least recently used. A dense stream therefore retains its full rate counts without increasing per-bucket allocations. Very high-cardinality services can lose template, trace and transition detail when those maps fill. Independent duration and rate readiness avoid interpreting this as exact context coverage. The bounded design does not guarantee performance with many more than 128 concurrently active services.

The watcher parses each line once. Runtime contextual scoring consumes that same event inside the write transaction. The experiment uses a post-commit observer on the same parsed records to compare candidates without rewriting verdicts. Only the deployed arm writes additional anomaly verdicts and correlates their incidents.

## Fresh captures and selection

The prior captures and Apache sample were development evidence. Candidate features and thresholds were set before scoring two new captures of the real Node proxy and SQLite CLI workloads. The independently observed outcomes were HTTP status or process exit code. Healthy periods included expected HTTP 404s and slower successful routes. The steady capture ran at approximately 10 log events/s and the dense capture at approximately 20 events/s, with gaps below 235 ms and 136 ms respectively. Both captures used controlled local perturbations and do not establish production error rates.

| Detector | Steady detected / 43 | Steady false positives / 447 | Dense detected / 86 | Dense false positives / 894 |
| --- | ---: | ---: | ---: | ---: |
| Legacy statistical baseline | 0 | 0 | 0 | 0 |
| Rolling contextual rules | 30 | 0 | 76 | 0 |
| Logistic regression | 36 | 91 | 84 | 250 |
| Isolation Forest | 36 | 0 | 82 | 0 |
| Legacy baseline plus gated logistic regression | 36 | 0 | 82 | 0 |
| Deployed union of legacy and rolling contextual rules | 30 | 0 | 76 | 0 |

The deployed detector achieved **69.8% recall and 0.822 F1** in the steady capture and **88.4% recall and 0.938 F1** in the dense capture. Precision was 100% in both sets. In the original uninterrupted capture all candidates and the legacy detector detected 0/43. With time buckets, the new observations warmed in both sources at both rates. The deployed verdicts matched the union of both evaluated rule sets on every replayed event. Promoting the contextual rules preserved existing detections, tied the legacy detector on the existing 389-event development fixture, and reproduced the improvement at both fresh rates. The trained methods that scored higher on fresh captures did not match its grouped development performance. Apache remains an unlabelled reference and cannot supply false-positive rates.

Measured time from the first failing request to the first flagged log was **1.17 s** for the Node outage, **1.45 s** for the SQLite lock and **11.7 ms** for the unavailable SQLite path in the steady capture. The corresponding dense results were **463 ms**, **558 ms** and **11.0 ms**. The legacy detector missed every episode in both captures. These use logged event time and exclude watcher polling and client delivery.

## Processing cost

Five interleaved watch-file ingests per method used the same 980-record dense Node capture and fresh SQLite databases. Each arm verified the number of rows it scored. Training was outside the timed path. Peak RSS includes the shared Python experiment environment and was measured in a separate process per method.

| Detector | Median wall time (ms) | Range (ms) | Median CPU (ms) | Median events/s | Peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Legacy baseline | 80.4 | 79.3–81.4 | 79.2 | 12,192 | 158.11 |
| Contextual rule shadow | 91.2 | 90.4–92.0 | 89.8 | 10,743 | 158.66 |
| Logistic regression shadow | 90.7 | 90.2–93.0 | 89.5 | 10,804 | 158.89 |
| Isolation Forest shadow | 95.4 | 94.1–97.6 | 94.0 | 10,267 | 158.52 |
| Legacy plus gated logistic shadow | 91.3 | 89.7–92.4 | 90.1 | 10,730 | 158.69 |
| Live deployment | 96.1 | 93.1–135.4 | 94.6 | 10,195 | 158.44 |

The live arm includes persisting new anomaly flags and correlating them into incidents. It processed the dense file about 16% more slowly by throughput than the legacy arm. This batch measurement does not represent maximum concurrent source capacity or alert delivery latency.

## Reproduction

Run from the repository root with the development dependencies, Node, and the SQLite CLI. The following captures can run sequentially. Use new output folders for each run. Keep the computer awake to avoid invalidating pacing.

```sh
mkdir -p .local/rolling
caffeinate -is .venv/bin/python -m scripts.collect_live_workloads .local/rolling/steady
caffeinate -is .venv/bin/python -m scripts.collect_live_workloads .local/rolling/dense --interval .1
.venv/bin/python -m scripts.evaluate_online_detection --holdout .local/rolling/steady --repeat .local/rolling/dense --apache .local/online/Apache_2k.log
.venv/bin/python -m pytest -q
```

The Apache path is optional. Its pinned download is in the [prior evaluation](LIVE_DETECTION.md). The [measured results](metrics-rolling-detection.json) include the labelled capture hashes, per-application confusion counts, event-time delays, warm event counts and performance runs.
