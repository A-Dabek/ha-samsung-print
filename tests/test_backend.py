import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from runtime.addon import HERE


class BackendTests(unittest.TestCase):
    def run_backend(self, final_type, exit_status, extra_argument=()):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            backend = path / "backend"
            backend.write_text(
                '#!/bin/sh\n[ ! -d "$TMPDIR" ] || exit 99\nprintf "%s\\n" "$DEVICE_URI"\n'
                'cat\nexit "$MOCK_STATUS"\n'
            )
            backend.chmod(0o700)
            wrapper = path / "wrapper"
            wrapper.write_text(
                (HERE / "ipp-once").read_text().replace("/usr/lib/cups/ipp-backend", str(backend))
            )
            return subprocess.run(
                ["sh", str(wrapper), "42", "user", "private.pdf", "1", "", *extra_argument],
                input=b"UNIRAST-test", capture_output=True, timeout=5,
                env={**os.environ, "DEVICE_URI": "ipp://192.168.1.2/ipp/print",
                     "FINAL_CONTENT_TYPE": final_type, "MOCK_STATUS": str(exit_status)},
            )

    def test_only_streams_urf(self):
        for final_type, extra_argument in (("application/pdf", ()), ("image/urf", ("file.ras",))):
            with self.subTest(final_type=final_type, extra_argument=extra_argument):
                result = self.run_backend(final_type, 0, extra_argument)
                self.assertEqual(result.returncode, 5)
                self.assertFalse(result.stdout)
                self.assertEqual(result.stderr, (
                    b"WARNING: Samsung backend wrapper started.\n"
                    b"WARNING: Samsung backend wrapper rejected input.\n"
                ))

    def test_runs_backend_once_and_suppresses_retry_current(self):
        for backend_status, wrapper_status in ((0, 0), (7, 5)):
            with self.subTest(status=backend_status):
                result = self.run_backend("image/urf", backend_status)
                self.assertEqual(result.returncode, wrapper_status)
                self.assertEqual(
                    result.stdout, b"ipp://192.168.1.2/ipp/print?contimeout=30&version=1.0\nUNIRAST-test"
                )
                self.assertNotIn(b"private.pdf", result.stderr)
                self.assertIn(b"WARNING: Samsung backend wrapper started.\n", result.stderr)
                marker = (b"success; print not confirmed." if backend_status == 0
                          else b"nonzero.")
                self.assertIn(marker, result.stderr)

    def test_trial_probes_urf_with_the_same_ipp_version(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            probe = path / "probe"
            probe.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 1\n')
            probe.chmod(0o700)
            wrapper = path / "wrapper"
            wrapper.write_text((HERE / "ipp-once").read_text().replace("/usr/bin/ipptool", str(probe)))
            result = subprocess.run(
                ["sh", str(wrapper), "--check-urf", "ipp://192.168.1.2/ipp/print",
                 str(HERE / "device.test")],
                capture_output=True, timeout=5,
            )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.decode().splitlines(), [
            "-q", "-T", "4", "-V", "1.0", "ipp://192.168.1.2/ipp/print", str(HERE / "device.test"),
        ])
