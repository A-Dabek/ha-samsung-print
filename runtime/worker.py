"""Local, disposable Office conversion. This module cannot submit a print job."""

from contextlib import contextmanager
from enum import IntEnum
import logging
import os
from pathlib import Path
import pwd
import re
import signal
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import zlib

from prepare_protocol import MAX_DOCUMENT_BYTES, MAX_PAGES, MAX_PREVIEW_BYTES, PNG_SIGNATURE

WORKER_TIMEOUT = 35
JAIL = Path("/opt/samsung-docs")
_use_jail = False
OFFICE = Path("/usr/lib/libreoffice/program")
WRITER = str(OFFICE / "soffice.bin")
PDFINFO = "/usr/bin/pdfinfo"
PDFTOPPM = "/usr/bin/pdftoppm"
MAX_PREVIEW_EDGE = 1280
_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  </item>
</oor:items>
"""


class Failure(IntEnum):
    WORKER = 1
    CONFINEMENT = 2
    VALIDATION = 3
    WRITER = 4
    PDFINFO = 5
    RENDER = 6
    TIMEOUT = 7
    LAYOUT = 8


class PreparationError(Exception):
    """A fixed, safe failure suitable for reporting without document details."""

    def __init__(self, message, code=Failure.WORKER):
        super().__init__(message)
        try:
            reason = Failure(code)
        except ValueError:
            reason = Failure.WORKER
        logging.getLogger(__name__).warning("prepare: %s", reason.name.lower())


def _read_regular(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise ValueError("Invalid worker output")
        data = handle.read(maximum + 1)
        if len(data) != info.st_size or len(data) > maximum:
            raise ValueError("Invalid worker output")
    return data


@contextmanager
def _workspace():
    if not _use_jail:
        with tempfile.TemporaryDirectory(prefix="samsung-doc-", dir="/tmp") as name:
            yield Path(name)
        return
    # The API admits one worker. Never reuse an earlier writable directory.
    root = JAIL / "work"
    root.mkdir(mode=0o700)
    try:
        (root / "null").touch(mode=0o600)
        yield root
    finally:
        shutil.rmtree(root)


def configure(*, jail_only=False):
    """Run a document-free worker under the actual host's kernel policy."""
    global _use_jail
    account = pwd.getpwnam("samsung-docs")
    if (JAIL / "work").exists():
        shutil.rmtree(JAIL / "work")
    for mode in (("chroot",) if jail_only else ("landlock", "chroot")):
        _use_jail = mode == "chroot"
        with _workspace() as root:
            os.chown(root, account.pw_uid, account.pw_gid)
            code = _run_isolated(root, account, None, "--probe")
        print(f"prepare: isolation={mode} probe={code}", flush=True)
        if not code:
            return
    raise OSError("No working document sandbox")


@contextmanager
def _writer_random():
    # chroot has no devtmpfs. Keep the FIFO in the root-owned dev directory;
    # only the parent writes, and closing the descriptor discards unused bytes.
    path = JAIL / "dev/urandom"
    if path.is_fifo():  # interrupted previous conversion
        path.unlink()
    os.mkfifo(path, 0o600)
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            os.fchmod(fd, 0o444)
            os.write(fd, os.urandom(4096))
            yield fd
        finally:
            os.close(fd)
    finally:
        path.unlink()


def _run_isolated(root, account, stop, operation="--docx"):
    if _use_jail and operation == "--docx":
        with _writer_random() as fd:
            return _run_child(root, account, stop, operation, fd)
    return _run_child(root, account, stop, operation, None)


