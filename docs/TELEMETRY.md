# Structured telemetry

SignalDeck reads plain text, but several failures can only be detected when the log carries the right fields. The adaptive live detector uses the fields below whenever a JSON Lines record includes them. Every field is optional. Unknown fields are ignored. String values are redacted and truncated to 400 characters like other parameters.

## Fields

| Field | Example | What the detector does with it |
| --- | --- | --- |
| `route` | `"/encode"` | Separates latency and HTTP status references by route. Numeric and UUID path segments are masked. |
| `method`, `operation` | `"GET"`, `"export"` | Separate references for different operations on the same route. |
| `bytes`, `size_bytes`, `input_bytes`, `output_bytes` | `6200000` | Size band (factor of four). A new size band gets its own latency reference instead of being compared with smaller requests. The first of these fields present is used, in the order shown. |
| `duration_ms`, `latency_ms` | `159.2` | Latency, scored against the reference for the same route, operation and size band. |
| `status`, `status_code` | `404` | 5xx is a failure. 4xx is judged per route: expected where it is common, a signal where the route normally succeeds. |
| `expected_status` | `404` | Declares that this status is the intended result, such as an optional asset. |
| `outcome`, `success` | `"failure"`, `false` | Authoritative result. A failure creates an incident even when the record's level is INFO. |
| `exit_code`, `returncode` | `1` | Nonzero is a failure. Zero is a success. |
| `verified`, `checksum_ok`, `integrity` | `false` | `false` is a failure. `true` marks an independently verified success. |
| `version`, `expected_version`, `content_hash` | `"7"`, `"8"` | A served version that differs from the expected one is a failure. This is the only way stale-but-200 content becomes visible. |
| `deployment`, `release`, `config_version` | `"2026.12.3"` | Change marker. When the value changes, a latency shift that follows on the same workload can become the new reference once it is stable and free of failures. |
| `trace_id`, `request_id`, `correlation_id` | `"req-81"` | Groups records of one operation into one incident. |

## Examples

A worker that validates archives:

```json
{"timestamp": 1790000000.1, "service": "archive-check", "request_id": "job-91", "level": "INFO",
 "message": "archive checked", "route": "/verify", "duration_ms": 3.1, "exit_code": 1}
```

A server that knows which build it should serve:

```json
{"timestamp": 1790000000.2, "service": "assets", "request_id": "r-12", "level": "INFO",
 "route": "/release", "status": 200, "version": "7", "expected_version": "8", "duration_ms": 2.4}
```

A release that is expected to change performance:

```json
{"timestamp": 1790000300.0, "service": "encoder", "level": "INFO", "message": "encode finished",
 "route": "/encode", "bytes": 8203, "duration_ms": 41.0, "release": "2026.12.3"}
```

## Native access logs

Common and Combined Log Format lines, and Python `http.server` access lines, are parsed without configuration. Method, route, status and response bytes are extracted. A trailing request time in seconds becomes the duration. A `request_id`, `trace_id` or `correlation_id` query parameter becomes the trace. These lines have no declared level, so the level is derived from the status (5xx is ERROR) and recorded as `severity_source: "derived"`. Python `http.server` writes local time without an offset. Set `SIGNALDECK_SYSLOG_TZ` if the server runs in a different timezone from SignalDeck.

See [Observability limits](OBSERVABILITY_LIMITS.md) for what cannot be detected without these fields.
