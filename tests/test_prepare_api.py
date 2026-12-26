import http.client
import importlib.util
from pathlib import Path
import sys
import threading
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
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def test_prepares_pdf_without_printing(self):
        worker = types.ModuleType("worker")
        worker.PreparationError = ValueError
        worker.convert_docx = lambda data: b"%PDF-1.7\n" + data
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
        connection.request("POST", protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE})
        with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError)):
            connection.getresponse()
        connection.close()

    def test_worker_failure_is_sanitized(self):
        worker = types.ModuleType("worker")
        worker.PreparationError = ValueError

        def fail(_document):
            raise ValueError("private document details")

        worker.convert_docx = fail
        with patch.dict(sys.modules, {"worker": worker}):
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            connection.request("POST", protocol.PREPARE_PATH, b"docx", {"Content-Type": protocol.DOCX_TYPE})
            response = connection.getresponse()
            self.assertEqual(response.status, 503)
            self.assertNotIn(b"private", response.read())
            connection.close()
