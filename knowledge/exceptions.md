Title: Python exception handling
Source: https://docs.python.org/3/tutorial/errors.html

## Interpreting an exception chain
Identify the exception type, message and application frame where it was raised. A downstream exception can wrap a failure from an earlier operation. Inspect the exception cause and match timestamps and request identifiers to the earliest concrete failure. Reproduce with controlled input and check whether the handler returns the intended response.
