"""Demo order-processing traffic with injectable failure scenarios, and replay of historical imports."""
import hmac
import json
import sqlite3
import time
from collections import deque
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Lock
from typing import Any
from uuid import uuid4

SCENARIOS = {
    "database": "Database connection failure", "latency": "Elevated response latency",
    "authentication": "Authentication failures", "exception": "Application exceptions",
    "interruption": "Service interruption", "recovery": "Normal traffic and recovery",
}


class Demo:
    """Generates demo traffic into a JSONL file that is tailed like any live source."""
    def __init__(self, store, directory: Path):
        self.store = store
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.active = False
        self.session = ""
        self.scenario = ""
        self.remaining = 0
        self.next_tick = 0.0
        self.tick_count = 0
        self.path: Path | None = None
        self.source_id = None
        with store.connect(write=True) as db:
            db.execute("UPDATE sources SET active=0,state='stopped' WHERE mode='demo' AND active=1")

    def snapshot(self) -> dict[str, Any]:
        return {"active": self.active, "session": self.session, "scenario": self.scenario,
                "requests_remaining": self.remaining, "scenarios": SCENARIOS}

    def control(self, action: str, scenario: str = "") -> dict[str, Any]:
        """Start, stop, reset or trigger a failure scenario; raises ValueError when not allowed."""
        with self.lock:
            if (action == "start" and not self.active) or action == "reset":
                self.start()
            elif action == "stop":
                self.stop()
            elif action == "trigger":
                if not self.active:
                    raise ValueError("Start the demo first.")
                if scenario not in SCENARIOS:
                    raise ValueError("Unknown scenario.")
                self.scenario, self.remaining = scenario, (1 if scenario == "recovery" else 5)
            return self.snapshot()

    def stop(self) -> None:
        from .ingestion import tail

        if self.active and self.source_id:
            sources = self.store.rows("SELECT * FROM sources WHERE id=?", (self.source_id,))
            if sources and self.path is not None and self.path.is_file():
                tail(self.store, sources[0], self.path)
            self.store.update_source(self.source_id, active=0, state="stopped")
        self.active = False
        self.remaining = 0
        self.scenario = ""

    def start(self):
        if self.active:
            self.stop()
        self.session = uuid4().hex
        self.path = self.directory / f"{self.session}.jsonl"
        self.path.touch(mode=0o600, exist_ok=False)
        source = self.store.source(self.path, "demo", "Order processing demo", self.session)
        self.source_id = source["id"]
        self.active, self.scenario, self.remaining = True, "", 0
        self.tick_count, self.next_tick = 0, 0.0
        with closing(sqlite3.connect(self.directory / "orders.sqlite3")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, total INTEGER)")
            db.execute("INSERT OR IGNORE INTO orders VALUES(1, 1250)")

    def tick(self):
        """Emit one demo request if one is due; called by the background worker."""
        with self.lock:
            if not self.active or time.monotonic() < self.next_tick:
                return
            self.next_tick = time.monotonic() + 0.42
            warming_for_latency = self.scenario == "latency" and self.tick_count < 8
            scenario = self.scenario if self.remaining and not warming_for_latency else ""
            if not warming_for_latency:
                self.remaining = max(0, self.remaining - 1)
                if not self.remaining:
                    self.scenario = ""
            self.tick_count += 1
            records, trace, result = self.request(scenario)
            assert self.path is not None  # set by start() whenever the demo is active
            with self.path.open("a", encoding="utf-8") as log:
                log.writelines(json.dumps(row) + "\n" for row in records)
            with (self.directory / f"{self.session}.truth").open("a", encoding="utf-8") as truth:
                truth.write(json.dumps({"trace_id": trace, "scenario": scenario or "normal", "status": result}) + "\n")

    def request(self, scenario):
        records = []
        trace = uuid4().hex

        def emit(service, level, message, **fields):
            records.append({"timestamp": datetime.now(UTC).isoformat(), "level": level,
                            "service": service, "message": message, "trace_id": trace, **fields})

        started = time.perf_counter()
        status = 200
        emit("gateway", "INFO", "Accepted order lookup", method="GET", route="/orders/:id")
        try:
            token = b"wrong-demo-value" if scenario == "authentication" else b"local-demo-value"
            if not hmac.compare_digest(token, b"local-demo-value"):
                raise PermissionError("Authentication rejected invalid credentials")
            try:
                path = self.directory / ("unavailable.sqlite" if scenario == "database" else "orders.sqlite3")
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    order = db.execute("SELECT total FROM orders WHERE id=?", (1,)).fetchone()
            except sqlite3.OperationalError as error:
                emit("orders-db", "ERROR", f"SQLite database connection failed: {error}", exception=type(error).__name__)
                raise
            worker_responses: Queue[Any] = Queue(maxsize=1)
            if scenario != "interruption":
                worker_responses.put_nowait(order)
            try:
                order = worker_responses.get(timeout=0.025)
            except Empty as error:
                raise ConnectionError("Upstream order worker is unavailable") from error
            if scenario == "exception":
                order = json.loads("{")
            time.sleep(0.33 if scenario == "latency" else 0.006 + (self.tick_count % 6) / 1_000)
            emit("orders", "INFO", "Order lookup completed", status=200)
        except PermissionError as error:
            status = 401
            emit("identity", "ERROR", str(error), status=status)
        except (sqlite3.OperationalError, ConnectionError) as error:
            status = 503
            message = str(error) if isinstance(error, ConnectionError) else "Database unavailable during order lookup"
            emit("orders", "ERROR", message, status=status)
        except json.JSONDecodeError as error:
            status = 500
            emit("orders", "ERROR", f"JSONDecodeError while decoding order payload: {error.msg}", status=status)
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        if scenario == "recovery":
            emit("orders", "INFO", "Recovery probe completed", status=status)
        message = "Slow request completed" if elapsed > 250 else "Order request completed"
        severity = "ERROR" if status >= 500 else "WARN" if status == 401 or elapsed > 250 else "INFO"
        if status >= 500:
            message = "Order request upstream failure" if scenario == "interruption" else "Order request failed"
        emit("gateway", severity, message, status=status, duration_ms=elapsed)
        return records, trace, status


