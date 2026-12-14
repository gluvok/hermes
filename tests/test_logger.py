"""test_logger.py — Loguru console format: ANSI colours, ANPR highlighting, stdlib routing."""

from __future__ import annotations

import logging

import pytest
from loguru import logger

from src.logger import setup_logging

pytestmark = pytest.mark.usefixtures("restore_logging")


def test_info_line_has_level_message_and_ansi_colours(capsys):
    setup_logging(level="DEBUG")  # in the test body: it binds the stdout capsys has in place now
    logger.info("System started successfully")
    out = capsys.readouterr().out
    assert "INFO" in out and "System started successfully" in out and "\033[" in out


def test_anpr_plate_detected_is_highlighted_green(capsys):
    setup_logging(level="DEBUG")  # in the test body: it binds the stdout capsys has in place now
    logger.info("[ANPR] Camera 1 -> Argus response: Plate='MH12AB1234' (Status=SUCCESS, Valid plates collected: 1)")
    assert "\033[32m" in capsys.readouterr().out


def test_anpr_no_plate_is_highlighted_yellow(capsys):
    setup_logging(level="DEBUG")  # in the test body: it binds the stdout capsys has in place now
    logger.info("[ANPR] Camera 1: No plate detected")
    assert "\033[33m" in capsys.readouterr().out


def test_angle_brackets_in_a_message_are_printed_not_parsed_as_markup(capsys):
    setup_logging(level="DEBUG")  # in the test body: it binds the stdout capsys has in place now
    logger.info("[ANPR] Plate='<red>X</red>' {not a field}")
    assert "<red>X</red>" in capsys.readouterr().out


def test_stdlib_records_are_routed_to_loguru(capsys):
    setup_logging(level="DEBUG")  # in the test body: it binds the stdout capsys has in place now
    logging.getLogger("werkzeug").warning("from the stdlib")
    out = capsys.readouterr().out
    assert "WARNING" in out and "from the stdlib" in out


def test_an_exception_log_never_prints_local_variable_values(capsys):
    setup_logging(level="DEBUG")

    def connect(password: str) -> None:
        raise OSError("nmcli gone")

    secret = "hunter2-secret"  # in a variable: the traceback quotes the source line of the call
    try:
        connect(secret)
    except OSError:
        logger.exception("tick failed")
    out = capsys.readouterr().out
    assert "nmcli gone" in out and "hunter2-secret" not in out
