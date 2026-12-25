# Independent validation of live detection

> The defects found here are addressed by the adaptive detector, now the default. This validation is its development evidence. See [Adaptive detection](ADAPTIVE_DETECTION.md) for the comparison and the separate fresh holdout.

This validation used the active rolling contextual detector, with hashes of the parser, ingestion, detector, store and app unchanged throughout capture and scoring. It used a fresh SQLite store and the actual background watcher. The previous Node and SQLite experiments supplied no labels or samples for this run. No detector, model or frontend changes were made during validation.

## Held-out workloads and ground truth

| Workload | Independent outcomes | Changes exercised |
| --- | --- | --- |
| CPython native HTTP static file server | A separate client checked HTTP status and expected response bytes | Missing required artifact, stale bytes served with 200, expected optional 404s, and a healthy traffic-rate increase |
| System gzip archive validator | The archive process's return codes recorded separately from the monitored stream | CRC mismatch burst, truncated file burst logged as WARN, and isolated missing archive |
| zlib artifact encoder | Decode and compare output with input | Abrupt increase in valid artifact size on the same route, a new healthy route, and a return to small artifacts |

The three capture jobs ran concurrently on loopback or temporary files for about 125 seconds each. Each operation had an identifier used to match independently recorded outcomes to stored events. The evaluation counts request- or task-level detections. An anomaly requires an anomaly verdict, and an incident detection requires a linked incident event. A single declared error can produce an incident without an anomaly. A separate observer polled newly persisted incident links every 50 ms. Latency is measured from the first failed operation in each episode to the observer's first matching incident link. This includes waiting for evidence and the live watcher's polling delay. It excludes UI refresh and analysis generation.

A separate replay repeats the real encoder's measured successful operations on a synthetic, chronological timeline to cover more than the 15-minute reference horizon. It evaluates retention and adaptation under a persistent new workload regime. It is accelerated replay, with neither production timing nor additional independent failure labels. Throughput uses the active watch-file and SQLite path with five fresh stores. Each trial checks persisted record counts and records wall and CPU time.

## Results

| Failure episode | Failed operations | Anomaly flags | Incident-linked operations | First visible incident |
| --- | ---: | ---: | ---: | ---: |
| Required HTTP artifact missing | 45 | 0 | 0 | No incident |
| Wrong HTTP artifact served with 200 | 46 | 0 | 0 | No incident |
| gzip CRC failure burst | 38 | 35 | 38 | 352 ms |
| gzip truncated streams logged as WARN | 37 | 0 | 0 | No incident |
| Isolated missing gzip archive | 1 | 0 | 1 | 117 ms |

Across **2,718 labelled operations**, anomaly recall was **21.0%** (35/167), precision was **15.5%**, and F1 was **0.178**. Incident-linked recall was **23.4%** (39/167), precision was **17.0%**, and F1 was **0.196**. The detector identified **two of five failure episodes**. Both operation-level false-positive rates were **7.5%** (191/2,551). Those 191 flagged healthy operations belonged to one incident. The watcher persisted all 2,845 log lines and there were zero unattributed anomaly or incident links.

### Missed failures

- **Absent HTTP artifact.** The raw access records contained a 404, but the production parser consumed them as unstructured `text`. The 45 failed operations were all classified as uncertain. Expected optional 404s looked similar at the status level and correctly produced no alerts. A route-level expectation would be needed to treat required artifact 404s differently from expected misses.
- **Wrong artifact.** The response status and native log both showed 200. The client caught the wrong content by checking bytes. All 46 operations lacked a logged integrity or version result, so native access text supplied no usable anomaly evidence.
- **gzip truncation.** The worker emitted `unexpected end of file` as WARN. The scorer recorded one unusual finding and 36 normal findings. The independently recorded nonzero exit code never entered detector inputs. The text was outside the operational diagnostic patterns used by the rolling rule.
- **Declared gzip errors.** The rule flagged 35 of the 38 CRC failures as anomalies. The first three CRC errors and the isolated missing archive were linked through the declared-error path. This accounts for all four extra incident-linked failures.

### Legitimate changes

The native HTTP source handled 384 healthy requests during its planned traffic increase without a flag. The encoder handled 183 initial small artifacts, 83 requests on the new route, and 86 returned small artifacts without a flag. The abrupt same-route size increase moved median encode time from **0.24 ms to 159 ms**. Every one of the 191 successful operations in this 44-second phase was flagged, including all 64 in the final third. The legacy latency reason accounted for 89 and the rolling rule for 102.

On accelerated replay, the active detector flagged all **3,600** successful large encodes during the first **900 seconds** of the new regime. It flagged **zero of the next 840**. With legacy-only scoring on the identical replay, 89 operations were flagged in the first 30 seconds and none thereafter. The rolling rule quarantines detected buckets and excludes their extreme duration samples. In this workload, that kept the earlier faster reference active and withheld evidence of the new traffic regime until the old reference expired.

### Throughput

| Watch-file workload | Records per run | Median records/s | Range | Median wall time | Median CPU time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Three live capture files | 2,845 | 16,227 | 15,419–16,374 | 175 ms | 172 ms |
| Longer, alert-heavy encoder replay | 4,800 | 4,210 | 3,791–4,267 | 1,140 ms | 1,132 ms |

These benchmarks measure file catch-up with SQLite writes and incident correlation, using five runs per workload. They do not establish sustained ingest capacity with hundreds of sources. The two detected onset latencies and false-positive rates are observations from controlled local applications. The replay checks retention and adaptation rather than production incidence rates.

## Actionable findings

The priority detector defect is the failure to adapt to a legitimate sustained latency shift. Evaluate a guarded reference transition that can use explicit deployment or workload-change metadata and stable, independently verified successes. Keep a genuine sustained slowdown as a negative control for adaptation so the detector cannot learn a real regression away. Verify time to recovery and missed incidents before changing the active rule.

The other misses are mainly evidence and ingestion gaps. Add structured process outcomes for validation workers and parse native HTTP status with route-level expectations. A separate integrity or version check is required to distinguish a stale successful response. These results do not justify a new trained model.

## Reproduction

Run from the repository root with the development requirements and the system `gzip` binary. Use a fresh capture directory and keep the machine awake during the 130-second run.

```sh
caffeinate -is .venv/bin/python -m scripts.validate_live_detector .local/independent-validation/holdout
.venv/bin/python -m scripts.validate_live_detector .local/independent-validation/holdout --score
.venv/bin/python -m pytest -q
```

The scorer verifies the detector and data digests before running. The original capture uses Python 3.13.5, Apple gzip 479.0.0.700.1 and zlib 1.2.12. Absolute durations and throughput depend on the machine and concurrent load. [Full metrics and capture checksums](metrics-independent-live.json)
