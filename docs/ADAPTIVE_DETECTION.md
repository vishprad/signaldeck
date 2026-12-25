# Adaptive live detection

The [independent validation](INDEPENDENT_LIVE_VALIDATION.md) found concrete defects in the rolling detector. A legitimate artifact-size step produced 191 false positives. In accelerated replay the rolling detector flagged 3,600 healthy operations and then went silent only because its old reference expired. Required-artifact 404s were invisible because native access lines parsed as plain text. Truncated archives logged as WARN were treated as normal. The adaptive detector addresses those defects. It is now the default for live sources. The rolling and legacy detectors are unchanged and remain available:

```bash
SIGNALDECK_LIVE_DETECTOR=rolling ./run.sh
```

## What changed

- **Workload-aware references.** Each route, operation and factor-of-four size band keeps its own latency reference. A new size, route or operation warms its own reference instead of being scored against another workload. Those first events are labelled `workload shift`, which is informational and does not create an incident.
- **Guarded adaptation.** A sustained shift on the *same* workload is never learned because it persists. It can become the new reference only after a change marker (`release`, `deployment` or `config_version` changes), followed by 30 seconds of stable behaviour with no failures in the service, or after a person selects **Accept as new baseline** on the incident. Acceptances are recorded in `baseline_events`.
- **No silent normalization.** Only clearly normal samples (below 3 robust deviations) enter a reference. A degraded workload stays flagged down to that level and keeps its last trusted reference past the 15-minute horizon.
- **Contextual outcomes.** Structured outcomes, exit codes, integrity and version fields override the level. 5xx is a failure. 4xx is judged against the route's own history, so optional 404s stay quiet while a route that normally succeeds raises a signal. Integrity warnings such as `unexpected end of file` and locked resources count as failures. Retry notices do not.
- **Native access logs and telemetry.** Common/Combined Log Format and Python `http.server` lines are parsed. Optional JSON fields are documented in [Structured telemetry](TELEMETRY.md). Failures that logs cannot reveal are listed in [Observability limits](OBSERVABILITY_LIMITS.md) and are not claimed.

## Development evidence

All numbers in this section come from data used during development. Reproduce them with `python -m scripts.evaluate_adaptive_detection` ([full metrics](metrics-adaptive-detection.json)). Each arm re-ingests the same files through the store in event-time order. Detection delays use log event time and exclude watcher polling.

### Independent-validation capture

The capture was regenerated with the unchanged validation script on 25 December 2026. Scored with the unchanged rolling detector, it reproduced the published result exactly: 35 of 167 anomalies, 191 false positives, and 2 of 5 episodes.

| Arm | Incident-linked failures | False positives / 2,551 healthy | Precision | F1 | Episodes found |
| --- | ---: | ---: | ---: | ---: | ---: |
| Legacy baseline | 39 / 167 (23.4%) | 89 | 30.5% | 0.264 | 2 / 5 |
| Rolling (previous default) | 39 / 167 (23.4%) | 191 | 17.0% | 0.196 | 2 / 5 |
| **Adaptive** | **118 / 167 (70.7%)** | **0** | **100%** | **0.828** | **4 / 5** |

Per episode, the adaptive detector found 42 of 45 required-artifact 404s in one incident, 38 of 38 CRC failures, 37 of 37 truncated-stream warnings and the isolated missing archive. It raised nothing during the size step, the new route, the return to small artifacts, the optional 404s or the traffic increase. The 46 stale-content responses are still missed. They returned 200 and logged no version or integrity result ([why](OBSERVABILITY_LIMITS.md)).

### Labelled scenarios

These are synthetic event-time streams that cover horizons longer than a live run (`scripts/adaptive_scenarios.py`).

