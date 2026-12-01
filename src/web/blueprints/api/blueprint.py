"""blueprint.py — The /api blueprint every route module registers on."""

from __future__ import annotations

from flask import Blueprint

api_bp = Blueprint("api", __name__, url_prefix="/api")
