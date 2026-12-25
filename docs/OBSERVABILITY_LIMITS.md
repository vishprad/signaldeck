# Observability limits

SignalDeck detects failures only from what the logs record. Some failures leave no evidence in the records it receives. SignalDeck reports nothing for those failures rather than guessing. The Sources page lists which detection inputs each live source carries in its recent records. A crossed-out input means failures that depend on it cannot be detected for that source.

| Failure | Why logs alone miss it | What makes it detectable |
| --- | --- | --- |
| Wrong or stale content served with a success status | The access record shows 200 and a normal size. Only a client that checks the bytes can tell. The [independent validation](INDEPENDENT_LIVE_VALIDATION.md) missed 46 of 46 such requests, and so does the adaptive detector. | Log `version` with `expected_version`, `content_hash`, or `verified=false` from an integrity check. |
| A process that exits nonzero without logging it | The exit code is recorded by the caller. The monitored stream may show nothing unusual. | Log `exit_code` or `outcome` from the wrapper that runs the process. |
| A required resource returning 404 on a route with no history | A 404 is judged against the route's own history. Without at least eight earlier responses on that route, an expected miss and a missing required file look the same. | Declare `expected_status` for optional resources, or let the route accumulate history. |
| A slowdown on a workload that has never been seen | A new route, operation or size band is not compared with a different workload. It builds its own reference first, so a regression that starts at the same moment as a new workload is learned as that workload's normal. | Log a `release` or `deployment` marker and watch for failures after it, or accept baselines manually. |
| A performance change shorter than the alert threshold | A latency increase below six robust deviations of the trusted reference is not flagged, and it is also not learned. | Lower thresholds are not configurable in this version. |
| Failures that produce no log line | Nothing reaches the detector. Silence is not interpreted as an outage, because idle periods are normal for many sources. | External health checks that write their results to a watched file. |
| Failures that occur after a process restart and before warm-up | Rolling and adaptive references are held in memory and start cold after a restart. Declared errors and structured failures are still detected. Rate and latency rules need about 30 seconds of history. | Persisted references are not implemented in this version. |

The adaptive detector also never adapts a sustained shift on the same workload because it persists. It adapts only after a change marker followed by a stable, failure-free regime, or after a person selects **Accept as new baseline** on a latency incident. Each acceptance is recorded in the `baseline_events` table with time, source, service and detector. See [Adaptive detection](ADAPTIVE_DETECTION.md) for the measurements.