def _run_child(root, account, stop, operation, random_fd):
    home = Path("/work") if _use_jail else root
    env = {
        "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(home),
        "TMPDIR": str(home), "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_CONFIG_HOME": str(home / "config"), "XDG_RUNTIME_DIR": str(home),
        "SAL_USE_VCLPLUGIN": "svp",
    }
    args = [sys.executable, "-B", str(Path(__file__).resolve()), operation]
    identity = dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    if _use_jail:
        # GNU chroot changes root and drops all group/user privileges before
        # executing Python. No host directory descriptors enter the worker.
        env["SAMSUNG_ISOLATION"] = "chroot"
        args = ["/usr/sbin/chroot", f"--userspec={account.pw_uid}:{account.pw_gid}",
                f"--groups={account.pw_gid}", str(JAIL), *args]
        identity = {}
        os.chown(root / "null", account.pw_uid, account.pw_gid)
    diagnostics = operation == "--probe" or (
        operation == "--docx" and os.environ.get("SAMSUNG_BUILD_CHECK") == "1"
    )
    proc = subprocess.Popen(
        args, cwd="/" if _use_jail else root, env=env, **identity,
        start_new_session=True, umask=0o077, stdin=subprocess.DEVNULL,
        stdout=None if operation == "--probe" else subprocess.DEVNULL,
        stderr=None if diagnostics else subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + WORKER_TIMEOUT
        while True:
            elapsed = deadline - time.monotonic()
            if elapsed <= 0 or (stop is not None and stop.is_set()):
                raise subprocess.TimeoutExpired(proc.args, WORKER_TIMEOUT)
            try:
                return proc.wait(timeout=min(0.25, elapsed))
            except subprocess.TimeoutExpired:
                if random_fd is not None:
                    try:
                        os.write(random_fd, os.urandom(4096))
                    except BlockingIOError:
                        pass  # FIFO already full
                continue
    finally:
        # Also terminate any converter helper left behind by a crash/timeout.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def convert_docx(document: bytes, *, stop=None) -> bytes:
    return _prepare_pdf(document, stop)


def layout_pdf(document, layout, *, stop=None):
    return _prepare_pdf(document, stop, layout)


def _prepare_pdf(document, stop, layout=None):
    if not document or len(document) > MAX_DOCUMENT_BYTES:
        raise PreparationError("Document is empty or exceeds the preparation limit")
    try:
        account = pwd.getpwnam("samsung-docs")
        with _workspace() as root:
            source = root / ("source.pdf" if layout else "input.docx")
            source.write_bytes(document)
            source.chmod(0o400)
            os.chown(source, account.pw_uid, account.pw_gid)
            os.chown(root, account.pw_uid, account.pw_gid)
            if layout:
                (root / "layout").write_text(layout, encoding="ascii")
                os.chown(root / "layout", account.pw_uid, account.pw_gid)
                code = _run_isolated(root, account, stop, "--layout")
            else:
                code = _run_isolated(root, account, stop)
            if code == Failure.CONFINEMENT:
                raise PreparationError("Document preparation is unavailable", code)
            if code:
                raise PreparationError("Document could not be prepared", code)
            pdf = _read_regular(root / "input.pdf", MAX_DOCUMENT_BYTES)
            if not pdf.startswith(b"%PDF-"):
                raise ValueError("Invalid worker PDF")
            return pdf
    except PreparationError:
        raise
    except subprocess.TimeoutExpired:
        raise PreparationError("Document preparation timed out", Failure.TIMEOUT) from None
    except (OSError, KeyError, ValueError):
        raise PreparationError("Document preparation is unavailable") from None


def _validate_pdf_info(data):
    pages = re.findall(rb"(?m)^Pages:[ \t]*([^\r\n]*)\r?$", data)
    encrypted = re.findall(rb"(?m)^Encrypted:[ \t]+([^\r\n]+)\r?$", data)
    if (len(pages) != 1 or not re.fullmatch(rb"[1-9][0-9]{0,2}", pages[0])
            or encrypted != [b"no"] or int(pages[0]) > MAX_PAGES):
        raise ValueError("Invalid document page count or protection")
    return int(pages[0])


def _validate_png(data):
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("Invalid preview")
    offset = 8
    header = None
    compressed = bytearray()
    ended = False
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], "big")
        end = offset + 12 + size
        if end > len(data):
            raise ValueError("Invalid preview")
        kind = data[offset + 4:offset + 8]
        body = data[offset + 8:offset + 8 + size]
        checksum = int.from_bytes(data[offset + 8 + size:end], "big")
        if zlib.crc32(kind + body) != checksum:
            raise ValueError("Invalid preview")
        if offset == 8:
            if kind != b"IHDR" or size != 13:
                raise ValueError("Invalid preview")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            if (not 0 < width <= MAX_PREVIEW_EDGE or not 0 < height <= MAX_PREVIEW_EDGE
                    or (depth, color, compression, filtering, interlace) != (8, 2, 0, 0, 0)):
                raise ValueError("Invalid preview")
            header = (width, height)
        elif kind == b"IHDR":
            raise ValueError("Invalid preview")
        elif kind == b"IDAT":
            compressed.extend(body)
        elif kind == b"IEND":
            if size or end != len(data):
                raise ValueError("Invalid preview")
            ended = True
            break
        elif kind[0] & 32 == 0:
            raise ValueError("Invalid preview")
        offset = end
    if not ended or not header or not compressed:
        raise ValueError("Invalid preview")
    width, height = header
    row_size = width * 3 + 1
    expected = row_size * height
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(compressed, expected + 1)
    except zlib.error:
        raise ValueError("Invalid preview") from None
    if (len(pixels) != expected or not decoder.eof or decoder.unused_data
            or decoder.unconsumed_tail
            or any(pixels[row * row_size] > 4 for row in range(height))):
        raise ValueError("Invalid preview")


