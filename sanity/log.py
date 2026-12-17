"""Logging ke konsol + file output/logs/sanity_YYYYmmdd_HHMMSS.log (tanpa kredensial)."""
import logging
import sys
from datetime import datetime
from pathlib import Path

from .settings import OUTPUT_DIR

log = logging.getLogger("sanity")


def setup_logging(log_dir: Path = OUTPUT_DIR / "logs") -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"sanity_{datetime.now():%Y%m%d_%H%M%S}.log"
    log.setLevel(logging.INFO)
    log.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(path, encoding="utf-8")):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.propagate = False
    return path
