"""Worker boundary tests; Writer execution itself requires the add-on image."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch


_ROOT = Path(__file__).resolve().parents[1]
_PROTOCOL = importlib.util.spec_from_file_location(
    "prepare_protocol", _ROOT / "custom_components/ha_samsung_ipp_print/prepare_protocol.py"
)
protocol = importlib.util.module_from_spec(_PROTOCOL)
_PROTOCOL.loader.exec_module(protocol)
_SPEC = importlib.util.spec_from_file_location(
    "worker", _ROOT / "runtime/worker.py"
)
worker = importlib.util.module_from_spec(_SPEC)
with patch.dict(sys.modules, {"prepare_protocol": protocol}):
    _SPEC.loader.exec_module(worker)


class DocumentWorkerTests(unittest.TestCase):
    def setUp(self):
        account = types.SimpleNamespace(pw_uid=42, pw_gid=42)
        fake_account = patch.object(worker.pwd, "getpwnam", return_value=account)
        fake_chown = patch.object(worker.os, "chown")
        self.addCleanup(fake_account.stop)
        self.addCleanup(fake_chown.stop)
        fake_account.start()
        fake_chown.start()

    def test_preparation_fails_closed_without_confinement(self):
        with patch.object(worker, "_run_isolated", return_value=2):
            with self.assertRaisesRegex(worker.PreparationError, "^Document preparation is unavailable$"):
                worker.convert_docx(b"private document contents")

    def test_child_failure_logs_only_the_failed_stage(self):
        sandbox = types.SimpleNamespace(confine=lambda root: None)
        docx = types.SimpleNamespace(validate_docx=lambda path: None)

        def run(args, **kwargs):
            if args[0] == worker.WRITER:
                Path(args[-1]).with_suffix(".pdf").write_bytes(b"%PDF-test")
            else:
                raise OSError("private pdf metadata")

        with patch.dict(sys.modules, {"worker_sandbox": sandbox, "docx": docx}), \
                patch.object(worker, "_run_isolated", side_effect=lambda root, *_: worker._convert_child(root)), \
                patch.object(worker.subprocess, "run", side_effect=run):
            for name in ("pdfinfo", "writer", "validation", "confinement"):
                if name == "writer":
                    worker.subprocess.run.side_effect = OSError("private path")
                elif name == "validation":
                    docx.validate_docx = unittest.mock.Mock(side_effect=ValueError("private XML"))
                elif name == "confinement":
                    sandbox.confine = unittest.mock.Mock(side_effect=OSError("private directory"))
                with self.assertLogs("worker", level="WARNING") as logs, self.assertRaises(worker.PreparationError):
                    worker.convert_docx(b"private document")
                self.assertEqual(logs.output, [f"WARNING:worker:prepare: {name}"])

    def test_only_named_pdf_survives_temporary_work_directory(self):
        locations = []

        def fake_child(root, _account, _stop):
            locations.append(root)
            self.assertEqual((root / "input.docx").read_bytes(), b"private")
            (root / "input.pdf").write_bytes(b"%PDF-1.6\nresult")
            return 0

        with patch.object(worker, "_run_isolated", side_effect=fake_child):
            self.assertEqual(worker.convert_docx(b"private"), b"%PDF-1.6\nresult")
        self.assertFalse(locations[0].exists())

    def test_timeout_and_empty_input_cannot_return_pdf(self):
        with patch.object(worker, "_run_isolated", side_effect=subprocess.TimeoutExpired("worker", 1)) as run:
            with self.assertRaisesRegex(worker.PreparationError, "timed out"):
                worker.convert_docx(b"private")
            with self.assertRaisesRegex(worker.PreparationError, "empty"):
                worker.convert_docx(b"")
            self.assertEqual(run.call_count, 1)

    def test_page_count_and_encryption_are_bounded(self):
        self.assertEqual(worker._validate_pdf_info(b"Pages: 12\nEncrypted: no\n"), 12)
        for info in (b"Pages: 0\nEncrypted: no\n", b"Pages: 101\nEncrypted: no\n", b"Pages: 1\nEncrypted: yes\n"):
            with self.assertRaises(ValueError):
                worker._validate_pdf_info(info)


if __name__ == "__main__":
    unittest.main()
