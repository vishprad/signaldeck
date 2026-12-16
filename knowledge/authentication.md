Title: Authentication failure
Source: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Status/401

## Rejected credentials
A 401 response indicates that required authentication credentials were absent or invalid. Verify that the expected authentication scheme is being used and check whether the credential has expired. Avoid copying credential values into logs. Correlate repeated failures by time window and service before treating them as a broad outage.
