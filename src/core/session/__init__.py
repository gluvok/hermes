"""
session — Weighbridge Session Lifecycle Orchestrator
====================================================
Manages weighbridge session lifecycle, Camera 1 ANPR capture loop thread,
auxiliary camera snapshots, 10-second post-stabilization timing, and data packaging.

manager.py holds the lifecycle. It inherits one concern each from anpr_sampling.py,
fleet_capture.py and packaging.py, which all share the state and lock in state.py.
"""

from __future__ import annotations

from src.core.session.manager import WeighbridgeSessionManager, session_manager
from src.core.session.state import SessionPhase

__all__ = [
    "SessionPhase",
    "WeighbridgeSessionManager",
    "session_manager",
]
