import ipaddress
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from runtime import addon


_ROUTES = (
    "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
    "eth0 00000000 01201EAC 0003 0 0 0 00000000\n"
    "eth0 00201EAC 00000000 0001 0 0 0 00FEFFFF\n"
)


class StartupTests(unittest.TestCase):
    def test_configured_temp_dir_exists_before_cups_validates_paths(self):
        def validate(args, **_):
            self.assertEqual(args[-1], "-t")
            files = Path(args[args.index("-s") + 1])
            directives = dict(line.split(maxsplit=1) for line in files.read_text().splitlines())
            request_root = Path(directives["RequestRoot"])
            temp_dir = Path(directives["TempDir"])
            self.assertEqual(temp_dir.parent, request_root)
            self.assertTrue(temp_dir.is_dir())
            self.assertEqual(temp_dir.stat().st_mode & 0o777, 0o700)
            return True

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(addon, "command", side_effect=validate) as check, \
             patch.object(addon.subprocess, "Popen"), patch.object(addon.threading, "Thread"):
            addon.Scheduler(Path(directory), "172.30.32.2", "172.30.32.1", "test",
                            "test.local.hass.io")
        check.assert_called_once()

    def test_config_error_reports_specific_failure_without_temporary_path(self):
        root = Path("/tmp/samsung-print-private")
        args = [
            sys.executable, "-c",
            "import sys; sys.stderr.buffer.write(sys.argv[1].encode()); sys.exit(1)",
            f"Unable to create {root}/spool/tmp\x1b\n",
        ]
        with patch.object(addon, "log") as log:
            result = addon.command(
                args, on_failure=lambda code, stderr: addon.report_config_failure(code, stderr, root)
            )
        self.assertIsNone(result)
        self.assertEqual([call.args[0] for call in log.call_args_list], [
            "cupsd -t: kod wyjścia 1.",
            "cupsd -t: Unable to create <katalog CUPS>/spool/tmp",
        ])

    def test_config_error_diagnostics_are_bounded(self):
        with patch.object(addon, "log") as log:
            addon.report_config_failure(1, (b"x" * 305 + b"\n") * 20, Path("/tmp/private"))
        self.assertEqual(log.call_count, 13)
        self.assertEqual(log.call_args.args[0], "cupsd -t: " + "x" * 300)

    def test_config_error_temp_path_is_redacted_before_truncation(self):
        root = Path("/tmp/samsung-print-private")
        stderr = b" " * 4080 + b"\n" + str(root).encode() + b"/spool/tmp"
        with patch.object(addon, "log") as log:
            addon.report_config_failure(1, stderr, root)
        self.assertIn("<katalog CUPS>", log.call_args.args[0])
        self.assertNotIn("/tmp/", log.call_args.args[0])

    def test_gateway_requires_exactly_one_default_route(self):
        self.assertEqual(addon.bridge_route(_ROUTES), ("eth0", ipaddress.IPv4Address("172.30.32.1")))
        for routes in (_ROUTES.splitlines()[0], _ROUTES + _ROUTES.splitlines()[1] + "\n"):
            with self.assertRaises(addon.StartupError):
                addon.bridge_route(routes)

    def test_configuration_error_does_not_expose_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "options.json"
            path.write_text('{"printer_uri":"ipp://hidden:secret@192.168.1.2/ipp/print"}')
            with self.assertRaises(addon.StartupError) as error:
                addon.options(path, [])
            self.assertNotIn("secret", str(error.exception))

    def test_no_printer_does_not_recycle_scheduler(self):
        scheduler = Mock()
        scheduler.local.side_effect = [True, b""]
        scheduler.start_queue.return_value = True
        delays = []

        def clock(seconds):
            delays.append(seconds)
            if len(delays) == 9:
                raise addon.Stopping

        with patch.object(addon, "Scheduler", return_value=scheduler) as make, \
             patch.object(addon, "device_available", side_effect=[False] * 7 + [True]), \
             patch.object(addon, "wait", side_effect=clock), patch.object(addon, "log"):
            with self.assertRaises(addon.Stopping):
                addon.serve(None, None, "test", "test.local.hass.io", "ipp://192.168.1.2/ipp")
        self.assertEqual(delays, [15, 30, 60, 120, 300, 300, 300, addon.POLL, addon.POLL])
        make.assert_called_once()
        scheduler.start_queue.assert_called_once()
        scheduler.close.assert_called_once()

    def test_failed_provisioning_discards_state_before_next_attempt(self):
        first = Mock()
        second = Mock()
        first.start_queue.return_value = False
        addresses = []

        def make(root, *_):
            if addresses:
                self.assertFalse(addresses[0].exists())
                first.close.assert_called_once()
            addresses.append(root)
            return first if len(addresses) == 1 else second

        with patch.object(addon, "Scheduler", side_effect=make), \
             patch.object(addon, "device_available", return_value=True), \
             patch.object(addon, "wait", side_effect=[None, addon.Stopping]), patch.object(addon, "log"):
            with self.assertRaises(addon.Stopping):
                addon.serve(None, None, "test", "test.local.hass.io", "ipp://192.168.1.2/ipp")
        self.assertEqual(len(set(addresses)), 2)
        self.assertTrue(all(not path.exists() for path in addresses))

    def test_never_shares_without_urf(self):
        scheduler = addon.Scheduler.__new__(addon.Scheduler)
        scheduler.env = {}
        scheduler.wait_for_pipeline = Mock(return_value=False)
        scheduler.local = Mock()
        uri = "ipp://192.168.1.2:631/ipp/print"
        with patch.object(addon, "command", return_value=True) as command, patch.object(addon, "log"):
            self.assertFalse(scheduler.start_queue(uri))
        command.assert_called_once()
        scheduler.local.assert_not_called()
        self.assertIn("printer-is-shared=false", command.call_args.args[0])

    def test_waits_for_generated_filter_and_local_pdf(self):
        scheduler = addon.Scheduler.__new__(addon.Scheduler)
        scheduler.alive = Mock()
        scheduler.urf_pipeline = Mock(side_effect=[False, True])
        scheduler.local = Mock(side_effect=[None, True])
        with patch.object(addon.time, "monotonic", return_value=0), \
             patch.object(addon, "wait") as wait:
            self.assertTrue(scheduler.wait_for_pipeline())
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(scheduler.urf_pipeline.call_count, 2)
        self.assertEqual(scheduler.local.call_count, 2)

    def test_rejects_readiness_after_deadline(self):
        scheduler = addon.Scheduler.__new__(addon.Scheduler)
        scheduler.alive = Mock()
        scheduler.urf_pipeline = Mock(return_value=True)
        scheduler.local = Mock(return_value=True)
        with patch.object(addon.time, "monotonic",
                          side_effect=[0, 0, addon.QUEUE_VERIFY_TIMEOUT - 1, addon.QUEUE_VERIFY_TIMEOUT + 1]):
            self.assertFalse(scheduler.wait_for_pipeline())
        scheduler.local.assert_called_once_with("verified", timeout=1)

    def test_checks_the_queues_own_filter_graph(self):
        scheduler = addon.Scheduler.__new__(addon.Scheduler)
        scheduler.env = {}
        scheduler.files_conf = Path("/cups-files.conf")
        with tempfile.TemporaryDirectory() as directory:
            scheduler.ppd = Path(directory) / "queue.ppd"
            scheduler.ppd.write_bytes(b'*cupsFilter2: "image/urf image/urf 100 -"\n')
            with patch.object(addon, "command", side_effect=[b"pdftopdf\n", b"rastertopwg\n"]) as run:
                self.assertFalse(scheduler.urf_pipeline())
                self.assertTrue(scheduler.urf_pipeline())
        arguments = run.call_args.args[0]
        self.assertIn("-e", arguments)
        self.assertIn(f"printer/{addon.QUEUE}", arguments)

    def test_filter_diagnostics_are_fixed_strings(self):
        self.assertIsNone(addon.job_log(b'E [date] [Job 1] Failed to open "private.pdf"'))
        self.assertEqual(addon.job_log(b'E [date] [Job 1] Job stopped due to filter errors: private.pdf'),
                         "Błąd filtra CUPS.")
        for message in (b'Unable to start filter "private" - failed.',
                        b"Unable to convert file 0 to printable format."):
            self.assertEqual(addon.job_log(b"E [date] [Job 1] " + message), "Błąd filtra CUPS.")

    def test_backend_markers_are_exact_and_private(self):
        for marker in (
            b"Samsung backend wrapper started.",
            b"Samsung backend wrapper rejected input.",
            b"Samsung backend returned nonzero.",
            b"Samsung backend returned success; print not confirmed.",
        ):
            with self.subTest(marker=marker):
                prefix = b"W [date] [Job 42] "
                self.assertIsNotNone(addon.job_log(prefix + marker + b"\n"))
                self.assertIsNone(addon.job_log(prefix + marker + b" private.pdf\n"))

    def test_per_invocation_diagnostics_are_redacted_and_not_throttled(self):
        def line(level, job, message):
            return level + b" [date] [Job " + job + b"] " + message + b"\n"

        start = b"Samsung backend wrapper started."
        end = b"Samsung backend returned success; print not confirmed."
        trace = b"".join((
            line(b"W", b"1", start),
            line(b"W", b"2", start),
            line(b"D", b"2", b"Connecting to private-host:631"),
            line(b"D", b"2", b"Create-Job: successful-ok (private)"),
            line(b"W", b"1", end),
            line(b"D", b"2", b"Send-Document: successful-ok (private.pdf)"),
            line(b"W", b"2", end),
            line(b"W", b"3", start),
            line(b"D", b"3", b"Print-Job: client-error-not-possible (secret)"),
            line(b"W", b"3", end),
        ))
        with patch.object(addon, "log") as log:
            addon.scheduler_log(io.BytesIO(trace))
        summaries = [call.args[0] for call in log.call_args_list
                     if call.args[0].startswith("Diagnostyka backendu:")]
        self.assertEqual(len(summaries), 3)
        self.assertIn("operacja=unavailable; status dokumentu=unavailable", summaries[0])
        self.assertIn("operacja=send-document; status dokumentu=success", summaries[1])
        self.assertIn("operacja=print-job; status dokumentu=error", summaries[2])
        self.assertTrue(all("wynik zdalny=unavailable" in item for item in summaries))
        self.assertNotIn("dane początkowe", " ".join(summaries))
        self.assertNotIn("private", " ".join(summaries))
        self.assertNotIn("secret", " ".join(summaries))

    def test_create_only_and_untrusted_or_oversized_lines_are_unavailable(self):
        start = b"W [date] [Job 1] Samsung backend wrapper started.\n"
        end = b"W [date] [Job 1] Samsung backend returned success; print not confirmed.\n"
        trace = (start + b"D [date] [Job 1] Create-Job: successful-ok (private)\n"
                 + b"D [date] [Job 1] completed\n"
                 + b"D [date] [Job 1] Print-Job: successful-ok (" + b"x" * 5000 + b")\n"
                 + end)
        with patch.object(addon, "log") as log:
            addon.scheduler_log(io.BytesIO(trace))
        summaries = [call.args[0] for call in log.call_args_list
                     if call.args[0].startswith("Diagnostyka backendu:")]
        self.assertEqual(len(summaries), 1)
        self.assertIn("operacja=unavailable; status dokumentu=unavailable", summaries[0])

    def test_observation_times_are_relative_per_job_and_bounded(self):
        def line(job, message, level=b"W"):
            return level + b" [private-date] [Job " + job + b"] " + message + b"\n"

        start = b"Samsung backend wrapper started."
        end = b"Samsung backend returned success; print not confirmed."
        trace = b"".join((
            line(b"111", start),
            line(b"222", start),
            line(b"111", b"Connecting to private-host:631", b"D"),
            line(b"222", end),
            line(b"111", b"Connecting to other-private-host:631", b"D"),
            line(b"111", b"Print-Job: server-error-busy (private.pdf)", b"D"),
            line(b"111", b"Send-Document: successful-ok (private.pdf)", b"D"),
            line(b"111", end),
            line(b"333", start),
            line(b"333", end),
            line(b"444", end),
            line(b"555", start),
        ))
        with patch.object(addon.time, "monotonic",
                          side_effect=[100, 101, 102, 103, 104, 105, 106, 110, 200, 4000, 4001, 4002]), \
             patch.object(addon, "log") as log:
            addon.scheduler_log(io.BytesIO(trace))
        summaries = [call.args[0] for call in log.call_args_list
                     if call.args[0].startswith("Diagnostyka backendu:")]
        self.assertEqual(len(summaries), 3)
        self.assertIn("próba połączenia=unavailable; komunikat statusu=unavailable; "
                      "komunikat końcowy=2.000s", summaries[0])
        self.assertIn("operacja=send-document; status dokumentu=success", summaries[1])
        self.assertIn("próba połączenia=2.000s; komunikat statusu=6.000s; "
                      "komunikat końcowy=10.000s", summaries[1])
        self.assertIn("próba połączenia=unavailable; komunikat statusu=unavailable; "
                      "komunikat końcowy=>=3600s", summaries[2])
        for secret in ("private", "111", "222", "333", "444", "555"):
            self.assertNotIn(secret, " ".join(summaries))

    def test_trace_capacity_is_bounded_and_print_job_success_is_recognized(self):
        trace = b"".join(
            b"W [date] [Job %d] Samsung backend wrapper started.\n" % job
            for job in range(addon._TRACE_LIMIT + 1)
        )
        trace += (b"D [date] [Job 16] Print-Job: "
                  b"successful-ok-conflicting-attributes (private)\n"
                  b"W [date] [Job 0] Samsung backend returned success; print not confirmed.\n"
                  b"W [date] [Job 16] Samsung backend returned success; print not confirmed.\n")
        with patch.object(addon, "log") as log:
            addon.scheduler_log(io.BytesIO(trace))
        summaries = [call.args[0] for call in log.call_args_list
                     if call.args[0].startswith("Diagnostyka backendu:")]
        self.assertEqual(len(summaries), 1)
        self.assertIn("operacja=print-job; status dokumentu=success", summaries[0])

    def test_config_preflight_does_not_publish_stderr(self):
        def fail(args, **kwargs):
            kwargs["on_failure"](1, b"private debug output")
            return None

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(addon, "command", side_effect=fail), patch.object(addon, "log") as log:
            with self.assertRaises(addon.StartupError):
                addon.Scheduler(Path(directory), "172.30.32.2", "172.30.32.1", "test",
                                "test.local.hass.io")
        self.assertEqual([call.args[0] for call in log.call_args_list], ["cupsd -t: kod wyjścia 1."])

    def test_job_expiry_does_not_replay_any_job(self):
        connection = Mock()
        connection.getJobs.return_value = {
            1: {"time-at-creation": 1000},
            2: {"time-at-creation": 1000 + addon.JOB_TTL},
        }
        cups = SimpleNamespace(Connection=Mock(return_value=connection), setUser=Mock(), setPasswordCB=Mock())
        with patch.dict("sys.modules", {"cups": cups}), \
             patch.object(addon.time, "time", return_value=1000 + addon.JOB_TTL), \
             patch("builtins.print"):
            self.assertEqual(addon.control("/socket", "expire"), 0)
        connection.cancelJob.assert_called_once_with(1, purge_job=True)
