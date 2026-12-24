"""Logging setup: readable lines on your laptop, JSON lines in the cloud.

Cloud Run sends whatever a program prints to Cloud Logging, and Cloud
Logging understands one JSON object per line: `severity` becomes the log
level you can filter on, and extra keys become searchable fields
(`jsonPayload.history_id = 123`). Plain text would be one opaque string.

What never goes in a log: email bodies, amounts, names or account numbers.
Logs are kept longer and seen by more tools than the database, so they get
ids and counts only.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime

# Fields passed with  log.info("...", extra={"fields": {...}})  are added to the JSON.
_LEVELS = {"WARNING": "WARNING", "ERROR": "ERROR", "CRITICAL": "CRITICAL", "DEBUG": "DEBUG"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": _LEVELS.get(record.levelname, "INFO"),
            "message": record.getMessage(),
            "logger": record.name,
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
        }
        entry.update(getattr(record, "fields", {}) or {})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging(level: str | None = None) -> None:
    """LOG_FORMAT=json for the cloud (Terraform sets it), text otherwise."""
    handler = logging.StreamHandler(sys.stdout)
    if os.environ.get("LOG_FORMAT", "text").lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level or os.environ.get("LOG_LEVEL", "INFO"))
    logging.getLogger("googleapiclient").setLevel(logging.WARNING)
