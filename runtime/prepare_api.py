"""Private, gateway-only document preparation listener."""

import hashlib
import json
import logging
from pathlib import Path
import select
import socketserver
import threading
import time

from prepare_protocol import (
    DOCX_TYPE, MAX_DOCUMENT_BYTES, MAX_PAGES, MAX_PREVIEW_BYTES, PAGE_COUNT_HEADER, PAGE_HEADER,
    PDF_TYPE, PNG_SIGNATURE, PNG_TYPE, PREPARE_PATH, PREPARE_PORT, PREVIEW_PATH, parse_page,
    OPTIONS_PATH, JSON_TYPE, validate_options, MAX_OPTIONS_BYTES, LAYOUT_HEADER, parse_layout,
)

HEADER_LIMIT = 16384
IO_TIMEOUT = 15
_LOGGER = logging.getLogger(__name__)


class RequestStop:
    def __init__(self, server, connection):
        self.server = server
        self.connection = connection

    def is_set(self):
        if self.server.stopping.is_set():
            return True
        # This one-request protocol expects no further data. Readability after
        # the complete body means peer EOF or bytes outside that request.
        readable, _, _ = select.select([self.connection], [], [], 0)
        return bool(readable)


class PrepareHandler(socketserver.BaseRequestHandler):
    def handle(self):
        if self.client_address[0] != self.server.gateway or self.server.stopping.is_set():
            return
        deadline = time.monotonic() + IO_TIMEOUT
        data = bytearray()
        try:
            while b"\r\n\r\n" not in data:
                self.request.settimeout(max(0.001, deadline - time.monotonic()))
                if time.monotonic() >= deadline or len(data) >= HEADER_LIMIT:
                    return
                chunk = self.request.recv(min(4096, HEADER_LIMIT - len(data)))
                if not chunk:
                    return
                data.extend(chunk)
            header, body = bytes(data).split(b"\r\n\r\n", 1)
            body = bytearray(body)
            lines = header.split(b"\r\n")
            preview = lines[0] == f"POST {PREVIEW_PATH} HTTP/1.1".encode()
            options = lines[0] == f"GET {OPTIONS_PATH} HTTP/1.1".encode()
            if not preview and not options and lines[0] != f"POST {PREPARE_PATH} HTTP/1.1".encode():
                return
            slot = self.server.options_slot if options else self.server.slot
            if not slot.acquire(blocking=False):
                _LOGGER.warning("prepare: busy")
                return
            try:
                self.handle_admitted(lines, body, preview, options, deadline)
            finally:
                slot.release()
        except (OSError, ValueError):
            return

    def handle_admitted(self, lines, body, preview, options, deadline):
        try:
            headers = {}
            for line in lines[1:]:
                name, separator, value = line.partition(b":")
                if not separator or not name or name.strip() != name:
                    return
                name = name.lower()
                if name in headers:
                    return
                headers[name] = value.strip()
            layout = headers.get(LAYOUT_HEADER.lower().encode())
            if layout is not None:
                if preview or options:
                    return
                layout = layout.decode("ascii")
                parse_layout(layout)
            if options:
                if (body or b"transfer-encoding" in headers or b"content-encoding" in headers
                        or headers.get(b"content-length", b"0") != b"0"
                        or b"content-type" in headers or PAGE_HEADER.lower().encode() in headers):
                    return
                stop = RequestStop(self.server, self.request)
                if stop.is_set():
                    return
                try:
                    result = validate_options(self.server.options())
                    payload = json.dumps(result, separators=(",", ":")).encode()
                    if len(payload) > MAX_OPTIONS_BYTES:
                        raise ValueError
                except Exception:
                    if not stop.is_set():
                        self.respond(503, b'{"message":"Paper settings unavailable"}', JSON_TYPE.encode())
                    return
                if not stop.is_set():
                    self.respond(200, payload, JSON_TYPE.encode())
                return
            page = None
            page_header = PAGE_HEADER.lower().encode()
            if preview:
                page = parse_page(headers.get(page_header, b"").decode("ascii"))
            elif page_header in headers:
                return
            length = headers.get(b"content-length", b"")
            if (not length.isdigit() or len(length) > 10
                    or headers.get(b"content-type") != (PDF_TYPE if preview or layout else DOCX_TYPE).encode()
                    or b"transfer-encoding" in headers or b"content-encoding" in headers):
                return
            size = int(length)
            if not 0 < size <= MAX_DOCUMENT_BYTES or len(body) > size:
                return
            while len(body) < size:
                if time.monotonic() >= deadline:
                    return
                self.request.settimeout(max(0.001, deadline - time.monotonic()))
                chunk = self.request.recv(min(65536, size - len(body)))
                if not chunk:
                    return
                body.extend(chunk)
            stop = RequestStop(self.server, self.request)
            try:
                if stop.is_set():
                    return
                if preview:
                    from worker import render_preview

                    result, count = render_preview(bytes(body), page, stop=stop)
                    if (not isinstance(result, bytes) or len(result) > MAX_PREVIEW_BYTES
                            or not result.startswith(PNG_SIGNATURE) or type(count) is not int
                            or not page <= count <= MAX_PAGES):
                        raise ValueError
                else:
                    if layout:
                        from worker import layout_pdf
                        result = layout_pdf(bytes(body), layout, stop=stop)
                    else:
                        from worker import convert_docx
                        result = convert_docx(bytes(body), stop=stop)
                    if (not isinstance(result, bytes) or len(result) > MAX_DOCUMENT_BYTES
                            or not result.startswith(b"%PDF-")):
                        raise ValueError
            except Exception:
                if not stop.is_set():
                    self.respond(503, b'{"message":"Document preparation unavailable"}', b"application/json")
                return
            if not stop.is_set():
                page_count = f"{PAGE_COUNT_HEADER}: {count}\r\n".encode() if preview else b""
                self.respond(200, result, (PNG_TYPE if preview else PDF_TYPE).encode(), page_count)
        except (OSError, ValueError):
            return

    def respond(self, status, body, content_type, extra_headers=b""):
        reason = b"OK" if status == 200 else b"Service Unavailable"
        header = (
            b"HTTP/1.1 " + str(status).encode() + b" " + reason + b"\r\n"
            + b"Content-Type: " + content_type + b"\r\n"
            + b"Content-Length: " + str(len(body)).encode() + b"\r\n"
            + extra_headers
            + b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
        )
        self.request.settimeout(IO_TIMEOUT)
        self.request.sendall(header + body)


class PrepareServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = False
    request_queue_size = 1

    def __init__(self, address, gateway, options=lambda: {}):
        self.gateway = str(gateway)
        self.options = options
        self.slot = threading.BoundedSemaphore(1)
        self.options_slot = threading.BoundedSemaphore(1)
        self.connection_slots = threading.BoundedSemaphore(2)
        self.stopping = threading.Event()
        self.connection_lock = threading.Lock()
        self.connections = set()
        super().__init__((str(address), PREPARE_PORT), PrepareHandler)

    def process_request(self, request, client_address):
        if (client_address[0] != self.gateway or self.stopping.is_set()
                or not self.connection_slots.acquire(blocking=False)):
            if not self.stopping.is_set():
                _LOGGER.warning("prepare: %s", "peer" if client_address[0] != self.gateway else "busy")
            self.shutdown_request(request)
            return
        with self.connection_lock:
            self.connections.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self.connection_lock:
                self.connections.remove(request)
            self.connection_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self.connection_lock:
                self.connections.remove(request)
            self.connection_slots.release()

    def handle_error(self, request, client_address):
        pass


def start(address, gateway, options=lambda: {}):
    fingerprint = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]
    server = PrepareServer(address, gateway, options)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"prepare: listen port={server.server_address[1]} api_sha256={fingerprint}", flush=True)
    return server, thread


def close(server, thread):
    server.stopping.set()
    server.shutdown()
    with server.connection_lock:
        for connection in server.connections:
            server.shutdown_request(connection)
    server.server_close()
    thread.join()
