import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime import worker_sandbox


class SandboxTests(unittest.TestCase):
    def test_chroot_flag_alone_never_allows_document_access(self):
        with patch.dict(os.environ, SAMSUNG_ISOLATION="chroot"), \
                patch.object(os, "geteuid", return_value=42), \
                patch.object(worker_sandbox.ctypes, "CDLL") as library:
            library.return_value.prctl.return_value = 0
            with self.assertRaises(OSError):
                worker_sandbox.confine(Path("/tmp"))

    @unittest.skipIf(os.geteuid() == 0, "document workers require a non-root identity")
    def test_real_worker_restricts_files_and_network_in_disposable_subprocess(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "work").mkdir()
            (root / "outside").write_text("unavailable")
            result = subprocess.run([sys.executable, "-B", __file__, str(root / "work")],
                                    timeout=10, capture_output=True, text=True,
                                    env={"PYTHONPATH": str(Path(__file__).resolve().parents[1])})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    work = Path(sys.argv[1])
    worker_sandbox.confine(work, probe=True)
    (work / "output").write_bytes(b"ok")
    with unittest.TestCase().assertRaises(PermissionError):
        (work.parent / "outside").read_bytes()
    with unittest.TestCase().assertRaises(PermissionError):
        worker_sandbox.socket.socket()
