"""Strict validation of the physical printer's IPP URI."""

import ipaddress
import re
from urllib.parse import urlsplit


_PRIVATE_NETWORKS = tuple(
    ipaddress.IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_PATH = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@/-]+\Z", re.ASCII)


def validate_printer_uri(uri, connected_networks):
    """Return a canonical URI, rejecting the container's connected networks."""
    if not isinstance(uri, str) or len(uri) > 512 or any(
        ord(char) < 33 or ord(char) > 126 for char in uri
    ):
        raise ValueError("invalid printer URI")
    if any(char in uri for char in ("%", "?", "#", "\\")):
        raise ValueError("invalid printer URI")
    try:
        parts = urlsplit(uri)
        if parts.scheme != "ipp" or not parts.netloc or not parts.path:
            raise ValueError("invalid printer URI")
        if parts.username is not None or parts.password is not None:
            raise ValueError("invalid printer URI")
        if not re.fullmatch(r"[0-9.]+(?::[0-9]+)?", parts.netloc):
            raise ValueError("invalid printer URI")
        address = ipaddress.IPv4Address(parts.hostname)
        port = parts.port if parts.port is not None else 631
    except (ValueError, TypeError) as error:
        raise ValueError("invalid printer URI") from error
    if not 1 <= port <= 65535 or not any(address in net for net in _PRIVATE_NETWORKS):
        raise ValueError("invalid printer URI")
    if any(address in network for network in connected_networks):
        raise ValueError("printer is on a connected container network")
    if "._tcp" in parts.path or not _PATH.fullmatch(parts.path) or any(
        segment in ("", ".", "..") for segment in parts.path.split("/")[1:]
    ):
        raise ValueError("invalid printer URI")
    return f"ipp://{address}:{port}{parts.path}"
