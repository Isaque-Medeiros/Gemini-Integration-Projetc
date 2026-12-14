"""Logging estruturado do AutoAgent.

Dois destinos:
  * ``logs/autoagent.log`` — arquivo rotativo (1 MB x 5) com tudo.
  * console — nível INFO por padrão, alinhado e legível.

Formato de linha de arquivo é parseável (timestamp ISO, nível, módulo), o que
permite alimentar telemetria ou dashboards depois.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from .config import configure_console_encoding

_configured_for: Path | None = None


class _ColorFormatter(logging.Formatter):
    """Cores ANSI por nível quando o console suporta."""

    COLORS = {
        "DEBUG": "\x1b[38;5;244m",
        "INFO": "\x1b[38;5;39m",
        "WARNING": "\x1b[38;5;214m",
        "ERROR": "\x1b[38;5;196m",
        "CRITICAL": "\x1b[1;31m",
    }
    RESET = "\x1b[0m"

    def __init__(self, use_color: bool) -> None:
        super().__init__("%(asctime)s %(levelname)-8s %(message)s", "%H:%M:%S")
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if not self.use_color:
            return text
        color = self.COLORS.get(record.levelname, "")
        return f"{color}{text}{self.RESET}" if color else text


def setup_logging(logs_dir: Path, level: int = logging.INFO, name: str = "autoagent") -> logging.Logger:
    """Configura o logger raiz do projeto de forma idempotente."""
    global _configured_for

    configure_console_encoding()
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / f"{name}.log"

    logger = logging.getLogger(name)
    if _configured_for == log_file:
        return logger

    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=1_048_576, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)-8s [%(threadName)s] %(name)s: %(message)s",
            "%Y-%m-%dT%H:%M:%S",
        )
    )
    logger.addHandler(file_handler)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(
        _ColorFormatter(use_color=hasattr(sys.stdout, "isatty") and sys.stdout.isatty())
    )
    logger.addHandler(console)

    _configured_for = log_file
    return logger


def get_logger(suffix: str = "") -> logging.Logger:
    """Logger filho, ex.: ``get_logger("executor")`` -> ``autoagent.executor``."""
    base = "autoagent"
    return logging.getLogger(f"{base}.{suffix}" if suffix else base)
