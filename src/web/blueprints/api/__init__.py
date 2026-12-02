"""api — The console's JSON routes, one module per resource, all registered on api_bp."""

from __future__ import annotations

from src.web.blueprints.api import settings, status, wifi
from src.web.blueprints.api.blueprint import api_bp

__all__ = ["api_bp", "settings", "status", "wifi"]
