"""
scale — UART Serial Scale Indicator Driver
==========================================
Handles: persistent character buffering, packet terminators (\\r, \\n, STX, ETX),
inter-packet timeout flush (300ms), flexible numeric extraction, and
automatic reconnect resilience for industrial deployments.

reader.py owns the serial port and its thread, parser.py reads a weight out of a packet.
"""

from __future__ import annotations

from src.devices.scale.reader import (
    ScaleUARTReader,
    get_current_baudrate,
    get_current_serial_port,
    get_uart_reader,
    handle_scale_char,
    handle_scale_char_processed,
)

__all__ = [
    "ScaleUARTReader",
    "get_current_baudrate",
    "get_current_serial_port",
    "get_uart_reader",
    "handle_scale_char",
    "handle_scale_char_processed",
]
