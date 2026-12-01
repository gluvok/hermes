"""
scale — UART Serial Scale Indicator Driver
==========================================
Handles: persistent character buffering, packet terminators (\\r, \\n, STX, ETX),
inter-packet timeout flush (300ms), flexible numeric extraction, and
automatic reconnect resilience for industrial deployments.

reader.py owns the serial port and its thread, parser.py reads a weight out of a packet.
"""

from src.devices.scale.reader import ScaleUARTReader, get_uart_reader, handle_scale_char

__all__ = [
    "ScaleUARTReader",
    "get_uart_reader",
    "handle_scale_char",
]
