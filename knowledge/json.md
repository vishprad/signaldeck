Title: JSON decoding failures
Source: https://docs.python.org/3/library/json.html#json.JSONDecodeError

## Malformed response payload
JSONDecodeError reports that input could not be parsed as JSON. Check the content type and a safely redacted excerpt of the input at the logged error position. An empty body or truncated document may indicate an interrupted transfer. Validate the payload boundary and error handling before attempting to retry.
