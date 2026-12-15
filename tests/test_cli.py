"""End-to-end CLI tests."""

import csv
import json

import pytest

from logparse.cli import main


def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    assert "parse" in capsys.readouterr().out


def test_parse_syslog_sample_end_to_end(tmp_path, capsys):
    out = tmp_path / "parsed.jsonl"
    rejects = tmp_path / "rejects.txt"
    rc = main(
        [
            "parse", "samples/syslog.log", "--format", "syslog",
            "--out", str(out), "--rejects", str(rejects),
        ]
    )
    assert rc == 0
    assert "lines in: 17  parsed: 16  rejected: 1" in capsys.readouterr().out

    records = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 16
    padded_day = next(r for r in records if r["timestamp"].endswith("-11-03T09:15:00"))
    assert padded_day["source"] == "workstation/kernel"
    assert padded_day["extra"]["pid"] is None

    (reject_line,) = rejects.read_text(encoding="utf-8").splitlines()
    assert reject_line.startswith("line 12:")


def test_parse_logback_sample_end_to_end(tmp_path):
    out = tmp_path / "parsed.jsonl"
    rc = main(["parse", "samples/app.log", "--format", "logback", "--out", str(out)])
    assert rc == 0
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 5  # the sample's real entries, stack trace attached


def test_parse_apache_sample_end_to_end(tmp_path, capsys):
    out = tmp_path / "parsed.csv"
    rejects = tmp_path / "rejects.txt"
    rc = main(
        [
            "parse", "samples/access.log", "--format", "apache",
            "--out", str(out), "--rejects", str(rejects),
        ]
    )
    assert rc == 0
    assert "lines in: 18  parsed: 17  rejected: 1" in capsys.readouterr().out
    with out.open(encoding="utf-8", newline="") as fh:
        records = list(csv.DictReader(fh))
    assert len(records) == 17
    assert any(r["status"] == "404" for r in records)
    assert any(r["status"] == "500" for r in records)
    missing = next(r for r in records if r["bytes"] == "" and r["referrer"] == "")
    assert missing["user_agent"]
    (reject_line,) = rejects.read_text(encoding="utf-8").splitlines()
    assert reject_line.startswith("line 18:")


def test_dedupe_command_reports_duplicates_and_writes_kept_jsonl(tmp_path, capsys):
    source = tmp_path / "parsed.jsonl"
    clean = tmp_path / "clean.jsonl"
    timestamp = "2026-12-15T09:02:11.403"
    records = [
        {
            "timestamp": timestamp,
            "level": "ERROR",
            "source": "com.example.App",
            "message": "gift card balance lookup failed",
            "extra": {},
        },
        {
            "timestamp": timestamp,
            "level": "ERROR",
            "source": "com.example.OtherAppender",
            "message": "gift card balance lookup failed",
            "extra": {},
        },
        {
            "timestamp": "2026-12-15T09:05:00.000",
            "level": "ERROR",
            "source": "com.example.App",
            "message": "gift card balance lookup failed",
            "extra": {},
        },
    ]
    source.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )

    rc = main(["dedupe", str(source), "--out", str(clean)])

    assert rc == 0
    assert capsys.readouterr().out == (
        "records in: 3  kept: 2  duplicates: 1\n"
        "  x1  gift card balance lookup failed\n"
    )
    kept = [json.loads(line) for line in clean.read_text(encoding="utf-8").splitlines()]
    assert len(kept) == 2
    assert kept[0]["timestamp"] == timestamp
    assert kept[1]["timestamp"] == "2026-12-15T09:05:00.000"


@pytest.mark.skip(reason="Weekend 2: JSON-lines parser end-to-end")
def test_json_lines_sample_then_dedupe_end_to_end(tmp_path, capsys):
    parsed = tmp_path / "parsed.jsonl"
    rejects = tmp_path / "rejects.txt"
    clean = tmp_path / "clean.jsonl"

    rc = main(
        [
            "parse", "samples/json_lines.log", "--format", "json",
            "--out", str(parsed), "--rejects", str(rejects),
        ]
    )
    assert rc == 0
    assert "lines in: 6  parsed: 4  rejected: 2" in capsys.readouterr().out
    assert len(parsed.read_text(encoding="utf-8").splitlines()) == 4
    reject_lines = rejects.read_text(encoding="utf-8").splitlines()
    assert len(reject_lines) == 2
    assert reject_lines[0].startswith("line 5:")
    assert reject_lines[1].startswith("line 6:")
    assert all("\t" in line for line in reject_lines)

    rc = main(["dedupe", str(parsed), "--out", str(clean)])
    assert rc == 0
    assert "records in: 4  kept: 3  duplicates: 1" in capsys.readouterr().out
    assert "x1  gift card balance lookup failed" in capsys.readouterr().out

    records = [
        json.loads(line)
        for line in clean.read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == 3
    assert sum(
        record["message"] == "gift card balance lookup failed"
        for record in records
    ) == 2
    assert any(
        record["timestamp"] == "2026-12-15T09:05:00.000" for record in records
    )
