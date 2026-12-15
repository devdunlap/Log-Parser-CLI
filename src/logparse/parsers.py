"""One parser function per input format.

Conventions (from the spec):
- Regexes are compiled once, at module level, with named groups.
- A parser never raises on a bad line: the line becomes a Reject with a
  reason, and parsing continues.
- Multi-line stack traces belong to the entry above them: continuation
  lines are appended to that entry's message, not parsed as new entries.
- Timestamps are normalized to ISO 8601 in the record.

"""

import json
import re
from collections.abc import Iterable
from datetime import datetime, timedelta

from .records import LogRecord, ParseOutcome, Reject

LOGBACK_PATTERN = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d{1,6})?)\s+"
    r"(?P<level>[A-Z]+)\s+\[(?P<thread>[^\]]+)\]\s+"
    r"(?:\[(?P<mdc_before>[^\]]*)\]\s+)?"
    r"(?P<logger>\S+)\s+"
    r"(?:\[(?P<mdc_after>[^\]]*)\]\s+)?"
    r"-\s*(?:\[(?P<mdc_message>(?=[^\]]*(?<![A-Za-z0-9_])"
    r"(?:traceId|trace_id|correlationId|correlation_id)=[^\s,\]])[^\]]*)\]\s*)?"
    r"(?P<message>.*)$"
)

SYSLOG_PATTERN = re.compile(
    r"^(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"(?P<day>\d{1,2})\s+(?P<time>\d{2}:\d{2}:\d{2})\s+"
    r"(?P<host>\S+)\s+"
    r"(?P<process>[^\s:\[]+)(?:\[(?P<pid>\d+)\])?:\s*"
    r"(?P<message>.*)$"
)

APACHE_PATTERN = re.compile(
    r'^(?P<host>\S+)\s+\S+\s+\S+\s+'
    r'\[(?P<day>\d{2})/(?P<month>[A-Za-z]{3})/(?P<year>\d{4}):'
    r'(?P<time>\d{2}:\d{2}:\d{2}) (?P<zone>[+-]\d{4})\]\s+'
    r'"(?P<request>(?:[^"\\]|\\.)*)"\s+'
    r'(?P<status>\d{3})\s+(?P<bytes>\d+|-)\s+'
    r'(?:"(?P<referrer>(?:[^"\\]|\\.)*)"|-)\s+'
    r'"(?P<user_agent>(?:[^"\\]|\\.)*)"$'
)

_MONTHS = {
    name: number
    for number, name in enumerate(
        "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1
    )
}

# Clock-skew tolerance before a "future" syslog timestamp is assumed to
# belong to the previous year.
_FUTURE_TOLERANCE = timedelta(days=1)

def _outcome(
    records: list[LogRecord], rejects: list[Reject], total: int
) -> ParseOutcome:
    return ParseOutcome(records=records, rejects=rejects, total_lines=total)


def parse_logback(lines: Iterable[str]) -> ParseOutcome:
    """Parse Logback/Java-style lines.

    Lines that start with whitespace, or that do not match the entry
    pattern but follow a parsed entry, are continuation lines (stack
    traces) and are appended to the previous record's message.
    A non-matching line with no previous record is a Reject.
    """
    records: list[LogRecord] = []
    rejects: list[Reject] = []
    current: LogRecord | None = None
    total = 0

    for total, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        match = LOGBACK_PATTERN.match(line)
        if match is None:
            if current is None:
                rejects.append(Reject(total, line, "Not a Logback entry"))
            else:
                current.message += "\n" + line
            continue

        timestamp = match["timestamp"].replace(",", ".")
        try:
            datetime.fromisoformat(timestamp)
        except ValueError:
            rejects.append(Reject(total, line, "Invalid Logback timestamp"))
            current = None
            continue

        extra = {"thread": match["thread"]}
        for group in (match["mdc_before"], match["mdc_after"], match["mdc_message"]):
            if group:
                for item in group.replace(",", " ").split():
                    key, separator, value = item.partition("=")
                    if separator and value and key in (
                        "traceId", "trace_id", "correlationId", "correlation_id"
                    ):
                        extra[key] = value

        current = LogRecord(
            timestamp=timestamp.replace(" ", "T", 1),
            level=match["level"],
            source=match["logger"],
            message=match["message"],
            extra=extra,
        )
        records.append(current)

    return _outcome(records, rejects, total)


def _syslog_timestamp(match: re.Match[str], year: int, now: datetime | None) -> str:
    month = _MONTHS[match["month"]]
    day = int(match["day"])
    hour, minute, second = (int(part) for part in match["time"].split(":"))
    stamp = datetime(year, month, day, hour, minute, second)
    if now is not None and stamp > now + _FUTURE_TOLERANCE:
        # A Dec 31 line read on Jan 1 cannot be from the future.
        stamp = datetime(year - 1, month, day, hour, minute, second)
    return stamp.isoformat()


