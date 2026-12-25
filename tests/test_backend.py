import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from runtime.addon import HERE


class BackendTests(unittest.TestCase):
    def run_backend(self, final_type, exit_status, extra_argument=(), *, probe_status=0):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            probe_marker = path / "probe-called"
            ipptool = path / "ipptool"
            ipptool.write_text(
                '#!/bin/sh\n'
                '[ ! -e "$PROBE_MARKER" ] || exit 98\n'
                ': > "$PROBE_MARKER"\n'
                '[ "$*" = "-q -T 4 -V 2.0 $DEVICE_URI /opt/ha-samsung-print/device.test" ] || exit 99\n'
                'if IFS= read -r sample; then exit 99; fi\n'
                'printf "raw probe output\\n"\n'
                'printf "private host\\n" >&2\n'
                'exit "$PROBE_STATUS"\n'
            )
            ipptool.chmod(0o700)
            check = path / "check-urf"
            check.write_text((HERE / "check-urf").read_text().replace("/usr/bin/ipptool", str(ipptool)))
            backend = path / "backend"
            backend.write_text(
                '#!/bin/sh\n[ -e "$PROBE_MARKER" ] && [ ! -d "$TMPDIR" ] || exit 99\n'
                'printf "%s\\n" "$DEVICE_URI"\n'
                'cat\nexit "$MOCK_STATUS"\n'
            )
            backend.chmod(0o700)
            wrapper = path / "wrapper"
            wrapper.write_text(
                (HERE / "ipp-once").read_text().replace("/usr/lib/cups/ipp-backend", str(backend))
                .replace("/opt/ha-samsung-print/check-urf", str(check))
            )
            result = subprocess.run(
                ["sh", str(wrapper), "42", "user", "private.pdf", "1", "", *extra_argument],
                input=b"UNIRAST-test", capture_output=True, timeout=5,
                env={**os.environ, "DEVICE_URI": "ipp://192.168.1.2/ipp/print",
                      "FINAL_CONTENT_TYPE": final_type, "MOCK_STATUS": str(exit_status),
                      "PROBE_MARKER": str(probe_marker), "PROBE_STATUS": str(probe_status)},
            )
            return result, probe_marker.exists()

    def test_only_streams_urf(self):
        for final_type, extra_argument in (("application/pdf", ()), ("image/urf", ("file.ras",))):
            with self.subTest(final_type=final_type, extra_argument=extra_argument):
                result, probed = self.run_backend(final_type, 0, extra_argument)
                self.assertFalse(probed)
                self.assertEqual(result.returncode, 5)
                self.assertFalse(result.stdout)
                self.assertEqual(result.stderr, (
                    b"WARNING: Samsung backend wrapper started.\n"
                    b"WARNING: Samsung backend wrapper rejected input.\n"
                ))

    def test_runs_backend_once_and_suppresses_retry_current(self):
        for backend_status, wrapper_status in ((0, 0), (7, 5)):
            with self.subTest(status=backend_status):
                result, probed = self.run_backend("image/urf", backend_status)
                self.assertTrue(probed)
                self.assertEqual(result.returncode, wrapper_status)
                self.assertEqual(
                    result.stdout, b"ipp://192.168.1.2/ipp/print?contimeout=30\nUNIRAST-test"
                )
                self.assertNotIn(b"private.pdf", result.stderr)
                self.assertNotIn(b"private host", result.stderr)
                self.assertIn(b"WARNING: Samsung backend wrapper started.\n", result.stderr)
                marker = (b"success; print not confirmed." if backend_status == 0
                          else b"nonzero.")
                self.assertIn(marker, result.stderr)

    def test_failed_probe_does_not_send_document(self):
        result, probed = self.run_backend("image/urf", 0, probe_status=1)
        self.assertTrue(probed)
        self.assertEqual(result.returncode, 5)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, (
            b"WARNING: Samsung backend wrapper started.\n"
            b"WARNING: Samsung preflight failed; document not sent.\n"
        ))
