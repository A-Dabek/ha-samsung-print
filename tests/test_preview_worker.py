"""Synthetic preview worker tests; no converter is started."""

from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zlib

from test_docx_worker import worker

HERE = Path(__file__).resolve().parent


def chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data)))


def png(width=1, height=1):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = (b"\0" + b"\0" * (width * 3)) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class PreviewTests(unittest.TestCase):
    def setUp(self):
        account = types.SimpleNamespace(pw_uid=42, pw_gid=42)
        self.account = patch.object(worker.pwd, "getpwnam", return_value=account)
        self.chown = patch.object(worker.os, "chown")
        self.account.start()
        self.chown.start()
        self.addCleanup(self.account.stop)
        self.addCleanup(self.chown.stop)
        real_temp = tempfile.TemporaryDirectory
        self.temp = patch.object(
            worker.tempfile, "TemporaryDirectory",
            side_effect=lambda **kwargs: real_temp(prefix=kwargs["prefix"], dir=HERE),
        )
        self.temp.start()
        self.addCleanup(self.temp.stop)

    def test_exact_input_and_cleanup(self):
        source = b"%PDF-1.7\nsynthetic\x00exact"
        locations = []
        stop = types.SimpleNamespace(is_set=lambda: False)

        def child(root, account, received_stop, operation):
            locations.append(root)
            self.assertIs(received_stop, stop)
            self.assertEqual(operation, "--preview")
            self.assertEqual((root / "input.pdf").read_bytes(), source)
            self.assertEqual((root / "page").read_bytes(), b"2")
            (root / "info").write_bytes(b"Pages: 3\nEncrypted: no\n")
            (root / "preview.png").write_bytes(png())
            return 0

        with patch.object(worker, "_run_isolated", side_effect=child):
            self.assertEqual(worker.render_preview(source, 2, stop=stop), (png(), 3))
        self.assertFalse(locations[0].exists())

    def test_invalid_requests_never_dispatch(self):
        with patch.object(worker, "_run_isolated") as run:
            for data, page in ((b"", 1), (b"bad", 1), (b" \n%PDF-x", 1), (b"%PDF-x", 0),
                               (b"%PDF-x", 101), (b"%PDF-x", True),
                               (b"%PDF-x", "1")):
                with self.assertRaises(worker.PreparationError):
                    worker.render_preview(data, page)
            run.assert_not_called()

    def test_parent_rejects_oversized_or_missing_header_from_successful_child(self):
        for image in (png(1281), b"\x89PNG\r\n\x1a\n"):
            def child(root, account, stop, operation):
                (root / "info").write_bytes(b"Pages: 1\nEncrypted: no\n")
                (root / "preview.png").write_bytes(image)
                return 0

            with patch.object(worker, "_run_isolated", side_effect=child):
                with self.assertRaises(worker.PreparationError):
                    worker.render_preview(b"%PDF-x", 1)

    def test_failure_and_timeout_are_sanitized(self):
        for result in (2, 1, subprocess.TimeoutExpired("private", 1)):
            with patch.object(worker, "_run_isolated", side_effect=(
                    result if isinstance(result, Exception) else None),
                    return_value=result):
                with self.assertRaises(worker.PreparationError) as error:
                    worker.render_preview(b"%PDF-private", 1)
                self.assertNotIn("private", str(error.exception))

    def test_metadata_and_png_validation(self):
        self.assertEqual(worker._validate_pdf_info(b"Pages: 100\nEncrypted: no\n"), 100)
        for info in (b"Pages: 0\nEncrypted: no\n", b"Pages: 101\nEncrypted: no\n",
                     b"Pages: 1\nPages: 2\nEncrypted: no\n",
                     b"Pages: 1\nEncrypted: yes\n"):
            with self.assertRaises(ValueError):
                worker._validate_pdf_info(info)
        worker._validate_png(png())
        for image in (b"bad", png()[:-1], png(1281), png() + b"x",
                      png()[:20] + b"bad" + png()[23:]):
            with self.assertRaises(ValueError):
                worker._validate_png(image)

    def test_child_confines_before_pdfinfo_and_renders_selected_page(self):
        with tempfile.TemporaryDirectory(prefix="child-", dir=HERE) as name:
            root = Path(name)
            (root / "page").write_text("2", encoding="ascii")
            (root / "input.pdf").write_bytes(b"%PDF-synthetic")
            calls = []

            def run(args, **kwargs):
                calls.append(args)
                if args[0] == worker.PDFINFO:
                    kwargs["stdout"].write(b"Pages: 3\nEncrypted: no\n")
                else:
                    (root / "preview.png").write_bytes(png())

            sandbox = types.ModuleType("worker_sandbox")
            sandbox.confine = lambda path: calls.append(("confine", path))
            with patch.dict(sys.modules, {"worker_sandbox": sandbox}):
                with patch.object(worker.subprocess, "run", side_effect=run):
                    self.assertEqual(worker._preview_child(root), 0)
            self.assertEqual(calls[0], ("confine", root))
            self.assertEqual(calls[1][0], worker.PDFINFO)
            self.assertEqual(calls[2][1:8],
                             ["-f", "2", "-l", "2", "-singlefile", "-scale-to", "1280"])


if __name__ == "__main__":
    unittest.main()