def parse_syslog(
    lines: Iterable[str], *, year: int, now: datetime | None = None
) -> ParseOutcome:
    """Parse syslog-style lines. Syslog carries no year: `year` is
    supplied by the caller (the CLI passes the current year). Spacing
    varies (single-digit days are space-padded).

    Classic syslog has no severity, so every record's level is UNKNOWN.
    If `now` is given, a line dated more than a day after `now` is
    placed in the previous year, which fixes Dec 31 lines read on Jan 1.
    Lines that do not match, or carry an impossible date, are Rejects.
    """
    records: list[LogRecord] = []
    rejects: list[Reject] = []
    total = 0

    for total, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        match = SYSLOG_PATTERN.match(line)
        if match is None:
            rejects.append(Reject(total, line, "Not a syslog entry"))
            continue

        try:
            timestamp = _syslog_timestamp(match, year, now)
        except ValueError:
            rejects.append(Reject(total, line, "Invalid syslog timestamp"))
            continue

        pid = match["pid"]
        records.append(
            LogRecord(
                timestamp=timestamp,
                level="UNKNOWN",
                source=f"{match['host']}/{match['process']}",
                message=match["message"],
                extra={
                    "host": match["host"],
                    "process": match["process"],
                    "pid": int(pid) if pid else None,
                },
            )
        )

    return _outcome(records, rejects, total)


def parse_apache(lines: Iterable[str]) -> ParseOutcome:
    """Parse Apache combined access-log lines. Missing bytes or
    referrer appear as "-" and must be kept as None, not crash.
    Quoted fields (request, user-agent) can contain spaces."""
    records: list[LogRecord] = []
    rejects: list[Reject] = []
    total = 0

    for total, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        match = APACHE_PATTERN.match(line)
        if match is None:
            rejects.append(Reject(total, line, "Not an Apache combined entry"))
            continue

        try:
            month = _MONTHS[match["month"]]
            timestamp = datetime.strptime(
                f"{match['day']}/{month:02d}/{match['year']}:"
                f"{match['time']} {match['zone']}",
                "%d/%m/%Y:%H:%M:%S %z",
            ).isoformat()
        except (KeyError, ValueError):
            rejects.append(Reject(total, line, "Invalid Apache timestamp"))
            continue

        try:
            size = None if match["bytes"] == "-" else int(match["bytes"])
        except ValueError:
            rejects.append(Reject(total, line, "Invalid Apache byte count"))
            continue

        status = int(match["status"])
        referrer = match["referrer"]
        records.append(
            LogRecord(
                timestamp=timestamp,
                level=f"{status // 100}xx",
                source=match["host"],
                message=match["request"],
                extra={
                    "status": status,
                    "bytes": size,
                    "referrer": None if referrer in (None, "-") else referrer,
                    "user_agent": match["user_agent"],
                },
            )
        )

    return _outcome(records, rejects, total)


def parse_json_lines(lines: Iterable[str]) -> ParseOutcome:
    """Parse one JSON object per line, rejecting malformed or invalid records."""
    records: list[LogRecord] = []
    rejects: list[Reject] = []
    total = 0
    fields = ("timestamp", "level", "source", "message")

    def reject_constant(value: str) -> None:
        raise ValueError(f"Invalid JSON constant: {value}")

    for total, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        try:
            data = json.loads(line, parse_constant=reject_constant)
        except (ValueError, RecursionError) as exc:
            rejects.append(Reject(total, line, f"Invalid JSON: {exc}"))
            continue

        if not isinstance(data, dict):
            rejects.append(Reject(total, line, "Expected a JSON object"))
            continue

        invalid = [
            field for field in fields
            if not isinstance(data.get(field), str)
            or (field != "message" and not data[field].strip())
        ]
        if invalid:
            rejects.append(
                Reject(total, line, f"Missing or invalid fields: {', '.join(invalid)}")
            )
            continue

        timestamp = data["timestamp"]
        try:
            datetime.fromisoformat(timestamp)
        except ValueError:
            rejects.append(Reject(total, line, "Invalid JSON timestamp"))
            continue

        records.append(
            LogRecord(
                timestamp=timestamp.replace(" ", "T", 1),
                level=data["level"],
                source=data["source"],
                message=data["message"],
                extra={key: value for key, value in data.items() if key not in fields},
            )
        )

    return _outcome(records, rejects, total)


PARSERS = {
    "logback": parse_logback,
    "syslog": parse_syslog,
    "apache": parse_apache,
    "json": parse_json_lines,
}
