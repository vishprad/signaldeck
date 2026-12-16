Title: Service availability
Source: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status/503

## Upstream unavailable
A 503 response reports that a service is temporarily unable to handle requests. Inspect dependency health, worker readiness, saturation, and recent restarts. Match the downstream response to the earliest upstream error using the request identifier. Respect Retry-After when present and avoid retry bursts during overload.
