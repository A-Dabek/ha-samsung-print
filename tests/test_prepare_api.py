import http.client
import importlib.util
from ipaddress import IPv4Address
import json
from pathlib import Path
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
protocol_spec = importlib.util.spec_from_file_location(
    "prepare_protocol", ROOT / "custom_components/ha_samsung_ipp_print/prepare_protocol.py"
)
protocol = importlib.util.module_from_spec(protocol_spec)
protocol_spec.loader.exec_module(protocol)
with patch.dict(sys.modules, {"prepare_protocol": protocol}):
    spec = importlib.util.spec_from_file_location("prepare_api", ROOT / "runtime/prepare_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)


class PrepareApiTests(unittest.TestCase):
    def test_layout_validation(self):
        self.assertEqual(protocol.parse_layout('["1-2,4",2,"auto",80,5]', 4),
                         ([1, 2, 4], 2, "auto", 80, 5))
        for raw in ('["2-1",1,"auto",100,0]', '["1,1",1,"auto",100,0]',
                    '["5",1,"auto",100,0]', '["",true,"auto",100,0]',
                    '["",1,"auto",101,0]', '["",1,"auto",100,-1]'):
            with self.assertRaises(ValueError):
                protocol.parse_layout(raw, 4)
        with self.assertRaises(ValueError):
            protocol.parse_layout('["",2,"auto",100,0]', 100)

    def test_layout_routes_pdf_to_worker(self):
        layout = '["2",2,"portrait",90,5]'
        def transform(data, raw, *, stop):
            self.assertEqual((data, raw), (b"%PDF-original", layout))
            return b"%PDF-result"
        with patch.dict(sys.modules, {"worker": types.SimpleNamespace(layout_pdf=transform)}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            self.addCleanup(connection.close)
            connection.request("POST", protocol.PREPARE_PATH, b"%PDF-original",
                               {"Content-Type": protocol.PDF_TYPE, protocol.LAYOUT_HEADER: layout})
            self.assertEqual(connection.getresponse().read(), b"%PDF-result")

    def setUp(self):
        with patch.object(api, "PREPARE_PORT", 0), patch("builtins.print") as log:
            self.server, self.thread = api.start(IPv4Address("127.0.0.1"), IPv4Address("127.0.0.1"))
        self.addCleanup(api.close, self.server, self.thread)
        self.assertIn(f"listen port={self.server.socket.getsockname()[1]} ", log.call_args.args[0])

    def test_prepares_pdf_without_printing(self):
        worker = types.ModuleType("worker")
        worker.PreparationError = ValueError
        worker.convert_docx = lambda data, **_: b"%PDF-1.7\n" + data
        with patch.dict(sys.modules, {"worker": worker}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            connection.request("POST", protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), protocol.PDF_TYPE)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertEqual(response.read(), b"%PDF-1.7\ndocx")
            connection.close()

    def test_rejects_non_gateway(self):
        self.server.gateway = "192.0.2.1"
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError)):
                connection.request("POST", protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE})
                connection.getresponse()
        finally:
            connection.close()

    def test_options_are_sanitized_and_not_cached(self):
        self.server.options = lambda: {"media_default": "iso_a4_210x297mm", "sides_default": "one-sided"}
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        connection.request("GET", protocol.OPTIONS_PATH)
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("Content-Type"), protocol.JSON_TYPE)
        self.assertEqual(json.loads(response.read()), self.server.options())
        connection.close()

    def test_options_failure_and_successful_no_match_are_distinct(self):
        def fail():
            raise ValueError("private diagnostic detail")

        for callback, status in (
            (fail, 503),
            (lambda: {"media_default": None, "sides_default": None}, 200),
            (lambda: {"media_default": "na_letter_8.5x11in", "sides_default": None}, 503),
        ):
            self.server.options = callback
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            connection.request("GET", protocol.OPTIONS_PATH)
            response = connection.getresponse()
            self.assertEqual(response.status, status)
            body = response.read()
            self.assertNotIn(b"private", body)
            if status == 200:
                self.assertEqual(json.loads(body), {"media_default": None, "sides_default": None})
            connection.close()

    def test_stalled_canceled_options_does_not_block_preparation_or_preview(self):
        entered = threading.Event()
        release = threading.Event()

        def options():
            entered.set()
            release.wait(5)
            return {"media_default": None, "sides_default": None}

        self.server.options = options
        worker = types.ModuleType("worker")
        worker.convert_docx = lambda data, **_: b"%PDF-1.7\n" + data
        worker.render_preview = lambda data, page, **_: (protocol.PNG_SIGNATURE + data, page)
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            with patch.dict(sys.modules, {"worker": worker}):
                connection.request("GET", protocol.OPTIONS_PATH)
                self.assertTrue(entered.wait(2))
                connection.close()
                for path, data, headers, expected in (
                    (protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE}, b"%PDF-1.7\ndocx"),
                    (protocol.PREVIEW_PATH, b"%PDF-test", {
                        "Content-Type": protocol.PDF_TYPE, protocol.PAGE_HEADER: "1",
                    }, protocol.PNG_SIGNATURE + b"%PDF-test"),
                ):
                    client = http.client.HTTPConnection(*self.server.server_address, timeout=2)
                    client.request("POST", path, data, headers)
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.read(), expected)
                    client.close()
        finally:
            release.set()
            connection.close()

    def test_shutdown_interrupts_both_active_connections(self):
        options_entered = threading.Event()
        worker_entered = threading.Event()
        worker_stopped = threading.Event()
        release = threading.Event()

        def options():
            options_entered.set()
            release.wait(5)
            return {"media_default": None, "sides_default": None}

        def convert(_data, *, stop):
            worker_entered.set()
            if stop.server.stopping.wait(2) and stop.is_set():
                worker_stopped.set()
            raise ValueError

        worker = types.ModuleType("worker")
        worker.convert_docx = convert
        with patch.object(api, "PREPARE_PORT", 0):
            server = api.PrepareServer("127.0.0.1", "127.0.0.1", options)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        options_client = http.client.HTTPConnection(*server.server_address, timeout=2)
        worker_client = http.client.HTTPConnection(*server.server_address, timeout=2)
        closer = None
        try:
            with patch.dict(sys.modules, {"worker": worker}):
                options_client.request("GET", protocol.OPTIONS_PATH)
                self.assertTrue(options_entered.wait(2))
                worker_client.request("POST", protocol.PREPARE_PATH, b"docx",
                                      {"Content-Type": protocol.DOCX_TYPE})
                self.assertTrue(worker_entered.wait(2))
                closer = threading.Thread(target=api.close, args=(server, thread))
                closer.start()
                self.assertTrue(worker_stopped.wait(2))
                release.set()
                closer.join(3)
                self.assertFalse(closer.is_alive())
                for client in (options_client, worker_client):
                    with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError)):
                        client.getresponse()
        finally:
            release.set()
            if closer is None:
                api.close(server, thread)
            else:
                closer.join(6)
            options_client.close()
            worker_client.close()

    def test_options_rejects_body_without_probing(self):
        called = []
        self.server.options = lambda: called.append(True)
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError)):
                connection.request("GET", protocol.OPTIONS_PATH, b"unexpected")
                connection.getresponse()
        finally:
            connection.close()
        self.assertEqual(called, [])

    def test_worker_failure_is_sanitized(self):
        worker = types.ModuleType("worker")
        worker.PreparationError = ValueError

        def fail(_document, **_):
            raise ValueError("private document details")

        worker.convert_docx = fail
        with patch.dict(sys.modules, {"worker": worker}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            connection.request("POST", protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE})
            response = connection.getresponse()
            self.assertEqual(response.status, 503)
            self.assertNotIn(b"private", response.read())
            connection.close()

    def test_disconnect_cancels_worker_and_releases_slot(self):
        worker = types.ModuleType("worker")
        worker.PreparationError = ValueError
        entered = threading.Event()
        observed_stop = threading.Event()

        def convert(document, *, stop):
            if document == b"first":
                entered.set()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if stop.is_set():
                        observed_stop.set()
                        break
                    time.sleep(0.01)
                raise ValueError
            return b"%PDF-1.7\nsecond"

        worker.convert_docx = convert
        with patch.dict(sys.modules, {"worker": worker}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            connection.request("POST", protocol.PREPARE_PATH, b"first", {"Content-Type": protocol.DOCX_TYPE})
            self.assertTrue(entered.wait(2))
            connection.close()
            self.assertTrue(observed_stop.wait(2))
            self.assertTrue(self.server.slot.acquire(timeout=2))
            self.server.slot.release()
            connection.request("POST", protocol.PREPARE_PATH, b"second", {"Content-Type": protocol.DOCX_TYPE})
            self.assertEqual(connection.getresponse().read(), b"%PDF-1.7\nsecond")
            connection.close()

    def test_preview_uses_exact_pdf_bytes_and_validated_page(self):
        worker = types.ModuleType("worker")
        observed = []
        png = protocol.PNG_SIGNATURE + b"preview"

        def render(document, page, *, stop):
            observed.append((document, page, stop.is_set()))
            return png, 4

        worker.render_preview = render
        with patch.dict(sys.modules, {"worker": worker}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            source = b"%PDF-1.7\ninput"
            connection.request("POST", protocol.PREVIEW_PATH, source, {
                "Content-Type": protocol.PDF_TYPE, protocol.PAGE_HEADER: "3",
            })
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), png)
            self.assertEqual(response.getheader(protocol.PAGE_COUNT_HEADER), "4")
            self.assertEqual(observed, [(source, 3, False)])
            connection.close()
