"""Add an unambiguous Korean timestamp without changing what is logged."""
from datetime import datetime
import logging

from .time_display import KST


class KstLogFormatter(logging.Formatter):
    def __init__(self, original: logging.Formatter | None = None):
        super().__init__()
        self.original = original or logging.Formatter("%(levelname)s %(message)s")

    def format(self, record):
        stamp = datetime.fromtimestamp(record.created, KST).isoformat(timespec="milliseconds")
        return f"{stamp} {self.original.format(record)}"


def configure_api_logging():
    # Keep Uvicorn's level/access formatting and never enable disabled handlers.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            if not isinstance(handler.formatter, KstLogFormatter):
                handler.setFormatter(KstLogFormatter(handler.formatter))


def configure_worker_logging():
    logging.basicConfig(level=logging.INFO)
    for handler in logging.getLogger().handlers:
        if type(handler) is logging.StreamHandler:
            handler.setFormatter(KstLogFormatter())
