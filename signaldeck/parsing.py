"""Parse raw log lines (JSON, syslog, HTTP access, plain text) into Events, redact secrets and derive message templates."""
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LEVELS = {
    "TRACE": "DEBUG", "DEBUG": "DEBUG", "INFO": "INFO", "NOTICE": "INFO",
    "WARN": "WARN", "WARNING": "WARN", "ERROR": "ERROR", "ERR": "ERROR",
    "CRITICAL": "CRITICAL", "FATAL": "CRITICAL", "PANIC": "CRITICAL",
}
ERRORS = ("ERROR", "CRITICAL")
LEVEL_PATTERN = "|".join(LEVELS)
ISO = re.compile(
    r"^(?P<time>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d+)?(?:\s?(?:Z|[+-]\d\d:?\d\d))?)\s+(?P<message>.*)$"
)
HDFS = re.compile(
    rf"^(?P<time>\d{{6}} \d{{6}}) (?P<pid>\d+) (?={LEVEL_PATTERN})"
)
LOG4J = re.compile(rf"^(?P<level>{LEVEL_PATTERN})\s+\[[^\]]*\]\s+(?P<service>[\w.$]+):\s*(?P<message>.*)$")
OPENSTACK = re.compile(
    rf"^(?:\S+\.log\S*\s+)?(?P<time>\d{{4}}-\d{{2}}-\d{{2}} \d\d:\d\d:\d\d\.\d+)\s+"
    rf"(?P<pid>\d+)\s+(?P<level>{LEVEL_PATTERN})\s+(?P<service>[\w.]+)\s+(?P<message>\[.*)$"
)
REQUEST_CONTEXT = re.compile(r"^\[(req-[0-9a-f-]{36})(?:\s[^\]]*)?\]\s*", re.I)
HTTP_TIMING = re.compile(r"\bstatus: (\d{3}) len: \d+ time: (\d+(?:\.\d+)?)\b")
SERVICE_LEVEL = re.compile(
    rf"^\[?(?P<level>{LEVEL_PATTERN})\]?\s+(?:(?P<service>[\w.$/@-]+):\s+)?(?P<message>.*)$",
    re.I,
)
SYSLOG = re.compile(
    r"^(?P<time>[A-Z][a-z]{2}\s+\d{1,2}\s+\d\d:\d\d:\d\d)\s+"
    r"\S+\s+(?P<service>[^:\s\[]+)(?:\[\d+\])?:\s*(?P<message>.*)$"
)
APACHE = re.compile(r"^\[(?P<time>[A-Z][a-z]{2} [A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d \d{4})\]\s+"
                    r"\[(?P<level>debug|info|notice|warn|error|crit|alert|emerg)\]\s+(?P<message>.*)$")
# Common/Combined Log Format and Python http.server access lines.
HTTP_ACCESS = re.compile(
    r'^(?P<host>\S+) \S+ \S+ \[(?P<time>\d{1,2}/[A-Z][a-z]{2}/\d{4}[: ]\d\d:\d\d:\d\d(?: [+-]\d{4})?)\] '
    r'"(?P<method>[A-Z]{3,10}) (?P<target>\S+) HTTP/[\d.]+" (?P<status>\d{3}) (?P<size>\d+|-)'
    r'(?: "[^"]*" "[^"]*")?(?: (?P<seconds>\d+\.\d+))?\s*$'
)
# http.server writes a second line for each error response; keep its own timestamp.
HTTP_SERVER_ERROR = re.compile(
    r'^(?P<host>\S+) \S+ \S+ \[(?P<time>\d{1,2}/[A-Z][a-z]{2}/\d{4}[: ]\d\d:\d\d:\d\d(?: [+-]\d{4})?)\] '
    r'code (?P<status>\d{3}), message (?P<message>.*)$'
)
QUERY_TRACE = re.compile(r"[?&](?:trace_id|request_id|correlation_id)=([\w.-]{1,160})")
# Optional structured telemetry kept for contextual interpretation (see docs/TELEMETRY.md).
STRUCTURED_FIELDS = (
    "status", "status_code", "method", "route", "exception", "host", "operation",
    "bytes", "size_bytes", "input_bytes", "output_bytes", "outcome", "success", "exit_code", "returncode",
    "verified", "checksum_ok", "integrity", "version", "expected_version", "content_hash",
    "deployment", "release", "config_version", "expected_status",
)
SECRET = re.compile(
    r'(?i)(\b(?:authorization|api[_-]?key|password|passwd|secret|access[_-]?token|token)'
    r'["\']?\s*[:=]\s*)(?:"[^"]*"|\'[^\']*\'|(?:bearer\s+|basic\s+)?[^\s,;\]}]+)'
)
URL_CREDENTIALS = re.compile(r"(\b[\w+]+://)[^\s/@:]+:[^\s/@]+@")
IDENTIFIER = re.compile(
    r'(?i)\b(trace(?:[._-]?id)?|request[._-]?id|correlation[._-]?id)\s*[=:]\s*([\w.-]+)'
)
PARAMETER = re.compile(
    r"(?P<id>\b(?:blk_-?\d+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b)"
    r"|(?P<ip>\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b)"
    r"|(?P<hex>\b0x[0-9a-f]+\b)"
    r"|(?P<path>(?<!\w)/(?:[\w.@%+=~-]+/){2,}[\w.@%+=~-]+)"
    r"|(?P<number>(?<![\w.])-?\d+(?:\.\d+)?(?![\w.]))",
    re.I,
)
FAMILIES = (
    ("database", re.compile(r"database|sqlite|sqlstate|connection pool|postgres|mysql", re.I)),
    ("authentication", re.compile(r"authenticat|unauthori[sz]ed|invalid credentials|\b401\b", re.I)),
    ("dependency", re.compile(r"upstream|connection refused|connection reset|\b503\b", re.I)),
    ("latency", re.compile(r"latency|slow request|deadline|timed? ?out|\b504\b", re.I)),
    ("exception", re.compile(r"exception|traceback|error(?:[: ]|$)", re.I)),
)


