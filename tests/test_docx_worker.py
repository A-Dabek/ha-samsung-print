"""Tests for the fail-closed document preparation interface."""

import importlib.util
from pathlib import Path
import unittest


_SPEC = importlib.util.spec_from_file_location(
    "worker", Path(__file__).resolve().parents[1] / "runtime" / "worker.py"
)
worker = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(worker)


class DocumentWorkerTests(unittest.TestCase):
    def test_preparation_fails_closed_without_confinement(self):
        for document in (b"", b"PK\x03\x04", b"private document contents"):
            with self.subTest(document=document):
                with self.assertRaises(worker.PreparationError) as raised:
                    worker.convert_docx(document)
                self.assertEqual(
                    str(raised.exception), "Document preparation is unavailable"
                )


if __name__ == "__main__":
    unittest.main()
