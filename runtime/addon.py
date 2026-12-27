"""Foreground supervisor for a single, disposable CUPS queue."""

from dataclasses import dataclass
import errno
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
from string import Template
import sys
import tempfile
import threading
import time

if __package__:
    from .uri import validate_printer_uri
else:
    from uri import validate_printer_uri


HERE = Path(__file__).resolve().parent
QUEUE = "Samsung"
QUEUE_PATH = f"/printers/{QUEUE}"
PORT = 631
JOB_TTL = 300
POLL = 15
PROBE_DELAYS = (15, 30, 60, 120, 300)
QUEUE_VERIFY_TIMEOUT = 60
STOP = threading.Event()


class StartupError(Exception):
    """Error whose message is safe for the add-on log."""


class Stopping(Exception):
    pass


def log(message):
    print(message, flush=True)


def wait(seconds):
    if STOP.wait(seconds):
        raise Stopping


def route_address(value):
    return ipaddress.IPv4Address(bytes.fromhex(value)[::-1])


def bridge_route(routes):
    candidates = []
    for row in routes.splitlines()[1:]:
        fields = row.split()
        if len(fields) >= 8 and fields[1] == fields[7] == "00000000":
            flags = int(fields[3], 16)
            if flags & 3 == 3 and not flags & 0x200:
                candidates.append((fields[0], route_address(fields[2])))
    if len(candidates) != 1:
        raise StartupError("Nie można jednoznacznie ustalić bramy sieci dodatku.")
    return candidates[0]


def bridge_network():
    routes = Path("/proc/net/route").read_text()
    interface, gateway = bridge_route(routes)
    addresses = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _, name in socket.if_nameindex():
            request = struct.pack("256s", name.encode())
            try:
                address = fcntl.ioctl(sock, 0x8915, request)[20:24]  # SIOCGIFADDR
                netmask = fcntl.ioctl(sock, 0x891B, request)[20:24]  # SIOCGIFNETMASK
            except OSError as error:
                if error.errno == errno.EADDRNOTAVAIL:
                    continue
                raise
            addresses[name] = ipaddress.IPv4Interface(
                f"{socket.inet_ntoa(address)}/{socket.inet_ntoa(netmask)}"
            )
    own = addresses.get(interface)
    if not own or own.ip.is_loopback or gateway not in own.network or gateway == own.ip:
        raise StartupError("Brama nie należy do sieci interfejsu dodatku.")
    # Include connected routes as well, e.g. on interfaces with extra addresses.
    networks = {item.network for item in addresses.values()}
    for row in routes.splitlines()[1:]:
        fields = row.split()
        if len(fields) >= 8 and fields[2] == "00000000" and int(fields[3], 16) & 1:
            networks.add(ipaddress.IPv4Network(
                (str(route_address(fields[1])), str(route_address(fields[7])))
            ))
    return own.ip, gateway, networks


def hostname_for_cups():
    name = socket.gethostname()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", name):
        raise StartupError("Nieprawidłowa nazwa DNS dodatku.")
    return name, f"{name}.local.hass.io"


def options(path, networks):
    try:
        with path.open(encoding="utf-8") as file:
            configuration = json.load(file)
        if not isinstance(configuration, dict):
            raise ValueError
        return validate_printer_uri(configuration.get("printer_uri"), networks)
    except (OSError, ValueError):
        raise StartupError("Ustaw poprawny printer_uri fizycznej drukarki.") from None