@dataclass(frozen=True)
class Event:
    ts: float
    severity: str
    service: str
    message: str
    raw: str
    template: str
    parameters: dict
    trace: str
    duration: float | None
    family: str
    format: str


def redact(value: str) -> str:
    """Mask secrets such as passwords, tokens and URL credentials."""
    def mask(match):
        quote = match.group()[len(match[1]):len(match[1]) + 1]
        mark = quote if quote in {"'", '"'} else ""
        return f"{match[1]}{mark}[REDACTED]{mark}"

    masked = SECRET.sub(mask, value)
    return URL_CREDENTIALS.sub(r"\1[REDACTED]@", masked)


def timestamp(value: object, fallback: float) -> float:
    try:
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            value = float(value)
            value = value / 1_000 if value > 1e11 else value
            return value if math.isfinite(value) and 0 <= value <= 253402300799 else fallback
        result = datetime.fromisoformat(str(value).replace(",", "."))
        return (result if result.tzinfo else result.replace(tzinfo=UTC)).timestamp()
    except (ValueError, OverflowError, OSError):
        return fallback


def template_for(message: str) -> tuple[str, list[str]]:
    """Lowercase the message and replace IDs, IPs, hex values, paths and numbers with placeholders; returns the template and values."""
    values = []

    def substitute(match):
        values.append(match.group())
        return "<" + match.lastgroup + ">"

    return " ".join(PARAMETER.sub(substitute, message).lower().split())[:480], values[:40]


def syslog_timestamp(value: str, observed: float) -> float:
    zone_name = os.getenv("SIGNALDECK_SYSLOG_TZ")
    zone = ZoneInfo(zone_name) if zone_name else None
    reference = datetime.fromtimestamp(observed, zone).replace(tzinfo=None)
    wall = datetime.strptime(f"2000 {value}", "%Y %b %d %H:%M:%S")
    # A yearless December record received around New Year usually belongs to last year.
    year = reference.year - (wall > reference.replace(year=2000) + timedelta(days=1))
    wall = wall.replace(year=year)
    folds = {
        wall.replace(tzinfo=zone, fold=fold).timestamp() for fold in (0, 1)
    }
    candidates = [ts for ts in folds if datetime.fromtimestamp(ts, zone).replace(tzinfo=None) == wall]
    if not candidates:
        raise ValueError("Nonexistent local syslog time")
    return max((ts for ts in candidates if ts <= observed), default=min(candidates))


def access_timestamp(value: str) -> float:
    if value[-5] in "+-":
        return datetime.strptime(value, "%d/%b/%Y:%H:%M:%S %z").timestamp()
    # http.server writes local wall time without an offset.
    zone_name = os.getenv("SIGNALDECK_SYSLOG_TZ")
    wall = datetime.strptime(re.sub(r"(?<=\d{4}):", " ", value, count=1), "%d/%b/%Y %H:%M:%S")
    return wall.replace(tzinfo=ZoneInfo(zone_name)).timestamp() if zone_name else wall.timestamp()


