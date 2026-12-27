"""Shared test helpers."""
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def wait_for(predicate, timeout=5):
    """Poll until `predicate` returns a truthy value, or fail after `timeout` seconds."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.08)
    raise AssertionError("Condition did not become true")
