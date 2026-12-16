Title: Application logging
Source: https://docs.python.org/3/howto/logging.html

## Trace an operation across services
A useful log record carries an event timestamp, severity, source and contextual metadata. Preserve the request identifier across service boundaries. Investigate a sudden increase in errors by comparing relevant services and examining representative original records before deciding whether messages share a cause.
