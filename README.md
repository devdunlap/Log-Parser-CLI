# logparse

Parse messy log files into clean structured records. `logparse` reads
Logback/Java, syslog, Apache access, and JSON-ish logs, and writes JSON
lines or CSV in one shared record shape - and it can flag the duplicate
entries that quietly inflate alert counts.

```bash
logparse parse samples/app.log --format logback --out parsed.jsonl
logparse dedupe parsed.jsonl --out clean.jsonl
```

## Why it exists

Production logs are messy: four formats, multi-line stack traces,
truncated lines, and - the quiet killer - the same error written twice
because a logger was configured to propagate to two appenders. Those
duplicates count toward alert thresholds and page people for nothing.
This tool is the fix in miniature: give the logs structure, keep the
lines that fail to parse (in a rejects file, with reasons), and make
duplication visible and countable instead of hidden.

## How to run it

```bash
git clone <this repo>
cd log-parser-cli
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest            # test suite
logparse parse samples/app.log --format logback --out parsed.jsonl --rejects rejects.txt
```

## Supported formats

| Format | Flag | Status |
| --- | --- | --- |
| Logback/Java | `--format logback` | supported |
| Syslog | `--format syslog` | supported |
| Apache access | `--format apache` | supported |
| JSON lines | `--format json` | supported |

One example per format:

```bash
logparse parse samples/app.log       --format logback --out parsed.jsonl
logparse parse samples/syslog.log    --format syslog  --out parsed.jsonl
logparse parse samples/access.log    --format apache  --out parsed.csv
logparse parse samples/json_lines.log --format json   --out parsed.jsonl --rejects rejects.txt
logparse dedupe parsed.jsonl --out clean.jsonl
```

## Design decisions

<!-- Fill in as you build; short paragraphs, your reasoning, not a diary. -->
- Why one shared record shape for every format: downstream writers,
  dedupe, and the later database load can consume every format without
  branching on its source.
- Why the regexes are compiled once, with named groups:
- Why rejects are a file with reasons instead of stderr noise: malformed
  input is useful diagnostic data, so it is preserved for inspection and
  counted rather than silently discarded. The duplicate report likewise
  makes removals visible as output instead of hiding them in stderr.
- Why dedupe is a separate command, not a parse flag: parsing should
  preserve every valid occurrence; duplicate removal is a visible,
  optional downstream step.
- Why dedupe keys on `(timestamp, level, message)`, not `source`: duplicate
  events can be emitted by multiple appenders with different sources.
  `by_message` counts removed copies, not all occurrences.

Weekend 2's JSON-lines sample is `samples/json_lines.log`: line 5 is
truncated and line 6 is missing required fields. The expected result is 6
input lines, 4 parsed, 2 rejected, then 3 kept and 1 duplicate removed.

## How this was built

This project was built spec-first with Claude Code as the coding
assistant. What was delegated, what was reviewed and changed by hand,
and where the model got things wrong are documented in
[CLAUDE.md](CLAUDE.md) - that record is part of the work, not a footnote.

## What it does not do (yet)

- No live tailing / streaming input.
- No database load - loading this output into Postgres is Project 2
  (Ops Data API), and the record shape here is that project's first
  table by design.
- Syslog timestamps carry no year; the parser assumes the current year, and
  moves a line to the previous year if that would put it more than a day in
  the future (so a Dec 31 line read on Jan 1 is dated correctly). Logs more
  than a year old are still misdated, and Feb 29 lines are rejected when the
  assumed year is not a leap year.
- Classic syslog has no severity, so syslog records get `level` = `UNKNOWN`.

## Status

The logback, syslog, Apache, and JSON-lines parsers are implemented.

Logback accepts optional MDC bracket groups
between the thread and logger, between the logger and `-`, or immediately
after `-` when it contains an ID. It copies
`traceId`, `trace_id`, `correlationId`, and `correlation_id` into `extra`.

Syslog is its own regex problem because the line has no year, the `[pid]`
is optional, and single-digit days are space-padded (`Nov  3`). Records use
`host/process` as `source` and keep `host`, `process`, and `pid` (`None` when
absent) in `extra`. Lines that do not match are written to the rejects file
and counted, never dropped.

Apache combined access logs use the client host as `source`, the request
line as `message`, and the HTTP status class (such as `4xx`) as `level`.
The status, byte count, referrer, and user agent are kept in `extra`;
missing bytes and referrers are `None`. The sample contains 18 lines:
17 parsed records and one deliberately malformed reject.

JSON lines require string `timestamp`, `level`, `source`, and `message`
fields; timestamps must be ISO 8601. Other fields are retained in `extra`.
Malformed lines and records with missing or invalid fields are rejected.

Dedupe keeps the first record for each `(timestamp, level, message)` key,
ignoring `source`, and reports removed copies grouped by message. The
09:05 entry in the JSON-lines sample remains because its timestamp differs.
See CLAUDE.md for the build log.
