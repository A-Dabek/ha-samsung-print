"""Confinement applied only inside the disposable document worker."""

import ctypes
import errno
import os
import resource
import socket


_PATH_RULE = 1
_CREATE_VERSION = 1
_PR_SET_NO_NEW_PRIVS = 38
_EXECUTE, _READ_FILE, _READ_DIR = 1, 4, 8
_READ = _READ_FILE | _READ_DIR
_ALLOW = 0x7FFF0000
_DENY = 0x00050000 | errno.EPERM
_CMP_NE = 1


class _Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class _Path(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class _Compare(ctypes.Structure):
    _fields_ = [
        ("arg", ctypes.c_uint), ("op", ctypes.c_int),
        ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64),
    ]


def _checked(result):
    if result < 0:
        raise OSError(ctypes.get_errno() or -result)
    return result


def _filesystem(libc, directory):
    if os.uname().machine not in ("aarch64", "x86_64"):
        raise OSError("Unverified Linux architecture")
    create, add, restrict = map(ctypes.c_long, (444, 445, 446))
    abi = _checked(libc.syscall(create, None, ctypes.c_size_t(0), _CREATE_VERSION))
    # ABI 3 adds truncate. Do not silently run with a weaker writable-file policy.
    if abi < 3:
        raise OSError("Landlock ABI 3 is required")
    handled = (1 << (16 if abi >= 5 else 15)) - 1
    ruleset = _Ruleset(handled)
    fd = _checked(libc.syscall(create, ctypes.byref(ruleset), ctypes.sizeof(ruleset), 0))
    try:
        # No /data, CUPS paths, host configuration, or shared /tmp.
        access = [
            (directory, handled & ~(_EXECUTE | (1 << 6) | (1 << 11))),
            ("/usr", _READ | _EXECUTE),
            ("/etc/fonts", _READ),
            ("/etc/libreoffice", _READ),
            ("/etc/ld.so.cache", _READ_FILE),
            ("/etc/localtime", _READ_FILE),
            ("/dev/random", _READ_FILE),
            ("/dev/urandom", _READ_FILE),
            ("/dev/null", _READ_FILE | (1 << 1)),
        ]
        for path, rights in access:
            if not os.path.exists(path):
                continue
            parent_fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = _Path(rights, parent_fd)
                _checked(libc.syscall(add, fd, _PATH_RULE, ctypes.byref(rule), 0))
            finally:
                os.close(parent_fd)
        _checked(libc.syscall(restrict, fd, 0))
    finally:
        os.close(fd)


def _syscalls(seccomp):
    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
        ctypes.POINTER(_Compare),
    ]
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.restype = None
    ctx = seccomp.seccomp_init(_ALLOW)
    if not ctx:
        raise OSError("Unable to initialize document worker filter")
    try:
        # LibreOffice uses local IPC. No IP/packet/netlink sockets, no io_uring
        # alternative to socket/open, and no new kernel namespaces.
        unix_only = _Compare(0, _CMP_NE, socket.AF_UNIX, 0)
        for name in (b"socket", b"socketpair"):
            call = _checked(seccomp.seccomp_syscall_resolve_name(name))
            _checked(seccomp.seccomp_rule_add_array(ctx, _DENY, call, 1, ctypes.byref(unix_only)))
        for name in (
            b"connect", b"setsid", b"setpgid", b"io_uring_setup",
            b"io_uring_enter", b"io_uring_register", b"unshare", b"setns",
        ):
            call = _checked(seccomp.seccomp_syscall_resolve_name(name))
            _checked(seccomp.seccomp_rule_add_array(ctx, _DENY, call, 0, None))
        _checked(seccomp.seccomp_load(ctx))
    finally:
        seccomp.seccomp_release(ctx)


def confine(directory, *, probe=False):
    stage = "identity"
    try:
        if os.geteuid() == 0:
            raise OSError("Document worker must not be root")
        stage = "libraries"
        libc = ctypes.CDLL(None, use_errno=True)
        seccomp = ctypes.CDLL("libseccomp.so.2", use_errno=True)
        stage = "no-new-privileges"
        _checked(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
        if os.environ.get("SAMSUNG_ISOLATION") == "chroot":
            stage = "chroot"
            if (str(directory) != "/work" or os.stat("/.samsung-root").st_uid != 0
                    or os.path.exists("/data") or os.path.exists("/proc")):
                raise OSError("Invalid document root")
        else:
            stage = "landlock"
            _filesystem(libc, directory)
        stage = "seccomp"
        _syscalls(seccomp)
        stage = "limits"
        _limits()
    except (OSError, ValueError) as exc:
        if probe:
            print(f"prepare: confinement stage={stage} errno={getattr(exc, 'errno', None)}", flush=True)
        raise


def _limits():
    for limit, value in (
        (resource.RLIMIT_AS, 1024**3),
        (resource.RLIMIT_CPU, 25),
        (resource.RLIMIT_FSIZE, 32 * 1024**2),
        (resource.RLIMIT_NOFILE, 128),
        (resource.RLIMIT_NPROC, 64),
        (resource.RLIMIT_CORE, 0),
    ):
        _, hard = resource.getrlimit(limit)
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        resource.setrlimit(limit, (value, value))
    os.umask(0o077)