| Scenario | Rolling: flagged | Adaptive: flagged | Adaptive incidents |
| --- | ---: | ---: | ---: |
| Size step, 8 KB → 6 MB (healthy) | 1,204 false of 1,926 | 0 false | 0 |
| New route (healthy) | 0 false | 0 false | 0 |
| New operation on same route (healthy) | 481 false of 965 | 0 false | 0 |
| Traffic doubling (healthy) | 0 false | 0 false | 0 |
| Release marker, then slower healthy path | 286 false of 1,687 | 0 false | 0 |
| Prolonged normal traffic, 30 min with retries and optional 404s | 0 false of 7,218 | 0 false | 0 |
| Same-workload slowdown, no marker, 20 min | 773 / 4,799 | 4,794 / 4,799 | 1 |
| Slower after a release, with errors | 359 / 1,198 | 1,194 / 1,198 | 2 |
| 503 burst logged at INFO | 39 / 42 | 39 / 42 | 1 |
| Required 404 burst beside optional 404s | 0 / 41 | 38 / 41 | 1 |
| CRC ERROR burst | 37 / 37 | 37 / 37 | 1 |
| Truncated-stream WARN burst | 0 / 36 | 33 / 36 | 1 |
| Nonzero exit codes at INFO | 0 / 11 | 11 / 11 | 1 |
| Isolated single failure | 1 / 1 | 1 / 1 | 1 |
| Stale content with `version`/`expected_version` | 0 / 20 | 20 / 20 | 1 |
| Stale content without telemetry | 0 / 21 | 0 / 21 | 0 |

**Adaptation time.** A new size band, route or operation is labelled `workload shift` for its first 8 events, then scored normally. A release-marked shift is labelled `workload shift` for 125 events (31 s at 4 events/s) and then adopted. A same-workload slowdown without a marker is never adopted. Burst detection needs about three failures in the recent window. That is why 3 operations at the onset of rate-detected bursts are missed. First detection followed the first failure by 0 ms for declared, structured and integrity failures, 0.42–0.72 s for status and warning bursts, and 1.26 s for the sustained slowdown.

### Accelerated replay past the reference horizon

Measured encoder records were replayed at 4 events/s on a 20-minute timeline.

| Replay | Phase | Rolling anomalies | Adaptive anomalies |
| --- | --- | ---: | ---: |
| Legitimate size step | Large, 0–900 s | 3,600 / 3,600 | 0 / 3,600 (8 `workload shift`) |
| Legitimate size step | Large, 900–1,110 s | 0 / 840 | 0 / 840 |
| Same-workload slowdown (control) | Slow, 0–900 s | 3,600 / 3,600 | 3,600 / 3,600 |
| Same-workload slowdown (control) | Slow, 900–1,110 s | **29 / 840** | **840 / 840** |

The rolling detector stops flagging the genuine slowdown once its older reference expires. The adaptive detector keeps the trusted reference while the workload stays degraded.

### No regression on earlier evidence

- **Rolling-detection captures**, regenerated with `collect_live_workloads` (Node proxy and SQLite CLI). In the steady capture, adaptive and rolling each detected 15/18 Node and 22/25 SQLite failures. In the dense capture they each detected 33/36 and 47/50. Neither raised a false positive.
- **Controlled 389-event fixture and 14-event grouping fixture** (`evaluate_live.py`). Both detectors matched exactly: 71/71 anomalies, 18/18 declared errors, zero false positives, zero incorrect merges or splits.
- **Rollback.** On 46 inputs, `rolling` and `baseline` on the new code produced the same verdicts and incident links as the original commit. The only difference was 3,188 HTTP access and `http.server` error lines changing from `uncertain` to `normal`, because the parser can now read them. `tests/frozen_detectors.json` pins `live_features.py` and `detection.py`.

### Processing cost

Each arm ran five times over the three capture files plus the 30-minute normal stream (10,063 records), with fresh stores and one process per arm.

| Arm | Events/s | Per event | Median wall | Median CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Legacy baseline | 19,290 | 0.052 ms | 522 ms | 511 ms | 68.3 MiB |
| Rolling | 11,381 | 0.088 ms | 884 ms | 874 ms | 69.0 MiB |
| Adaptive | 13,201 | 0.076 ms | 762 ms | 751 ms | 68.9 MiB |

After the 30-minute stream, the adaptive state for that service held 437 samples. State is bounded by 32 workload keys and 64 routes per service, 64 samples per key, and 128 active services.

### Promotion

