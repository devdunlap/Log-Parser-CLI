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
