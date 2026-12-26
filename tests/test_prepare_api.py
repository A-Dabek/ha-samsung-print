import http.client
import importlib.util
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
    def setUp(self):
        with patch.object(api, "PREPARE_PORT", 0):
            self.server = api.PrepareServer("127.0.0.1", "127.0.0.1")
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def tearDown(self):
        api.close(self.server, self.thread)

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
