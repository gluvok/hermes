"""
gluvok — Gluvok Cloud API Integration Client
============================================
Authenticates with the device key in an x-api-key header, sends multipart/form-data
weighment transmission matching the official curl specification (/api/entries/automatic).

payload.py builds what is sent, client.py sends it, response.py reads the reply.
"""

from __future__ import annotations

from src.config.constants import GLUVOK_BASE_URL
from src.integrations.gluvok.client import post_to_cloud, transmit_entry_multipart
from src.integrations.gluvok.payload import package_to_entry
from src.integrations.gluvok.response import is_validation_rejection

__all__ = [
    "GLUVOK_BASE_URL",
    "is_validation_rejection",
    "package_to_entry",
    "post_to_cloud",
    "transmit_entry_multipart",
]