def _validate_png_header(data):
    if (len(data) < 33 or not data.startswith(PNG_SIGNATURE)
            or data[8:16] != b"\x00\x00\x00\rIHDR"):
        raise ValueError("Invalid preview")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", data[16:29]
    )
    if (not 0 < width <= MAX_PREVIEW_EDGE or not 0 < height <= MAX_PREVIEW_EDGE
            or (depth, color, compression, filtering, interlace) != (8, 2, 0, 0, 0)
            or zlib.crc32(data[12:29]) != int.from_bytes(data[29:33], "big")):
        raise ValueError("Invalid preview")


def render_preview(document: bytes, page: int, *, stop=None) -> tuple[bytes, int]:
    if (not document or len(document) > MAX_DOCUMENT_BYTES
            or not document.startswith(b"%PDF-")
            or type(page) is not int or not 1 <= page <= MAX_PAGES):
        raise PreparationError("Invalid preview request")
    try:
        account = pwd.getpwnam("samsung-docs")
        with _workspace() as root:
            source = root / "input.pdf"
            source.write_bytes(document)
            source.chmod(0o400)
            os.chown(source, account.pw_uid, account.pw_gid)
            (root / "page").write_text(str(page), encoding="ascii")
            os.chown(root / "page", account.pw_uid, account.pw_gid)
            os.chown(root, account.pw_uid, account.pw_gid)
            code = _run_isolated(root, account, stop, "--preview")
            if code == Failure.CONFINEMENT:
                raise PreparationError("Document preview is unavailable", code)
            if code:
                raise PreparationError("Document could not be previewed", code)
            count = _validate_pdf_info(_read_regular(root / "info", 16 * 1024))
            if page > count:
                raise ValueError("Invalid preview page")
            png = _read_regular(root / "preview.png", MAX_PREVIEW_BYTES)
            _validate_png_header(png)
            return png, count
    except PreparationError:
        raise
    except subprocess.TimeoutExpired:
        raise PreparationError("Document preview timed out", Failure.TIMEOUT) from None
    except (OSError, KeyError, ValueError):
        raise PreparationError("Document preview is unavailable") from None


