"""Boundaries for the Samsung print app endpoint."""

import re

DOMAIN = "ha_samsung_ipp_print"
CONF_HOST = "host"
MAX_PDF_BYTES = 7 * 1024 * 1024

_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local\.hass\.io", re.ASCII)


def normalize_host(value: str) -> str:
    """Accept only a Supervisor app hostname, not a configurable URL."""
    host = value.strip().lower()
    if not _HOST.fullmatch(host):
        raise ValueError("Invalid app hostname")
    return host
