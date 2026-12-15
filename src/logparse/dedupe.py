"""Duplicate detection for parsed records.

The problem this exists for: a misconfigured logger (the classic case is
a missing additivity="false" in a logback config) writes every error
twice, and the duplicates inflate alert counts. Dedupe makes the
duplication visible and countable instead of hidden.

Contract:
- A duplicate is a record with the same (timestamp, level, message) as
  an earlier record. The first occurrence is kept; later ones are
  duplicates.
- dedupe_records returns the kept records and a report of how many
  duplicates were found, grouped by the duplicated message.
- Nothing is silently dropped: the report is part of the output.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from .output import write_jsonl
from .records import LogRecord


@dataclass
class DedupeReport:
    total_in: int
    kept: int
    duplicates: int
    by_message: dict[str, int] = field(default_factory=dict)


def dedupe_records(records: list[LogRecord]) -> tuple[list[LogRecord], DedupeReport]:
    """Split records into (kept, report). See module docstring."""
    seen: set[tuple[str | None, str, str]] = set()
    kept: list[LogRecord] = []
    by_message: dict[str, int] = {}

    for record in records:
        key = (record.timestamp, record.level, record.message)
        if key in seen:
            by_message[record.message] = by_message.get(record.message, 0) + 1
            continue
        seen.add(key)
        kept.append(record)

    return kept, DedupeReport(
        total_in=len(records),
        kept=len(kept),
        duplicates=len(records) - len(kept),
        by_message=by_message,
    )


def dedupe_file(in_path: str, out_path: str) -> DedupeReport:
    """Read JSONL records from in_path, write the kept records to
    out_path, and return the report for the CLI to print."""
    records: list[LogRecord] = []
    input_path = Path(in_path)

    with input_path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON on line {line_number} in {input_path}: {exc.msg}"
                ) from exc

            if not isinstance(data, dict):
                raise ValueError(
                    f"Expected a JSON object on line {line_number} in {input_path}"
                )

            try:
                records.append(LogRecord(**data))
            except TypeError as exc:
                raise ValueError(
                    f"Invalid log record on line {line_number} in {input_path}: {exc}"
                ) from exc

    kept, report = dedupe_records(records)
    write_jsonl(kept, out_path)
    return report
