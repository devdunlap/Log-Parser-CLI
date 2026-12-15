"""Dedupe tests."""

import json

import pytest

from logparse.dedupe import dedupe_file, dedupe_records
from logparse.output import write_jsonl
from logparse.records import LogRecord


def rec(message: str, ts: str = "2026-11-21T14:02:11.403", level: str = "ERROR"):
    return LogRecord(timestamp=ts, level=level, source="com.example.App", message=message)


def test_exact_duplicates_flagged_and_counted():
    first = rec("boom")
    same_event_from_other_appender = LogRecord(
        timestamp=first.timestamp,
        level=first.level,
        source="other.appender",
        message=first.message,
    )
    kept, report = dedupe_records(
        [first, same_event_from_other_appender, rec("other")]
    )
    assert len(kept) == 2
    assert report.duplicates == 1
    assert report.by_message["boom"] == 1


def test_same_message_different_timestamp_is_not_a_duplicate():
    kept, report = dedupe_records(
        [rec("boom", ts="2026-11-21T14:02:11.403"), rec("boom", ts="2026-11-21T14:05:00.000")]
    )
    assert len(kept) == 2
    assert report.duplicates == 0


def test_same_timestamp_and_message_with_different_level_is_not_duplicate():
    kept, report = dedupe_records(
        [rec("boom", level="ERROR"), rec("boom", level="WARN")]
    )
    assert len(kept) == 2
    assert report.duplicates == 0


def test_no_duplicates_keeps_everything():
    kept, report = dedupe_records([rec("a"), rec("b")])
    assert len(kept) == 2
    assert report.total_in == 2
    assert report.kept == 2
    assert report.duplicates == 0
    assert report.by_message == {}


def test_dedupe_file_writes_kept_records_and_returns_report(tmp_path):
    first = rec("boom")
    same_event_from_other_appender = LogRecord(
        timestamp=first.timestamp,
        level=first.level,
        source="other.appender",
        message=first.message,
    )
    input_path = tmp_path / "input.jsonl"
    output_path = tmp_path / "clean.jsonl"
    write_jsonl(
        [first, same_event_from_other_appender, rec("other")],
        input_path,
    )

    report = dedupe_file(str(input_path), str(output_path))

    assert report.total_in == 3
    assert report.kept == 2
    assert report.duplicates == 1
    assert report.by_message == {"boom": 1}
    records = [
        json.loads(line)
        for line in output_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [record["message"] for record in records] == ["boom", "other"]
    assert records[0]["source"] == "com.example.App"


def test_dedupe_file_reports_malformed_json_line(tmp_path):
    input_path = tmp_path / "input.jsonl"
    output_path = tmp_path / "clean.jsonl"
    write_jsonl([rec("valid")], input_path)
    with input_path.open("a", encoding="utf-8") as file:
        file.write("{broken}\n")

    with pytest.raises(ValueError, match="Invalid JSON on line 2"):
        dedupe_file(str(input_path), str(output_path))

    assert not output_path.exists()
