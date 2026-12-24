import json
import logging

from finops.logs import JsonFormatter


def test_json_lines_carry_severity_and_fields():
    record = logging.LogRecord("finops.realtime", logging.WARNING, __file__, 1, "retrying",
                               None, None)  # fmt: skip
    record.fields = {"history_id": 42, "delivery_attempt": 4}
    entry = json.loads(JsonFormatter().format(record))
    assert entry["severity"] == "WARNING"  # what Cloud Logging filters on
    assert entry["message"] == "retrying"
    assert entry["history_id"] == 42 and entry["delivery_attempt"] == 4
