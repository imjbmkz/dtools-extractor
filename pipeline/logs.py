"""Logging: one log file for all objects, rotated daily and by size.

Files (in --log-dir, default ./logs):
    extract_2026-12-03.log       first file of the day
    extract_2026-12-03_1.log     next file that day, once the previous one reached --log-max-mb
    ...
Files older than --log-retention-days are deleted (0 keeps everything).

Every line carries the run id, so one run can be found with a single search:
    2026-12-03 22:30:01 | INFO    | run=20261203-223001 | ITEM OK timesheets id=123 | ...
"""
from __future__ import annotations

import logging
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

LOGGER_NAME = "dtools_extract"
LOG_PREFIX = "extract"
LINE_FORMAT = "%(asctime)s | %(levelname)-7s | run=%(run_id)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_run_id = "-"


def new_run_id() -> str:
    """Create and set the id stamped on every log line of this run."""
    global _run_id
    _run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    return _run_id


class _RunIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = _run_id
        return True


class _Formatter(logging.Formatter):
    """Normal lines get the full format; records logged with extra={"plain": True}
    (used for the blank lines between runs) are written as-is."""

    def format(self, record: logging.LogRecord) -> str:
        if getattr(record, "plain", False):
            return record.getMessage()
        return super().format(record)


class DailySizeRotatingFileHandler(logging.FileHandler):
    """Starts a new file every day, and a numbered extra file when the current one
    reaches max_bytes. Old files beyond retention_days are removed."""

    _name_re = re.compile(rf"^{LOG_PREFIX}_(\d{{4}}-\d{{2}}-\d{{2}})(?:_(\d+))?\.log$")

    def __init__(self, log_dir: Path, max_bytes: int, retention_days: int) -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.retention_days = retention_days
        self._day = date.today()
        super().__init__(self._pick_path(self._day), encoding="utf-8", delay=True)
        self._cleanup()

    def _path(self, day: date, n: int) -> Path:
        suffix = f"_{n}" if n else ""
        return self.log_dir / f"{LOG_PREFIX}_{day.isoformat()}{suffix}.log"

    def _pick_path(self, day: date) -> str:
        """Latest file for the day, or the next numbered one if it's already full."""
        n = 0
        while self._path(day, n + 1).exists():
            n += 1
        path = self._path(day, n)
        if path.exists() and path.stat().st_size >= self.max_bytes:
            path = self._path(day, n + 1)
        return str(path.resolve())

    def _current_size(self) -> int:
        if self.stream is not None:
            return self.stream.tell()
        try:
            return Path(self.baseFilename).stat().st_size
        except FileNotFoundError:
            return 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            today = date.today()
            if today != self._day or (self.max_bytes and self._current_size() >= self.max_bytes):
                self._day = today
                self.close()
                self.baseFilename = self._pick_path(today)
                self._cleanup()
        except Exception:  # noqa: BLE001 - never let logging crash the run
            self.handleError(record)
        super().emit(record)

    def _cleanup(self) -> None:
        if self.retention_days <= 0:
            return
        cutoff = time.time() - self.retention_days * 86400
        for path in self.log_dir.glob(f"{LOG_PREFIX}_*.log"):
            try:
                if self._name_re.match(path.name) and path.stat().st_mtime < cutoff \
                        and str(path.resolve()) != self.baseFilename:
                    path.unlink()
            except OSError:
                pass  # in use or already gone; try again next run


def setup_logging(log_dir: Path, max_mb: float, retention_days: int,
                  verbose: bool = False) -> logging.Logger:
    """Log to the console and the rotating file. Safe to call once per process."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = _Formatter(LINE_FORMAT, DATE_FORMAT)
    run_filter = _RunIdFilter()

    file_handler = DailySizeRotatingFileHandler(
        log_dir, max_bytes=int(max_mb * 1024 * 1024), retention_days=retention_days)
    console = logging.StreamHandler(sys.stdout)
    for handler in (file_handler, console):
        handler.setFormatter(formatter)
        handler.addFilter(run_filter)
        logger.addHandler(handler)

    # httpx logs every request at INFO; only show it in verbose mode
    logging.getLogger("httpx").setLevel(logging.DEBUG if verbose else logging.WARNING)
    return logger


def blank_lines(logger: logging.Logger, count: int = 2) -> None:
    """Visual space between runs in the log."""
    logger.info("\n" * (count - 1), extra={"plain": True})


def log_file_path(logger: logging.Logger) -> str | None:
    for handler in logger.handlers:
        if isinstance(handler, DailySizeRotatingFileHandler):
            return handler.baseFilename
    return None