def parse(raw: str, fallback: float, default_service: str) -> Event:
    """Parse one raw line; `fallback` is the timestamp used when the line carries none."""
    original = raw.strip("\r\n")
    raw = redact(original)[:16_384]
    message, service, severity, fmt, ts = raw, default_service, "UNKNOWN", "text", fallback
    trace, duration = "", None
    parameters = {}
    if raw.lstrip().startswith("{"):
        try:
            data = json.loads(original)
        except (ValueError, RecursionError):
            data = None
            fmt = "malformed JSON"
        if isinstance(data, dict):
            fmt = "JSON"
            ts = timestamp(data.get("timestamp", data.get("time", data.get("ts"))), fallback)
            message = str(data.get("message", data.get("msg", raw)))
            service = str(data.get("service", data.get("logger", data.get("app", service))))
            severity = LEVELS.get(str(data.get("level", data.get("severity"))).upper(), severity)
            trace = next(
                (str(data[key]) for key in ("trace_id", "request_id", "correlation_id") if data.get(key)),
                "",
            )
            value = data.get("duration_ms", data.get("latency_ms"))
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1e9:
                duration = float(value)
            for key in STRUCTURED_FIELDS:
                if isinstance(data.get(key), (str, int, float)):
                    parameters[key] = data[key] if isinstance(data[key], (int, float)) else redact(data[key])[:400]
    if fmt == "text":
        if match := OPENSTACK.match(raw):
            ts = timestamp(match["time"], fallback)
            service, severity, message, fmt = match["service"], LEVELS[match["level"]], match["message"], "OpenStack"
            parameters["pid"] = int(match["pid"])
            if request := REQUEST_CONTEXT.match(message):
                trace = request[1]
            if metrics := HTTP_TIMING.search(message):
                seconds = float(metrics[2])
                if seconds <= 1e6:
                    duration = seconds * 1000
                parameters["status"] = int(metrics[1])
        elif match := ISO.match(raw):
            ts = timestamp(match["time"], fallback)
            message, fmt = match["message"], "timestamped"
            if header := LOG4J.match(message):
                service, severity, message, fmt = header["service"], LEVELS[header["level"]], header["message"], "log4j"
        elif match := HDFS.match(raw):
            try:
                date = datetime.strptime(match["time"], "%y%m%d %H%M%S")
                ts = date.replace(tzinfo=UTC).timestamp()
                message, fmt = raw[match.end():], "HDFS"
                parameters["pid"] = int(match["pid"])
            except ValueError:
                fmt = "malformed HDFS"
        elif match := SYSLOG.match(raw):
            try:
                ts = syslog_timestamp(match["time"], fallback)
                message, service, fmt = match["message"], match["service"], "syslog"
            except (ValueError, OverflowError, OSError):
                fmt = "malformed syslog"
        elif match := HTTP_ACCESS.match(raw):
            try:
                ts = access_timestamp(match["time"])
                status = int(match["status"])
                # Access logs carry no level; derive one from the status and say so.
                severity = "ERROR" if status >= 500 else "INFO"
                message, fmt = raw[match.start("method") - 1:], "HTTP access"
                target = match["target"]
                parameters.update(method=match["method"], route=redact(target.split("?", 1)[0])[:400],
                                  status=status, severity_source="derived", host=match["host"])
                if match["size"] != "-":
                    parameters["bytes"] = int(match["size"])
                if match["seconds"]:
                    duration = float(match["seconds"]) * 1000
                if query := QUERY_TRACE.search(target):
                    trace = query[1]
            except (ValueError, OverflowError, OSError):
                fmt = "malformed HTTP access"
        elif match := HTTP_SERVER_ERROR.match(raw):
            try:
                ts = access_timestamp(match["time"])
                # The matching access line carries the status and route; this line is context only.
                severity, message, fmt = "INFO", f"code {match['status']}, message {match['message']}", "HTTP access"
                parameters.update(error_status=int(match["status"]), severity_source="derived", host=match["host"])
            except (ValueError, OverflowError, OSError):
                fmt = "malformed HTTP access"
        elif match := APACHE.match(raw):
            try:
                ts = datetime.strptime(match["time"], "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC).timestamp()
                severity = LEVELS.get(match["level"].upper(), "CRITICAL")
                message, fmt = match["message"], "Apache error log"
            except ValueError:
                fmt = "malformed Apache time"
        if severity == "UNKNOWN" and (match := SERVICE_LEVEL.match(message)):
            severity = LEVELS[match["level"].upper()]
            service, message = match["service"] or service, match["message"]
            if fmt == "text":
                fmt = "levelled"
    message, service = redact(message), redact(service)[:120]
    if not trace and (match := IDENTIFIER.search(message)):
        trace = match[2]
    normalized, values = template_for(IDENTIFIER.sub(r"\1=<id>", message))
    parameters["values"] = values
    family = troubleshooting_family(message)
    return Event(ts, severity, service, message, raw, normalized, parameters, redact(trace)[:160], duration, family, fmt)


def troubleshooting_family(message: str) -> str:
    return next((name for name, pattern in FAMILIES if pattern.search(message)), "")
