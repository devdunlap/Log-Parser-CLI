"""Parser tests."""

from datetime import datetime
import sys

import pytest

from logparse.parsers import parse_apache, parse_json_lines, parse_logback, parse_syslog

LOGBACK_LINE = (
    "2026-11-21 14:02:11.403 ERROR [pool-2-thread-1] "
    "com.example.payments.PaymentService - Payment failed for order 88131: card declined"
)


def test_logback_parses_basic_line():
    outcome = parse_logback([LOGBACK_LINE])
    assert outcome.total_lines == 1
    assert outcome.rejects == []
    (record,) = outcome.records
    assert record.level == "ERROR"
    assert record.source == "com.example.payments.PaymentService"
    assert record.message == "Payment failed for order 88131: card declined"
    assert record.extra["thread"] == "pool-2-thread-1"


def test_logback_normalizes_timestamp_to_iso():
    outcome = parse_logback([LOGBACK_LINE])
    assert outcome.records[0].timestamp == "2026-11-21T14:02:11.403"


def test_logback_attaches_stack_trace_to_previous_entry():
    lines = [
        "2026-11-21 14:03:02.118 ERROR [http-nio-8080-exec-4] "
        "com.example.api.OrderController - Unhandled exception while creating order",
        "java.lang.IllegalStateException: Inventory service unavailable",
        "\tat com.example.api.OrderController.createOrder(OrderController.java:87)",
        "\tat java.base/java.lang.Thread.run(Thread.java:1583)",
        "2026-11-21 14:03:03.001 INFO [http-nio-8080-exec-4] "
        "com.example.api.OrderController - Recovered, serving cached inventory",
    ]
    outcome = parse_logback(lines)
    assert len(outcome.records) == 2
    assert "IllegalStateException" in outcome.records[0].message
    assert "OrderController.java:87" in outcome.records[0].message
    assert outcome.records[1].level == "INFO"


def test_logback_keeps_duplicate_lines():
    # Parsing keeps both copies; removing duplicates is dedupe's job.
    outcome = parse_logback([LOGBACK_LINE, LOGBACK_LINE])
    assert len(outcome.records) == 2


def test_logback_unparseable_first_line_becomes_reject():
    outcome = parse_logback(["this is not a log line", LOGBACK_LINE])
    assert len(outcome.records) == 1
    assert len(outcome.rejects) == 1
    assert outcome.rejects[0].line_number == 1
    assert outcome.rejects[0].reason  # a reason is always given


@pytest.mark.parametrize(
    "line",
    [
        "2026-11-21 14:02:11.403 INFO [main] "
        "[traceId=abc, correlationId=xyz] com.example.App - started",
        "2026-11-21 14:02:11.403 INFO [main] "
        "com.example.App [traceId=abc, correlationId=xyz] - started",
        "2026-11-21 14:02:11.403 INFO [main] "
        "com.example.App - [traceId=abc, correlationId=xyz] started",
    ],
)
def test_logback_extracts_mdc_ids(line):
    (record,) = parse_logback([line]).records
    assert record.extra == {
        "thread": "main",
        "traceId": "abc",
        "correlationId": "xyz",
    }
    assert record.message == "started"


@pytest.mark.parametrize("message", ["[ready] started", "[other_traceId=abc] started"])
def test_logback_keeps_bracketed_message_that_is_not_mdc(message):
    line = f"2026-11-21 14:02:11.403 INFO [main] com.example.App - {message}"
    (record,) = parse_logback([line]).records
    assert record.message == message


def test_logback_normalizes_comma_timestamp_and_extracts_snake_case_ids():
    line = (
        "2026-11-21 14:02:11,403 INFO [main] "
        "[trace_id=abc correlation_id=xyz] com.example.App - started"
    )
    (record,) = parse_logback([line]).records
    assert record.timestamp == "2026-11-21T14:02:11.403"
    assert record.extra["trace_id"] == "abc"
    assert record.extra["correlation_id"] == "xyz"


def test_logback_rejects_invalid_timestamp_without_attaching_following_lines():
    bad_line = "2026-02-30 14:02:11.403 ERROR [main] com.example.App - failed"
    outcome = parse_logback([LOGBACK_LINE, bad_line, "stack trace", LOGBACK_LINE])
    assert outcome.total_lines == 4
    assert [reject.line_number for reject in outcome.rejects] == [2, 3]
    assert outcome.rejects[0].raw == bad_line
    assert all(reject.reason for reject in outcome.rejects)
    assert len(outcome.records) == 2
    assert outcome.records[0].message.endswith("card declined")


def test_logback_accepts_line_iterators_and_preserves_continuation_indentation():
    lines = iter([LOGBACK_LINE + "\n", "\tat example.App.run(App.java:1)\n"])
    outcome = parse_logback(lines)
    assert outcome.total_lines == 2
    assert outcome.records[0].message.endswith(
        "\n\tat example.App.run(App.java:1)"
    )
    assert parse_logback([]).total_lines == 0


