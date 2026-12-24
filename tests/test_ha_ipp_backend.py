import importlib.util
from pathlib import Path
import unittest


PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components/ha_samsung_ipp_print/ipp_wire.py"
)
spec = importlib.util.spec_from_file_location("ipp_wire", PATH)
ipp_wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ipp_wire)


class IppWireTests(unittest.TestCase):
    def test_print_header_is_single_pdf_print_job(self):
        header = ipp_wire.build_print_job("ipp://addon.local.hass.io:631/printers/Samsung")
        self.assertEqual(header[:8], b"\x02\x00\x00\x02\x00\x00\x00\x01")
        self.assertIn(b"application/pdf", header)
        self.assertTrue(header.endswith(b"\x03"))

    def test_job_operations_and_range(self):
        for operation in (8, 9):
            request = ipp_wire.build_job_request(operation, "ipp://queue", 42)
            self.assertEqual(int.from_bytes(request[2:4], "big"), operation)
            self.assertIn(b"job-id\x00\x04\x00\x00\x00*", request)
        for job_id in (0, -1, 2**31, True):
            with self.assertRaises(ValueError):
                ipp_wire.build_job_request(8, "ipp://queue", job_id)

    def test_probe_is_read_only(self):
        probe = ipp_wire.build_printer_probe("ipp://queue")
        self.assertEqual(int.from_bytes(probe[2:4], "big"), 11)
        self.assertIn(b"printer-state", probe)