class Replay:
    """Replays a historical import at a chosen speed, preserving recorded event times."""
    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.items: deque[dict[str, Any]] = deque()
        self.source: dict[str, Any] | None = None
        self.speed = 10
        self.total = 0
        self.clock = 0.0

    def snapshot(self) -> dict[str, Any]:
        return {"active": bool(self.items), "remaining": len(self.items), "total": self.total,
                "speed": self.speed}

    def start(self, source_id: int, speed: int) -> dict[str, Any]:
        """Begin replaying an import; raises ValueError for unknown, empty or oversized imports."""
        with self.lock:
            if self.items:
                raise ValueError("A replay is already running.")
            rows = self.store.rows(
                "SELECT e.* FROM events e JOIN sources s ON s.id=e.source "
                "WHERE e.source=? AND s.mode='historical' ORDER BY e.ts,e.id LIMIT 5001",
                (source_id,),
            )
            if not rows:
                raise ValueError("Select an imported log with events.")
            if len(rows) > 5000:
                raise ValueError("Replay supports up to 5,000 events per import.")
            session = uuid4().hex
            self.source = self.store.source(f"replay:{session}", "replay", "Historical replay", session)
            self.items = deque(rows)
            self.total, self.speed, self.clock = len(rows), speed, time.monotonic()
            return self.snapshot()

    def tick(self):
        """Ingest the replay events that are due; called by the background worker."""
        from .parsing import Event

        with self.lock:
            if not self.items:
                return
            now = time.monotonic()
            batch = min(200, len(self.items), int((now - self.clock) * self.speed))
            if not batch:
                return
            self.clock += batch / self.speed
            assert self.source is not None  # set by start() together with items
            items = []
            for row in list(self.items)[:batch]:
                items.append((f'replay:{self.source["session"]}:{row["id"]}', Event(
                    row["ts"], row["severity"], row["service"], row["message"], row["raw"],
                    row["template"], json.loads(row["parameters"]), row["trace"], row["duration"],
                    row["family"], row["format"],
                )))
            self.store.ingest(self.source, items)
            for _ in range(batch):
                self.items.popleft()
            if not self.items:
                self.store.update_source(self.source["id"], active=0, state="completed")
