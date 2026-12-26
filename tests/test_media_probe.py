import importlib.util
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "runtime"),
                               str(ROOT / "custom_components/ha_samsung_ipp_print"), *sys.path]):
    import media_probe
    import addon


def attr(tag, name, value):
    return bytes([tag]) + len(name).to_bytes(2, "big") + name + len(value).to_bytes(2, "big") + value


class Response:
    status = 200

    def __init__(self, data):
        self.data = data
        self.headers = self

    def get_content_type(self):
        return "application/ipp"

    def read(self, _limit):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class Connection:
    def __init__(self, data):
        self.data = data

    def request(self, *args):
        self.request_args = args

    def getresponse(self):
        return Response(self.data)

    def close(self):
        pass


class ProbeTests(unittest.TestCase):
    def test_subprocess_failure_is_not_a_successful_empty_measurement(self):
        output = io.StringIO()
        with patch.dict(sys.modules, {"media_probe": media_probe}), \
             patch.object(media_probe, "probe", side_effect=ValueError("private")), \
             contextlib.redirect_stdout(output):
            self.assertEqual(addon.control("/socket", "options", "ipp://printer"), 1)
        self.assertEqual(output.getvalue(), "")
        scheduler = addon.Scheduler.__new__(addon.Scheduler)
        scheduler.socket = "/socket"
        scheduler.env = {}
        with patch.object(scheduler, "alive"), patch.object(addon, "command", return_value=None):
            with self.assertRaises(ValueError):
                scheduler.media_defaults("ipp://printer")

    def test_validated_printer_group_and_tags(self):
        prefix = b"\x02\x00\x00\x00\x00\x00\x00\x01\x04"
        data = prefix + attr(0x44, b"media-default", b"iso_a4_210x297mm") + b"\x03"
        connection = Connection(data)
        snapshot = media_probe.snapshot(connection, "ipp://example/printer", "/printer")
        self.assertEqual(snapshot["media-default"], ["iso_a4_210x297mm"])
        self.assertEqual(connection.request_args[0:2], ("POST", "/printer"))
        for invalid in (data[:4] + b"\x00\x00\x00\x02" + data[8:],
                        data.replace(b"\x04\x44", b"\x04\x42"),
                        data.replace(b"\x01\x04", b"\x01\x02")):
            with self.assertRaises(ValueError):
                media_probe.snapshot(Connection(invalid), "ipp://example/printer", "/printer")

    def test_queries_physical_and_queue_separately(self):
        with patch.object(media_probe, "snapshot", side_effect=[{}, {}]) as snapshot:
            self.assertEqual(media_probe.probe("ipp://192.0.2.1/ipp/print", "/tmp/cups.sock"),
                             {"media_default": None, "sides_default": None})
            self.assertEqual(snapshot.call_args_list[0].args[2], "/ipp/print")
            self.assertEqual(snapshot.call_args_list[1].args[2], "/printers/Samsung")