def test_syslog_parses_line_without_year():
    outcome = parse_syslog(
        ["Nov 21 14:02:11 workstation sshd[1234]: Accepted password for andrew"],
        year=2026,
    )
    (record,) = outcome.records
    assert record.timestamp == "2026-11-21T14:02:11"
    assert record.level == "UNKNOWN"
    assert record.source == "workstation/sshd"
    assert record.message == "Accepted password for andrew"
    assert record.extra == {"host": "workstation", "process": "sshd", "pid": 1234}


def test_syslog_space_padded_day():
    (record,) = parse_syslog(
        ["Nov  3 09:15:00 workstation systemd[1]: Started Daily apt download"],
        year=2026,
    ).records
    assert record.timestamp == "2026-11-03T09:15:00"


def test_syslog_process_without_pid():
    (record,) = parse_syslog(
        ["Nov  9 07:30:04 workstation dhclient: bound to 192.168.1.20"], year=2026
    ).records
    assert record.extra["process"] == "dhclient"
    assert record.extra["pid"] is None
    assert record.message == "bound to 192.168.1.20"


def test_syslog_message_with_colons_stays_intact():
    lines = [
        "Nov 21 14:02:13 workstation sshd[1234]: "
        "pam_unix(sshd:session): session opened for user andrew",
        "Nov 21 14:05:01 workstation app[987]: "
        "ERROR upstream https://billing.internal:8443/charge: connection refused",
    ]
    first, second = parse_syslog(lines, year=2026).records
    assert first.message == "pam_unix(sshd:session): session opened for user andrew"
    assert second.message == (
        "ERROR upstream https://billing.internal:8443/charge: connection refused"
    )


def test_syslog_non_matching_line_is_rejected_and_counted():
    lines = [
        "Nov 21 14:02:11 workstation sshd[1234]: ok",
        "--- last message repeated 3 times ---",
        "Nov 21 14:02:12 workstation sshd[1234]: ok again",
    ]
    outcome = parse_syslog(lines, year=2026)
    assert outcome.total_lines == 3
    assert len(outcome.records) == 2
    assert len(outcome.rejects) == 1
    assert outcome.rejects[0].line_number == 2
    assert outcome.rejects[0].raw == lines[1]
    assert outcome.rejects[0].reason


def test_syslog_impossible_date_is_rejected_not_raised():
    outcome = parse_syslog(["Feb 30 10:00:00 host app[1]: nope"], year=2026)
    assert outcome.records == []
    assert outcome.rejects[0].reason == "Invalid syslog timestamp"


def test_syslog_december_line_read_in_january_gets_previous_year():
    lines = [
        "Dec 31 23:59:58 host app[1]: before midnight",
        "Jan  1 00:00:01 host app[1]: after midnight",
    ]
    before, after = parse_syslog(
        lines, year=2027, now=datetime(2027, 1, 1, 10, 0, 0)
    ).records
    assert before.timestamp == "2026-12-31T23:59:58"
    assert after.timestamp == "2027-01-01T00:00:01"


def test_apache_parses_combined_line_with_missing_fields():
    line = (
        '203.0.113.42 - - [21/Nov/2026:14:02:11 -0600] '
        '"GET /api/orders HTTP/1.1" 200 - - "Mozilla/5.0 (X11; Linux x86_64)"'
    )
    outcome = parse_apache([line])
    (record,) = outcome.records
    assert record.timestamp == "2026-11-21T14:02:11-06:00"
    assert record.level == "2xx"
    assert record.source == "203.0.113.42"
    assert record.message == "GET /api/orders HTTP/1.1"
    assert record.extra["status"] == 200
    assert record.extra["bytes"] is None
    assert record.extra["referrer"] is None
    assert record.extra["user_agent"] == "Mozilla/5.0 (X11; Linux x86_64)"


@pytest.mark.parametrize(
    ("status", "level"),
    [(200, "2xx"), (304, "3xx"), (404, "4xx"), (500, "5xx")],
)
def test_apache_parses_status_bytes_and_quoted_referrer(status, level):
    line = (
        '127.0.0.1 - frank [10/Oct/2000:13:55:36 -0700] '
        f'"GET /apache_pb.gif HTTP/1.0" {status} 2326 '
        '"http://www.example.com/start.html" "Mozilla/4.08"'
    )
    (record,) = parse_apache([line]).records
    assert record.timestamp == "2000-10-10T13:55:36-07:00"
    assert record.level == level
    assert record.source == "127.0.0.1"
    assert record.message == "GET /apache_pb.gif HTTP/1.0"
    assert record.extra == {
        "status": status,
        "bytes": 2326,
        "referrer": "http://www.example.com/start.html",
        "user_agent": "Mozilla/4.08",
    }


