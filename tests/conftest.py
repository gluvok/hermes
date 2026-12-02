"""conftest.py — Global pytest fixtures for hardware and service cleanup."""
from __future__ import annotations

import logging
import os
import sys
from collections.abc import Generator
from pathlib import Path

import decouple
import pytest
from loguru import logger

# Tests read settings from the process environment only, never from the developer's .env.
decouple.config.config = decouple.Config(decouple.RepositoryEmpty())
os.environ.setdefault("SUPERADMIN_PASS", "test-admin-pass")
os.environ.setdefault("HERMES_HOTSPOT_PASS", "test-hotspot-pass")
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["BASE_URL"] = "https://cloud.test"
os.environ.pop("HERMES_OFFLINE_QUEUE", None)

from src.core.outbox import stop_outbox_drain
from src.core.session import session_manager
from src.devices.scale import get_uart_reader
from src.devices.wifi.hotspot import stop_hotspot
from src.devices.wifi.portal_service import portal_service
from src.devices.wifi.watchdog import stop_wifi_watchdog


@pytest.fixture
def caplog(caplog: pytest.LogCaptureFixture) -> Generator[pytest.LogCaptureFixture]:
    """pytest's caplog only hears stdlib logging; add a loguru sink that feeds it too."""
    sink = logger.add(caplog.handler, format="{message}", level=0, filter=lambda r: r["level"].no >= caplog.handler.level)
    yield caplog
    logger.remove(sink)


@pytest.fixture
def restore_logging() -> Generator[None]:
    """For tests that call setup_logging(): put loguru's default stderr sink back afterwards.

    Otherwise later log lines go to a stdout capture pytest has already closed.
    """
    yield
    logger.remove()
    logger.add(sys.stderr)
    logging.basicConfig(handlers=[], force=True)


@pytest.fixture(autouse=True)
def isolated_outbox_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps every test's failed uploads out of the real data/hermes.db."""
    monkeypatch.setattr("src.core.outbox.store.get_config_db_path", lambda: str(tmp_path / "outbox.db"))


@pytest.fixture(autouse=True)
def cleanup_background_services() -> Generator[None]:
    """Ensures background threads and hardware loops are cleanly terminated after each test."""
    yield
    get_uart_reader().stop()
    stop_wifi_watchdog()
    stop_outbox_drain()
    stop_hotspot()
    portal_service.stop()
    session_manager.reset_session()
