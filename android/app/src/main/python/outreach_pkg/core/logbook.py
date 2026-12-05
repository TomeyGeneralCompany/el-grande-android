"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import re
import sys

from config import LOGS_DIR

_CONFIGURED = False


class _ShortConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        prefix = ""
        if record.levelno >= logging.ERROR:
            prefix = "[error] "
        elif record.levelno >= logging.WARNING:
            prefix = "[warn]  "
        return f"  {prefix}{record.getMessage()}"


def setup_logging(label: str = "outreach") -> Path:
    """Attach console and timestamped file logging for an outreach run."""
    global _CONFIGURED
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", str(label or "run").lower()).strip("-")[:40] or "run"
    logfile = LOGS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}.log"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    if _CONFIGURED:
        for handler in list(root.handlers):
            root.removeHandler(handler)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(_ShortConsoleFormatter())

    file_handler = logging.FileHandler(logfile, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )

    root.addHandler(console)
    root.addHandler(file_handler)
    _CONFIGURED = True
    return logfile


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