def _preview_child(root):
    from worker_sandbox import confine

    try:
        confine(root)
    except (OSError, ValueError):
        return Failure.CONFINEMENT
    stage = Failure.VALIDATION
    try:
        page_data = _read_regular(root / "page", 3)
        if not re.fullmatch(rb"[1-9][0-9]{0,2}", page_data):
            return stage
        page = int(page_data)
        pdf = root / "input.pdf"
        stage = Failure.PDFINFO
        with (root / "info").open("xb") as output:
            subprocess.run(
                [PDFINFO, "-f", "1", "-l", "1", str(pdf)], check=True,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            )
        count = _validate_pdf_info(_read_regular(root / "info", 16 * 1024))
        if page > count:
            return Failure.VALIDATION
        stage = Failure.RENDER
        subprocess.run(
            [PDFTOPPM, "-f", str(page), "-l", str(page), "-singlefile", "-scale-to",
             str(MAX_PREVIEW_EDGE), "-png", str(pdf), str(root / "preview")],
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _validate_png(_read_regular(root / "preview.png", MAX_PREVIEW_BYTES))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return stage


def _export_pdf(root, profile, source):
    # Start Writer directly: the shell/oosplash launcher expects a normal
    # system environment. Handle its first-profile restart request ourselves.
    args = [WRITER, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
            "--nodefault", "--nolockcheck", "--convert-to", "pdf:writer_pdf_Export",
            "--outdir", str(root), str(source)]
    env = dict(os.environ, SAL_DISABLE_JAVA="1", LD_LIBRARY_PATH=str(OFFICE),
               URE_BOOTSTRAP=(OFFICE / "fundamentalrc").as_uri())
    for attempt in range(2):
        try:
            # The parent discards stderr except during the synthetic image test.
            subprocess.run(args, cwd=OFFICE, env=env, check=True, stdin=subprocess.DEVNULL,
                           stdout=sys.stderr, stderr=None)
            return
        except subprocess.CalledProcessError as exc:
            if attempt or exc.returncode != 81:
                raise


def _convert_child(root):
    # Import project code before restricting filesystem reads to the workdir,
    # runtime libraries and fonts. Do not look at the document until confined.
    from docx import validate_docx
    from worker_sandbox import confine

    try:
        confine(root)
    except (OSError, ValueError):
        return Failure.CONFINEMENT
    stage = Failure.VALIDATION
    try:
        source = root / "input.docx"
        validate_docx(source)
        stage = Failure.WRITER
        profile = root / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(_PROFILE, encoding="utf-8")
        _export_pdf(root, profile, source)
        pdf = root / "input.pdf"
        if not _read_regular(pdf, MAX_DOCUMENT_BYTES).startswith(b"%PDF-"):
            return stage
        stage = Failure.PDFINFO
        info = root / "info"
        with info.open("xb") as output:
            subprocess.run(
                [PDFINFO, "-f", "1", "-l", "1", str(pdf)], check=True,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            )
        _validate_pdf_info(_read_regular(info, 16 * 1024))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"prepare: {stage.name.lower()} {type(exc).__name__} "
              f"exit={getattr(exc, 'returncode', None)} errno={getattr(exc, 'errno', None)}",
              file=sys.stderr)
        return stage


def _layout_child(root):
    from pdf_layout import transform
    from worker_sandbox import confine

    try:
        confine(root)
    except (OSError, ValueError):
        return Failure.CONFINEMENT
    try:
        transform(root / "source.pdf", root / "input.pdf", _read_regular(root / "layout", 512).decode("ascii"))
        return 0
    except Exception:
        return Failure.LAYOUT


if __name__ == "__main__":
    if os.environ.get("SAMSUNG_ISOLATION") == "chroot":
        os.chdir("/work")
    if sys.argv[1:] == ["--probe"]:
        from worker_sandbox import confine
        try:
            confine(Path.cwd(), probe=True)
        except (OSError, ValueError):
            sys.exit(Failure.CONFINEMENT)
        sys.exit(0)
    if sys.argv[1:] == ["--layout"]:
        sys.exit(_layout_child(Path.cwd()))
    if sys.argv[1:] == ["--docx"]:
        sys.exit(_convert_child(Path.cwd()))
    if sys.argv[1:] == ["--preview"]:
        sys.exit(_preview_child(Path.cwd()))
    sys.exit(Failure.WORKER)