The adaptive detector became the default only after every development check passed. It lost no recall and raised no extra false positives on the rolling captures. It improved recall and false-positive rate on the independent capture, raised no false positives on legitimate changes, kept regressions flagged through their final third and after the reference horizon, and stayed within 20% of rolling throughput.

## Fresh holdout

`scripts/validate_fresh_holdout.py` was written before scoring, with new applications and failure types. Collection ran once against the frozen detector (commit `654c025`), and scoring ran once ([metrics](metrics-fresh-holdout.json)). An earlier collection was taken against `78d529b`. A development scenario then exposed a bug in adaptation timing, so that collection was set aside unscored and never inspected. No detector change was made after the holdout was scored.

| Workload | Phase | Failed / total | Baseline | Rolling | Adaptive |
| --- | --- | ---: | ---: | ---: | ---: |
| tar backup | Dataset grows 6× (legitimate) | 0 / 63 | 0 false | 0 false | 0 false |
| tar backup | Read-only destination, exit code logged | 10 / 10 | 0 | 0 | **10** |
| tar backup | Compression level 9, no marker | 44 / 44 | 0 | 0 | 0 |
| asset server | Required manifest missing (404) | 19 / 62 | 0 | 0 | **16** |
| asset server | Backing store 500s | 38 / 62 | 38 | 38 | 38 |
| asset server | Larger manifest bodies (legitimate) | 0 / 150 | 0 false | 0 false | 0 false |
| SQLite backup | Write lock held | 24 / 24 | 24 | 24 | 24 |
| SQLite backup | Release 2 adds an index build (legitimate) | 0 / 200 | 0 false | 0 false | 0 false |

Overall, the adaptive detector flagged **88 of 135** labelled failures (65.2%) and the other arms flagged 62 (45.9%). All three arms raised zero false positives across 1,766 healthy operations.

**Defect in the holdout's ground truth.** The compression-level phase was labelled a regression in advance. It did not slow the job: median duration was 28.6 ms in both the healthy and level-9 phases. All 44 "misses" are therefore labels for a slowdown that did not occur, not detector misses. Excluding that phase, adaptive flagged 88 of 91 failures (96.7%) and the other arms 62 of 91 (68.1%). The raw figure above stays the reported result. A future holdout needs a regression that is verified to change duration.

**Limits of the holdout.** The legitimate changes in this holdout were milder than the size step in the independent validation. The rolling detector also raised no false positives on them, so the holdout does not by itself show the adaptation benefit. Its new evidence is for structured exit codes and route-aware 404s. The three missed manifest 404s are onset events before the burst rule has three signals. Both captures are controlled local applications and do not establish production error rates.

## Change after the holdout

A live preview after the holdout exposed a defect that the evaluation harness had masked. Python `http.server` writes a second line for each error response (`code 404, message File not found`). The parser did not recognize it, so in live operation that line took the current wall-clock time. The access lines that follow carry whole-second timestamps up to a second earlier, so the adaptive detector skipped them as late events. Re-created with live-like timing, the frozen detector found **0 of 38** burst 404s. The harness had given unparsed lines the previous record's time, which hid the problem.

The fix parses those error lines with their own timestamp and treats records up to 2 seconds out of order as concurrent. With the fix, the same stream yields 34 of 38. The harness now stamps unparsed lines slightly after the previous record, as a live watcher would, and `test_live_access_log_404_burst_survives_precise_fallback_times` covers the case. All development results above are unchanged by the fix. The **fresh-holdout figures describe the frozen detector (`654c025`)**, not this fix, which has only development evidence. A new holdout is needed to evaluate it independently.

## Known limits

- A regression that starts at the same moment as a new workload key is learned as that workload's normal.
- A release-marked shift with no failures is adopted after 30 seconds, even if it is an unwanted slowdown. It is labelled `workload shift` with the marker in the reason, so it stays visible.
- References are kept in memory and start cold after a restart. A reference is never discarded while the workload is degraded. After a long idle period, an unannounced legitimate change is flagged until it is accepted.
- See [Observability limits](OBSERVABILITY_LIMITS.md) for failures that need additional telemetry.
