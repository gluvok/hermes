"""logger.py — Loguru console output, with Argus plate lines highlighted and stdlib logging routed in.

It sits at src/, not in a subpackage, so main.py can configure logging before any package __init__ runs.
"""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record

_PREFIX = "<dim>{time:YYYY-MM-DD HH:mm:ss}</dim> [<level>{level: <5}</level>] "
_LEVEL_COLOURS = {"DEBUG": "<dim><cyan>", "INFO": "<green>", "WARNING": "<yellow>", "ERROR": "<red>", "CRITICAL": "<bold><red>"}


def _message_markup(message: str) -> tuple[str, str]:
    """Opening and closing colour tags for one message; ANPR and Argus lines get their own colours."""
    if "[ANPR]" not in message and "[Argus" not in message:
        return "", ""
    if "Plate detected" in message or "Plate='" in message:
        return "<bold><green>", "</green></bold>"
    if "No plate" in message:
        return "<yellow>", "</yellow>"
    if "[Argus Complete Response]" in message or "[Argus Response]" in message:
        return "<light-cyan>", "</light-cyan>"
    return "<light-magenta>", "</light-magenta>"


def _format(record: Record) -> str:
    # The message is substituted after markup is parsed, so tags inside it are printed, never applied.
    start, end = _message_markup(record["message"])
    return f"{_PREFIX}{start}{{message}}{end}\n{{exception}}"


class _InterceptHandler(logging.Handler):
    """Hands stdlib records (werkzeug, urllib3...) to loguru so every line shares one format."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        logger.opt(exception=record.exc_info).log(level, record.getMessage())


def setup_logging(level: str = "INFO") -> None:
    """Sends all log output to stdout in colour, replacing loguru's default stderr sink."""
    for name, colour in _LEVEL_COLOURS.items():
        logger.level(name, color=colour)
    logger.remove()
    # diagnose=False: loguru would otherwise print local variable values (passwords, the device key) in tracebacks
    logger.add(sys.stdout, level=level, format=_format, colorize=True, diagnose=False)
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)


__all__ = ["setup_logging"]
