Title: Dependency latency
Source: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status/504

## Slow requests and gateway timeouts
A 504 response means a gateway failed to receive a timely response from an upstream service. An observed slow request can still return a successful status. Compare request durations to the same service's prior baseline, then inspect upstream connection timing, worker queue time and database query duration. Identify the slow step by comparing timestamped events that share a request identifier.
