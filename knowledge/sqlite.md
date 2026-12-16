Title: SQLite connection triage
Source: https://docs.python.org/3/library/sqlite3.html

## Opening a database file
A SQLite OperationalError during connect can indicate an inaccessible database file, an absent parent directory, or an invalid file location. Check the configured absolute database path, prerequisite directory and filesystem permissions from the same account that runs the service. With a SQLite URI using mode=ro, the target database must already exist.

## Lock contention
A SQLite busy or locked error usually indicates transaction contention. Check for a transaction that holds a write lock for too long. Measure the duration of write transactions and confirm how the connection timeout is configured before adjusting retry behavior.
