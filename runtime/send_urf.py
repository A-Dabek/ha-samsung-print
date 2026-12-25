"""Send one fixed-length Print-Job from the backend's private spool file."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import os
import sys
from urllib.parse import urlsplit

from ipp_wire import build_print_job, decode_response


def submit(uri, raster):
    target = urlsplit(uri)
    prefix = build_print_job(uri, "Samsung", document_format=b"image/urf")
    length = len(prefix) + os.fstat(raster.fileno()).st_size
    with closing(HTTPConnection(target.hostname, target.port or 631, timeout=30)) as conn:
        conn.putrequest("POST", target.path, skip_accept_encoding=True)
        conn.putheader("Content-Type", "application/ipp")
        conn.putheader("Content-Length", str(length))
        conn.putheader("Connection", "close")
        conn.endheaders(prefix)
        conn.send(raster)
        with conn.getresponse() as response:
            if response.status != 200 or response.headers.get_content_type() != "application/ipp":
                return False
            reply = decode_response(response.read(1024 * 1024 + 1))
            return reply.request_id == int.from_bytes(prefix[4:8], "big") and reply.status in (0, 1, 2)


if __name__ == "__main__":
    try:
        accepted = submit(os.environ["DEVICE_URI"], sys.stdin.buffer)
    except (HTTPException, OSError, ValueError):
        accepted = False
    sys.exit(0 if accepted else 1)
