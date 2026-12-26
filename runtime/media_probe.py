"""Bounded read-only probes; only validated defaults leave this process."""

from contextlib import closing
from http.client import HTTPConnection
import socket
from urllib.parse import urlsplit

from ipp_wire import build_media_probe, decode_response
from media_policy import defaults


class LocalConnection(HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=4)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def snapshot(connection, uri, path):
    request = build_media_probe(uri)
    with closing(connection):
        connection.request("POST", path, request, {
            "Content-Type": "application/ipp", "Connection": "close",
        })
        with connection.getresponse() as response:
            if response.status != 200 or response.headers.get_content_type() != "application/ipp":
                raise ValueError("invalid response")
            reply = decode_response(response.read(1024 * 1024 + 1))
    if reply.request_id != 1 or reply.status != 0:
        raise ValueError("invalid IPP response")
    groups = [group for group in reply.groups if group.tag == 4]
    if len(groups) != 1:
        raise ValueError("invalid printer group")
    group = groups[0]
    names = ("media-default", "media-supported", "sides-default", "sides-supported")
    result = {}
    for name in names:
        values = group.attributes.get(name, [])
        if group.value_tags.get(name, []) != [0x44] * len(values):
            raise ValueError("invalid keyword tag")
        result[name] = values
    return result


def probe(uri, socket_path):
    target = urlsplit(uri)
    physical = snapshot(HTTPConnection(target.hostname, target.port or 631, timeout=4),
                        uri, target.path)
    queue_uri = "ipp://localhost/printers/Samsung"
    queue = snapshot(LocalConnection(socket_path), queue_uri, "/printers/Samsung")
    return defaults(queue, physical)