def test_apache_accepts_quoted_missing_referrer_and_escaped_quotes():
    line = (
        '192.0.2.1 - - [29/Feb/2024:23:59:59 +0530] '
        r'"GET / HTTP/1.1" 404 0 "-" "Agent \"quoted\" name"'
    )
    (record,) = parse_apache(iter([line + "\n"])).records
    assert record.timestamp == "2024-02-29T23:59:59+05:30"
    assert record.extra["bytes"] == 0
    assert record.extra["referrer"] is None
    assert record.extra["user_agent"] == r'Agent \"quoted\" name'


@pytest.mark.parametrize(
    "timestamp",
    [
        "30/Feb/2026:14:02:11 -0600",
        "21/Xyz/2026:14:02:11 -0600",
        "21/Nov/2026:14:02:11 +2460",
    ],
)
def test_apache_rejects_bad_lines_and_invalid_timestamps(timestamp):
    valid = (
        '203.0.113.42 - - [21/Nov/2026:14:02:11 -0600] '
        '"GET / HTTP/1.1" 200 1 "-" "agent"'
    )
    invalid = valid.replace("21/Nov/2026:14:02:11 -0600", timestamp)
    outcome = parse_apache([valid, "not an access log", invalid, valid])
    assert outcome.total_lines == 4
    assert len(outcome.records) == 2
    assert [reject.line_number for reject in outcome.rejects] == [2, 3]
    assert outcome.rejects[0].raw == "not an access log"
    assert outcome.rejects[1].raw == invalid
    assert all(reject.reason for reject in outcome.rejects)


def test_apache_rejects_byte_count_exceeding_integer_limit():
    limit = sys.get_int_max_str_digits()
    if limit == 0:
        pytest.skip("Integer string conversion limit is disabled")
    line = (
        '203.0.113.42 - - [21/Nov/2026:14:02:11 -0600] '
        f'"GET / HTTP/1.1" 200 {"9" * (limit + 1)} "-" "agent"'
    )
    outcome = parse_apache([line])
    assert outcome.records == []
    assert outcome.rejects[0].reason == "Invalid Apache byte count"


def test_json_lines_parses_record_and_rejects_truncated_line():
    lines = [
        '{"timestamp": "2026-11-21T14:02:11Z", "level": "INFO", '
        '"source": "billing", "message": "Invoice 5521 generated"}',
        '{"timestamp": "2026-11-21T14:04:55Z", "level": "ERROR", "sou',
    ]
    outcome = parse_json_lines(lines)
    assert outcome.total_lines == 2
    (record,) = outcome.records
    assert (record.timestamp, record.level, record.source, record.message) == (
        "2026-11-21T14:02:11Z", "INFO", "billing", "Invoice 5521 generated"
    )
    (reject,) = outcome.rejects
    assert reject.line_number == 2
    assert reject.raw == lines[1]
    assert reject.reason


@pytest.mark.parametrize(
    "line",
    [
        '{"level": "ERROR", "message": "missing timestamp and source"}',
        '{"timestamp": "2026-11-21T14:02:11Z", "source": "billing", "message": "no level"}',
        '{"timestamp": "2026-11-21T14:02:11Z", "level": "INFO", "source": "billing"}',
        '{"timestamp": null, "level": "INFO", "source": "billing", "message": "bad timestamp"}',
        '{"timestamp": "invalid", "level": "INFO", "source": "billing", "message": "bad timestamp"}',
        '{"timestamp": "2026-11-21T14:02:11Z", "level": "INFO", "source": "", "message": "bad source"}',
        '{"timestamp": "2026-11-21T14:02:11Z", "level": "INFO", "source": "billing", "message": []}',
        '{"timestamp": "2026-11-21T14:02:11Z", "level": "INFO", "source": "billing", "message": "bad", "value": NaN}',
        "[]",
        "",
    ],
)
def test_json_lines_rejects_invalid_records(line):
    outcome = parse_json_lines([line])
    assert outcome.total_lines == 1
    assert outcome.records == []
    assert len(outcome.rejects) == 1
    assert outcome.rejects[0].raw == line
    assert outcome.rejects[0].reason


def test_json_lines_keeps_additional_fields_and_empty_message():
    line = (
        '{"timestamp": "2026-11-21 14:02:11", "level": "INFO", '
        '"source": "billing", "message": "", "request_id": "abc"}'
    )
    (record,) = parse_json_lines(iter([line + "\n"])).records
    assert record.timestamp == "2026-11-21T14:02:11"
    assert record.message == ""
    assert record.extra == {"request_id": "abc"}
    assert parse_json_lines([]).total_lines == 0
