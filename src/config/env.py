"""env.py — The settings Hermes refuses to start without."""
from __future__ import annotations

from decouple import UndefinedValueError
from decouple import config as env


def required(name: str) -> str:
    """A mandatory setting from the environment or .env; raises UndefinedValueError when missing or empty."""
    value = str(env(name))  # no default: decouple raises when it is not declared
    if not value.strip():
        raise UndefinedValueError(f"{name} is empty. Set it in the environment or .env.")
    return value