def command(args, *, timeout=10, output=False, env=None, on_failure=None):
    wait(0)
    child = subprocess.Popen(
        args, stdin=subprocess.DEVNULL, env=env,
        stdout=subprocess.PIPE if output else subprocess.DEVNULL,
        stderr=subprocess.PIPE if on_failure is not None else subprocess.DEVNULL,
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            wait(0)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if on_failure is not None:
                    on_failure(None, b"")
                return None
            try:
                stdout, stderr = child.communicate(timeout=min(remaining, 0.25))
                if child.returncode != 0 and on_failure is not None:
                    on_failure(child.returncode, stderr)
                return (stdout if output else True) if child.returncode == 0 else None
            except subprocess.TimeoutExpired:
                continue
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def report_config_failure(code, stderr, root):
    """Report only the config check, before any device or job is configured."""
    if code is None:
        log("cupsd -t: przekroczono limit czasu.")
        return
    log(f"cupsd -t: kod wyjścia {code}.")
    redacted = stderr.replace(os.fsencode(root), b"<katalog CUPS>")
    text = redacted[:4096].decode("utf-8", errors="replace")
    for line in text.splitlines()[:12]:
        safe = "".join(char for char in line if char.isprintable())
        if safe:
            log(f"cupsd -t: {safe[:300]}")


_JOB_LOG = re.compile(rb"^[EW] \[[^\]\r\n]+\] \[Job \d+\] (.*)")
_TRACE_LOG = re.compile(rb"^([DW]) \[[^\]\r\n]+\] \[Job (\d{1,10})\] (.*)\r?\n?$")
_CONNECTING = re.compile(rb"Connecting to \S+:\d+")
_DOCUMENT_REPLY = re.compile(rb"(Print-Job|Send-Document): ([a-z0-9-]+) \(.*\)")
_TRACE_LIMIT = 16
_TRACE_LINE_LIMIT = 4096
_TRACE_TIME_LIMIT = 3600
_PREFLIGHT_FAILED = b"Samsung preflight failed; document not sent."
_LOG_CATEGORIES = {
    b"Samsung backend wrapper started.": "Uruchomiono pośrednik backendu CUPS.",
    b"Samsung backend wrapper rejected input.": "Pośrednik backendu CUPS odrzucił dane wejściowe.",
    b"Samsung backend returned nonzero.": "Backend CUPS zakończył się błędem.",
    _PREFLIGHT_FAILED: "Odczyt IPP przed wydrukiem nieudany; dokument nie został wysłany.",
    b"Samsung backend returned success; print not confirmed.": (
        "Backend CUPS zwrócił sukces; wydruk nie jest potwierdzony."
    ),
    b"Unable to add document to print job.": "Nie potwierdzono wysłania dokumentu; sprawdź drukarkę.",
    b"The printer is not responding.": "Drukarka nie odpowiada.",
    b"The printer is unreachable at this time.": "Drukarka jest nieosiągalna.",
}


def job_log(line):
    match = _JOB_LOG.match(line)
    if not match:
        return None
    message = match[1].rstrip(b"\r\n")
    if (message == b"Filter failed"
            or message.startswith((b"Job stopped due to filter errors",
                                   b'Unable to start filter "'))
            or re.fullmatch(rb"Unable to convert file \d+ to printable format\.", message)):
        return "Błąd filtra CUPS."
    return _LOG_CATEGORIES.get(message)


@dataclass(slots=True)
class _BackendTrace:
    start: float
    connection: float | None = None
    document_marker: float | None = None
    operation: str = "unavailable"
    status: str = "unavailable"


def _trace_elapsed(start, observed):
    if observed is None:
        return "unavailable"
    elapsed = max(0, observed - start)
    if elapsed >= _TRACE_TIME_LIMIT:
        return f">={_TRACE_TIME_LIMIT}s"
    return f"{elapsed:.3f}s"


def scheduler_log(pipe):
    with pipe:
        last = {}
        # CUPS combines filter and backend status; only fixed milestone shapes
        # are projected and no line or job identifier leaves this drain.
        traces = {}
        while line := pipe.readline(_TRACE_LINE_LIMIT + 1):
            if len(line) > _TRACE_LINE_LIMIT or not line.endswith(b"\n"):
                while line and not line.endswith(b"\n"):
                    line = pipe.readline(_TRACE_LINE_LIMIT + 1)
                continue
            now = time.monotonic()
            match = _TRACE_LOG.fullmatch(line)
            if match:
                level, job, text = match.groups()
                if level == b"W" and text == b"Samsung backend wrapper started.":
                    if len(traces) >= _TRACE_LIMIT and job not in traces:
                        traces.pop(next(iter(traces)))
                    traces[job] = _BackendTrace(now)
                elif job in traces:
                    trace = traces[job]
                    if level == b"D" and _CONNECTING.fullmatch(text):
                        if trace.connection is None:
                            trace.connection = now
                    elif level == b"D" and (reply := _DOCUMENT_REPLY.fullmatch(text)):
                        trace.document_marker = now
                        trace.operation = "print-job" if reply[1] == b"Print-Job" else "send-document"
                        status = reply[2]
                        if status in (b"successful-ok", b"successful-ok-ignored-or-substituted-attributes",
                                      b"successful-ok-conflicting-attributes"):
                            trace.status = "success"
                        elif status.startswith((b"client-error-", b"server-error-")):
                            trace.status = "error"
                        else:
                            trace.status = "unavailable"
                    elif level == b"W" and text in (
                            b"Samsung backend wrapper rejected input.",
                            _PREFLIGHT_FAILED,
                        b"Samsung backend returned nonzero.",
                        b"Samsung backend returned success; print not confirmed.",
                    ):
                        log(f"Diagnostyka backendu: operacja={trace.operation}; "
                            f"status dokumentu={trace.status}; "
                            "wynik zdalny=unavailable; czasy od komunikatu startu: "
                            f"próba połączenia={_trace_elapsed(trace.start, trace.connection)}; "
                            f"komunikat statusu={_trace_elapsed(trace.start, trace.document_marker)}; "
                            f"komunikat końcowy={_trace_elapsed(trace.start, now)}.")
                        del traces[job]
            message = job_log(line)
            if message and now - last.get(message, -POLL) >= POLL:
                log(message)
                last[message] = now


def control(socket_path, action, uri=None):
    """Runs only in a time-bounded subprocess; no raw CUPS messages escape."""
    if action == "options":
        from media_probe import probe

        try:
            print(json.dumps(probe(uri, socket_path)))
        except Exception:
            return 1
        return 0
    import cups

    cups.setUser("root")
    cups.setPasswordCB(lambda _: None)
    connection = cups.Connection(host=socket_path)
    attributes = ["document-format-supported", "printer-is-accepting-jobs",
                  "printer-is-shared", "printer-state"]
    if action == "ping":
        connection.getPrinters()
    elif action in ("verified", "ready"):
        queue = connection.getPrinterAttributes(QUEUE, requested_attributes=attributes)
        if "application/pdf" not in queue.get("document-format-supported", []):
            return 1
        if action == "ready" and not (
            queue.get("printer-is-shared") and queue.get("printer-is-accepting-jobs")
            and queue.get("printer-state") in (3, 4)
        ):
            return 1
    elif action == "expire":
        jobs = connection.getJobs(requested_attributes=["time-at-creation"])
        now = time.time()
        for job, attrs in jobs.items():
            created = attrs.get("time-at-creation")
            if not isinstance(created, int) or now - created >= JOB_TTL:
                try:
                    connection.cancelJob(job, purge_job=True)
                    print("expired")
                except cups.IPPError as error:
                    # Completion can remove the job between Get-Jobs and Cancel-Job.
                    if error.args[0] not in (cups.IPP_NOT_FOUND, cups.IPP_NOT_POSSIBLE):
                        raise
    else:
        raise ValueError("invalid action")
    return 0


class Scheduler:
    def __init__(self, root, address, gateway, hostname, fqdn):
        for directory in ("etc", "cache", "run", "tls"):
            (root / directory).mkdir()
        request_root = root / "spool"
        temp_dir = request_root / "tmp"
        # CUPS first requires explicit paths to exist, then sets the spool modes.
        request_root.mkdir(mode=0o700)
        temp_dir.mkdir(mode=0o700)
        self.root = root
        self.socket = root / "run" / "cups.sock"
        self.ppd = root / "etc" / "ppd" / f"{QUEUE}.ppd"
        self.files_conf = root / "etc" / "cups-files.conf"
        conf = root / "etc" / "cupsd.conf"
        tokens = dict(address=address, gateway=gateway, port=PORT, hostname=hostname,
                      fqdn=fqdn, socket=self.socket, queue_path=QUEUE_PATH, root=root,
                      job_ttl=JOB_TTL, request_root=request_root, temp_dir=temp_dir)
        for path in (conf, self.files_conf):
            template = Template((HERE / f"{path.name}.in").read_text())
            path.write_text(template.substitute(tokens))
            path.chmod(0o600)
        self.env = {**os.environ, "LC_ALL": "C", "CUPS_SERVER": str(self.socket), "HOME": str(root)}
        args = ["/usr/sbin/cupsd", "-c", str(conf), "-s", str(self.files_conf)]
        if not command([*args, "-t"], env=self.env,
                       on_failure=lambda code, _stderr: report_config_failure(code, b"", root)):
            raise StartupError("Konfiguracja CUPS nie przeszła cupsd -t.")
        wait(0)
        self.process = subprocess.Popen(
            [*args, "-f"], env=self.env, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.logger = threading.Thread(target=scheduler_log, args=(self.process.stderr,), daemon=True)
        self.logger.start()

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        # CUPS shuts down its own filter groups. After a fatal serving error,
        # the container also exits, which is the boundary for orphaned children.
        self.logger.join(timeout=1)

    def alive(self):
        if self.process.poll() is not None:
            raise StartupError("Proces CUPS zakończył działanie.")

    def local(self, action, *, output=False, timeout=10):
        self.alive()
        return command([sys.executable, "-B", str(HERE / "addon.py"),
                        "--control", str(self.socket), action], env=self.env, output=output,
                       timeout=timeout)

    def media_defaults(self, uri):
        self.alive()
        data = command([sys.executable, "-B", str(HERE / "addon.py"),
                        "--control", str(self.socket), "options", uri],
                       env=self.env, output=True, timeout=10)
        if data is None or len(data) > 4096:
            raise ValueError("Paper settings unavailable")
        return json.loads(data)

    def start_queue(self, uri):
        # Creation stays unshared. CUPS generates the everywhere PPD itself.
        lpadmin = ["/usr/sbin/lpadmin", "-p", QUEUE]
        if not command([*lpadmin, "-v", uri, "-m", "everywhere",
                        "-o", "printer-is-shared=false", "-o", "printer-error-policy=abort-job"],
                       env=self.env, timeout=60):
            return False
        if not self.wait_for_pipeline():
            log("Kolejka nie ma potwierdzonej ścieżki PDF → URF.")
            return False
        # Enable locally first, then expose the verified queue in one final operation.
        for args in (["/usr/sbin/cupsenable", QUEUE], ["/usr/sbin/cupsaccept", QUEUE],
                     [*lpadmin, "-o", "printer-is-shared=true"]):
            if not command(args, env=self.env):
                raise StartupError("Nie udało się bezpiecznie udostępnić kolejki CUPS.")
        if not self.local("ready"):
            raise StartupError("CUPS nie potwierdził gotowości kolejki.")
        return True

    def wait_for_pipeline(self):
        deadline = time.monotonic() + QUEUE_VERIFY_TIMEOUT
        pipeline_ok = False
        while (remaining := deadline - time.monotonic()) > 0:
            self.alive()
            pipeline_ok = pipeline_ok or self.urf_pipeline(timeout=min(10, remaining))
            remaining = deadline - time.monotonic()
            if pipeline_ok and remaining > 0 and self.local("verified", timeout=min(10, remaining)):
                return time.monotonic() <= deadline
            wait(min(2, max(0, deadline - time.monotonic())))
        return False

    def urf_pipeline(self, *, timeout=10):
        if not self.ppd.is_file():
            return False
        ppd = self.ppd.read_bytes()
        if not re.search(rb'(?m)^\*cupsFilter2: "image/urf image/urf \d+ -"\r?$', ppd):
            return False
        filters = command(
            ["/usr/sbin/cupsfilter", "--list-filters", "-c", str(self.files_conf),
             "-e", "-d", QUEUE, "-p", str(self.ppd), "-i", "application/pdf",
             "-m", f"printer/{QUEUE}", "/dev/null"], env=self.env, output=True, timeout=timeout,
        )
        return filters is not None and filters.splitlines()[-1:] == [b"rastertopwg"]


def device_available(uri):
    return command(
        ["/bin/sh", str(HERE / "check-urf"), uri],
        timeout=8,
    ) is not None


def serve(address, gateway, hostname, fqdn, uri):
    failures = 0
    while True:
        # The mount is per container and job state is never loaded from /data.
        with tempfile.TemporaryDirectory(prefix="samsung-print-", dir="/tmp") as directory:
            root = Path(directory)
            root.chmod(0o711)  # CUPS filters run as lp and traverse the private tree.
            scheduler = Scheduler(root, address, gateway, hostname, fqdn)
            try:
                if not any(scheduler.local("ping") or wait(1)
                           for _ in range(6)):
                    raise StartupError("Gniazdo lokalne CUPS nie jest gotowe.")
                while not device_available(uri):
                    scheduler.alive()
                    log("Brak odpowiedzi IPP lub obsługi URF; ponawiam odczyt możliwości.")
                    wait(PROBE_DELAYS[min(failures, len(PROBE_DELAYS) - 1)])
                    failures += 1
                if not scheduler.start_queue(uri):
                    log("Nie udało się utworzyć kolejki driverless; ponawiam odczyt możliwości.")
                else:
                    log(f"Gotowa kolejka: ipp://{fqdn}:{PORT}{QUEUE_PATH}")
                    api = None
                    try:
                        try:
                            import prepare_api
                            import worker
                            worker.configure()
                            api = prepare_api.start(address, gateway, lambda: scheduler.media_defaults(uri))
                        except (ImportError, OSError, KeyError, subprocess.TimeoutExpired):
                            log("Przygotowanie dokumentów jest niedostępne.")
                        while True:
                            wait(POLL)
                            result = scheduler.local("expire", output=True)
                            if result is None:
                                raise StartupError("Utracono kontrolę nad kolejką CUPS.")
                            if result:
                                log("Usunięto przeterminowane zadanie; sprawdź wynik przy drukarce.")
                    finally:
                        if api is not None:
                            prepare_api.close(*api)
            finally:
                scheduler.close()
        wait(PROBE_DELAYS[min(failures, len(PROBE_DELAYS) - 1)])
        failures += 1


def main():
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: STOP.set())
    try:
        address, gateway, networks = bridge_network()
        hostname, fqdn = hostname_for_cups()
        uri = options(Path("/data/options.json"), networks)
        serve(address, gateway, hostname, fqdn, uri)
    except Stopping:
        return 0
    except StartupError as error:
        log(str(error))
    except (OSError, ValueError, KeyError):
        log("Nie udało się przygotować sieci lub stanu tymczasowego dodatku.")
    return 1


if __name__ == "__main__":
    if len(sys.argv) in (4, 5) and sys.argv[1] == "--control":
        sys.exit(control(sys.argv[2], sys.argv[3], *sys.argv[4:]))
    sys.exit(main())
