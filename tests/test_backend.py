import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from runtime.addon import HERE


class BackendTests(unittest.TestCase):
    def run_backend(self, final_type, exit_status, extra_argument=(), *, probe_status=0,
                    uri="ipp://192.168.1.2/ipp/print", real_sender=False, data=b"UNIRAST-test"):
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
            backend = path / "sender.py"
            backend.write_text(
                'import os, sys\n'
                'with open(os.environ["PROBE_MARKER"], "r+b") as marker:\n'
                '    marker.seek(0, 2)\n'
                '    marker.write(sys.stdin.buffer.read())\n'
                'sys.exit(int(os.environ["MOCK_STATUS"]))\n'
            )
            wrapper = path / "wrapper"
            wrapper.write_text(
                (HERE / "ipp-once").read_text().replace(
                    "/opt/ha-samsung-print/send_urf.py", str(HERE / "send_urf.py" if real_sender else backend))
                .replace("/opt/ha-samsung-print/check-urf", str(check))
            )
            result = subprocess.run(
                ["sh", str(wrapper), "42", "user", "private.pdf", "1", "", *extra_argument],
                input=data, capture_output=True, timeout=5,
                env={**os.environ, "DEVICE_URI": uri, "TMPDIR": directory,
                      "PYTHONPATH": str(HERE.parent / "custom_components/ha_samsung_ipp_print"),
                      "FINAL_CONTENT_TYPE": final_type, "MOCK_STATUS": str(exit_status),
                      "PROBE_MARKER": str(probe_marker), "PROBE_STATUS": str(probe_status)},
            )
            self.assertEqual(list(path.glob("*.urf")), [])
            if probe_marker.exists() and not real_sender:
                self.assertEqual(probe_marker.read_bytes(), b"" if probe_status else data)
            return result, probe_marker.exists()

    def test_only_accepts_urf_from_stdin(self):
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
                self.assertFalse(result.stdout)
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

    def test_empty_input_never_reaches_printer(self):
        result, probed = self.run_backend("image/urf", 0, data=b"")
        self.assertFalse(probed)
        self.assertEqual(result.returncode, 5)

    def test_http_length_and_no_replay_after_lost_reply(self):
        requests = []
        data = b"UNIRAST\0" + bytes(range(256)) * 300

        class Printer(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                requests.append((self.headers, body))
                self.close_connection = True
                if drop and len(requests) == 1:
                    return
                reply = body[:2] + b"\0\0" + body[4:8] + body[8:body.index(b"\x45\0\x0bprinter-uri")] + b"\x03"
                self.send_response_only(200)
                self.send_header("Content-Type", "application/ipp")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        with HTTPServer(("127.0.0.1", 0), Printer) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for drop in (False, True):
                    requests.clear()
                    result, _ = self.run_backend(
                        "image/urf", 0, real_sender=True, data=data,
                        uri=f"ipp://127.0.0.1:{server.server_port}/ipp/print")
                    self.assertEqual(len(requests), 1)
                    headers, body = requests[0]
                    self.assertNotIn("Transfer-Encoding", headers)
                    self.assertNotIn("Expect", headers)
                    self.assertEqual(headers["Connection"], "close")
                    self.assertEqual(int(headers["Content-Length"]), len(body))
                    self.assertEqual(body[:4], b"\x02\0\0\x02")
                    self.assertTrue(body.endswith(b"image/urf\x03" + data))
                    self.assertEqual(result.returncode, 5 if drop else 0, result.stderr)
            finally:
                server.shutdown()
                worker.join()
