"""Local, disposable Office conversion. This module cannot submit a print job."""

import os
from pathlib import Path
import pwd
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

from prepare_protocol import MAX_DOCUMENT_BYTES

MAX_PAGES = 100
WORKER_TIMEOUT = 35
WRITER = "/usr/bin/soffice"
PDFINFO = "/usr/bin/pdfinfo"
_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  </item>
</oor:items>
"""


class PreparationError(Exception):
    """A fixed, safe failure suitable for reporting without document details."""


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


def _run_isolated(root, account, stop):
    env = {
        "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(root),
        "TMPDIR": str(root), "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_CONFIG_HOME": str(root / "config"), "XDG_RUNTIME_DIR": str(root),
        "SAL_USE_VCLPLUGIN": "svp",
    }
    proc = subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--docx"],
        cwd=root, env=env, user=account.pw_uid, group=account.pw_gid, extra_groups=[],
        start_new_session=True, umask=0o077, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
                continue
    finally:
        # Also terminate any converter helper left behind by a crash/timeout.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def convert_docx(document: bytes, *, stop=None) -> bytes:
    if not document or len(document) > MAX_DOCUMENT_BYTES:
        raise PreparationError("Document is empty or exceeds the preparation limit")
    try:
        account = pwd.getpwnam("samsung-docs")
        with tempfile.TemporaryDirectory(prefix="samsung-docx-", dir="/tmp") as name:
            root = Path(name)
            source = root / "input.docx"
            source.write_bytes(document)
            source.chmod(0o400)
            os.chown(source, account.pw_uid, account.pw_gid)
            os.chown(root, account.pw_uid, account.pw_gid)
            code = _run_isolated(root, account, stop)
            if code == 2:
                raise PreparationError("Document preparation is unavailable")
            if code:
                raise PreparationError("DOCX could not be converted to PDF")
            pdf = _read_regular(root / "input.pdf", MAX_DOCUMENT_BYTES)
            if not pdf.startswith(b"%PDF-"):
                raise ValueError("Invalid worker PDF")
            return pdf
    except PreparationError:
        raise
    except subprocess.TimeoutExpired:
        raise PreparationError("Document preparation timed out") from None
    except (OSError, KeyError, ValueError):
        raise PreparationError("Document preparation is unavailable") from None


def _validate_pdf_info(data):
    pages = re.search(rb"(?m)^Pages:[ \t]+([1-9][0-9]{0,2})\r?$", data)
    encrypted = re.search(rb"(?m)^Encrypted:[ \t]+no\r?$", data)
    if not pages or not encrypted or int(pages[1]) > MAX_PAGES:
        raise ValueError("Invalid document page count or protection")
    return int(pages[1])


def _convert_child(root):
    # Import project code before restricting filesystem reads to the workdir,
    # runtime libraries and fonts. Do not look at the document until confined.
    from docx import validate_docx
    from worker_sandbox import confine

    try:
        confine(root)
    except (OSError, ValueError):
        return 2
    try:
        source = root / "input.docx"
        validate_docx(source)
        profile = root / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(_PROFILE, encoding="utf-8")
        subprocess.run(
            [WRITER, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
             "--nodefault", "--nolockcheck", "--convert-to", "pdf:writer_pdf_Export",
             "--outdir", str(root), str(source)],
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        pdf = root / "input.pdf"
        if not _read_regular(pdf, MAX_DOCUMENT_BYTES).startswith(b"%PDF-"):
            return 1
        info = root / "info"
        with info.open("xb") as output:
            subprocess.run(
                [PDFINFO, "-f", "1", "-l", "1", str(pdf)], check=True,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            )
        _validate_pdf_info(_read_regular(info, 16 * 1024))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1


if __name__ == "__main__":
    sys.exit(_convert_child(Path.cwd()) if sys.argv[1:] == ["--docx"] else 2)
