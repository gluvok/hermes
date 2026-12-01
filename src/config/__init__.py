"""src.config — Centralized system configuration and constants."""
from __future__ import annotations

from src.config.manager import ConfigManager

config = ConfigManager()

__all__ = [
    "ConfigManager",
    "config",
]
