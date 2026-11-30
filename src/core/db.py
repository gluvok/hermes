"""
db.py — SQLite Local Database Initialization
============================================
Thread-safe, write-ahead logged SQLite persistence layer initializing
local storage for persistent Wi-Fi credentials and runtime state.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import closing

from src.config.store import get_config_db_path

logger = logging.getLogger(__name__)

_db_lock = threading.RLock()


WIFI_NETWORKS_DDL = """
CREATE TABLE IF NOT EXISTS wifi_networks (
    ssid TEXT PRIMARY KEY,
    password TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_connected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def init_db(db_path: str | None = None) -> None:
    """Initializes SQLite database with WAL mode and system tables."""
    with _db_lock:
        path = db_path if db_path is not None else get_config_db_path()

        dir_name = os.path.dirname(path)
        if dir_name:
            os.makedirs(dir_name, exist_ok=True)

        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute(WIFI_NETWORKS_DDL)

        logger.info(f"[DB] Initialized SQLite database at: {path}")


__all__ = [
    "WIFI_NETWORKS_DDL",
    "init_db",
]
