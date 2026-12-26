"""Private, gateway-only document preparation listener."""

import socketserver
import threading
import time

from prepare_protocol import DOCX_TYPE, MAX_DOCUMENT_BYTES, PDF_TYPE, PREPARE_PATH, PREPARE_PORT

HEADER_LIMIT = 16384
IO_TIMEOUT = 15


class PrepareHandler(socketserver.BaseRequestHandler):
    def handle(self):
        if self.client_address[0] != self.server.gateway:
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
            if lines[0] != f"POST {PREPARE_PATH} HTTP/1.1".encode():
                return
            headers = {}
            for line in lines[1:]:
                name, separator, value = line.partition(b":")
                if not separator or not name or name.strip() != name:
                    return
                name = name.lower()
                if name in headers:
                    return
                headers[name] = value.strip()
            length = headers.get(b"content-length", b"")
            if (not length.isdigit() or len(length) > 10
                    or headers.get(b"content-type") != DOCX_TYPE.encode()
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
            try:
                from worker import PreparationError, convert_docx

                pdf = convert_docx(bytes(body))
                if not isinstance(pdf, bytes) or len(pdf) > MAX_DOCUMENT_BYTES or not pdf.startswith(b"%PDF-"):
                    raise PreparationError()
            except Exception:
                self.respond(503, b'{"message":"Document preparation unavailable"}', b"application/json")
                return
            self.respond(200, pdf, PDF_TYPE.encode())
        except (OSError, ValueError):
            return

    def respond(self, status, body, content_type):
        reason = b"OK" if status == 200 else b"Service Unavailable"
        header = (
            b"HTTP/1.1 " + str(status).encode() + b" " + reason + b"\r\n"
            + b"Content-Type: " + content_type + b"\r\n"
            + b"Content-Length: " + str(len(body)).encode() + b"\r\n"
            + b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
        )
        self.request.settimeout(IO_TIMEOUT)
        self.request.sendall(header + body)


class PrepareServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 1

    def __init__(self, address, gateway):
        self.gateway = gateway
        self.slot = threading.BoundedSemaphore(1)
        super().__init__((address, PREPARE_PORT), PrepareHandler)

    def process_request(self, request, client_address):
        if not self.slot.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slot.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slot.release()

    def handle_error(self, request, client_address):
        pass


def start(address, gateway):
    server = PrepareServer(address, gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def close(server, thread):
    server.shutdown()
    server.server_close()
    thread.join()
