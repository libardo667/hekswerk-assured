"""One disposable Linux measurement. No shell, host fallback or reference answers."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

MIB = 1024**2
BWRAP = Path("/usr/bin/bwrap")
PYTHON = Path("/usr/bin/python3")

# Trusted bootstrap runs before the first byte of either the check or the export
# is interpreted. Only its text and byte counts appear in host process listings.
_BOOT = r'''
import ctypes as c
import errno, resource, sys

for key, value in (
    (resource.RLIMIT_AS, 256 << 20), (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_CPU, int(sys.argv[1])), (resource.RLIMIT_NOFILE, 64),
    (resource.RLIMIT_FSIZE, 8 << 20), (resource.RLIMIT_NPROC, 0),
):
    resource.setrlimit(key, (value, value))

# A private network namespace alone does not isolate all address families.
# No fork, threads, exec, kernel keyrings or async submission via io_uring.
class Comparison(c.Structure):
    _fields_ = [('arg', c.c_uint), ('op', c.c_int), ('a', c.c_uint64), ('b', c.c_uint64)]

lib = c.CDLL("libseccomp.so.2")
lib.seccomp_init.restype = c.c_void_p
ctx = c.c_void_p(lib.seccomp_init(0x7fff0000))  # SCMP_ACT_ALLOW
if not ctx:
    raise RuntimeError("no filter")
for name in b"""fork vfork clone clone3 execve execveat unshare setns mount
    keyctl add_key request_key perf_event_open ptrace bpf io_uring_setup
    io_uring_enter io_uring_register memfd_create userfaultfd socket""".split():
    number = lib.seccomp_syscall_resolve_name(name)
    if number == -1:
        raise RuntimeError("unknown syscall")
    # SCMP_CMP_NE, AF_INET. Ordinary IPv4 sockets stay inside the namespace.
    args = Comparison(0, 1, 2, 0) if name == b"socket" else None
    if lib.seccomp_rule_add_array(ctx, 0x50000 | errno.EPERM, number,
                                 int(args is not None), c.byref(args) if args else None):
        raise RuntimeError("filter rule failed")
if lib.seccomp_load(ctx):
    raise RuntimeError("filter load failed")
lib.seccomp_release(ctx)
sys.path.append("/work")
size = int(sys.argv[2])
sys.argv = ["<measurement>"]
exec(compile(sys.stdin.buffer.read(size), "<measurement>", "exec"),
     {"__name__": "__main__"})
'''


def _command(work, seconds, size):
    if sys.platform != "linux" or not BWRAP.is_file() or os.geteuid() == 0:
        raise ValueError("sandbox requires unprivileged Linux with /usr/bin/bwrap")
    arch = getattr(sys.implementation, "_multiarch", "")
    loaders = {"x86_64-linux-gnu": "/lib64/ld-linux-x86-64.so.2",
               "aarch64-linux-gnu": "/lib/ld-linux-aarch64.so.1"}
    runtime = PYTHON.resolve()
    if (arch not in loaders or runtime.parent != PYTHON.parent or
            not re.fullmatch(r"python3\.\d+", runtime.name) or int(runtime.suffix[1:]) < 11):
        raise ValueError("unsupported Linux Python layout")
    stdlib = Path("/usr/lib") / runtime.name
    libs = stdlib.parent / arch
    if any((stdlib / d).exists() for d in ("site-packages", "dist-packages")):
        raise ValueError("sandbox requires separate system packages")
    argv = [str(BWRAP), "--unshare-all", "--unshare-user", "--disable-userns",
            "--cap-drop", "ALL", "--new-session", "--die-with-parent",
            "--clearenv", "--hostname", "measurement",
            "--ro-bind", str(runtime), str(PYTHON),
            "--ro-bind", str(stdlib), str(stdlib)]
    # Only the native dependencies of the system runtime are in scope.
    # No /proc, /dev tree, host home, project mount, /etc or /usr/local.
    for pattern in ("libc", "libm", "libz", "libexpat", "libffi", "libseccomp",
                    "libsqlite3", "libcrypto", "libssl", "libbz2", "liblzma",
                    "libuuid", "libmpdec", "libgcc_s", "libstdc++", "libdl",
                    "libpthread", "librt", "lib" + runtime.name):
        for library in sorted(libs.glob(pattern + ".so.*")):
            if library.is_file() and library.resolve().parent == libs:
                argv += ["--ro-bind", str(library), str(library)]
    loader = loaders[arch]
    argv += ["--ro-bind", loader, loader,
             "--size", str(16 * MIB), "--tmpfs", "/tmp",
             "--ro-bind", str(work), "/work", "--remount-ro", "/", "--chdir", "/work",
             "--", str(PYTHON), "-I", "-S", "-B", "-c", _BOOT, str(seconds), str(size)]
    return argv


def _export(work, files):
    if type(files) is not dict or len(files) > 4096:
        raise ValueError("invalid sandbox export")
    budget = 64 * MIB
    for name, data in files.items():
        if (type(name) is not str or len(name) > 1024 or not name.isprintable() or "\\" in name
                or ":" in name or type(data) is not bytes
                or any(not p or p.startswith(".") for p in name.split("/"))):
            raise ValueError("unsafe sandbox export")
        budget -= len(data)
        if budget < 0:
            raise ValueError("sandbox export too large")
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)


def _observe(command, payload, seconds):
    # Anonymous files keep output bounded by RLIMIT_FSIZE even on cancellation.
    with tempfile.TemporaryFile(dir="/tmp") as output:
        with subprocess.Popen(command, cwd="/", env={}, stdin=subprocess.PIPE, stdout=output,
                              stderr=subprocess.DEVNULL, close_fds=True) as child:
            try:
                child.communicate(payload, timeout=seconds)
            except BaseException:
                child.kill()  # Bubblewrap --die-with-parent also kills the namespaced workload.
                raise
            if child.returncode:
                raise ValueError("sandbox setup or measurement failed (no host fallback)")
        output.seek(0)
        raw = output.read(65537)
        if len(raw) > 65536:
            raise ValueError("observation too large")
        try:
            return json.loads(raw.decode("utf8"))
        except (ValueError, RecursionError):
            raise ValueError("invalid observation JSON") from None


def preflight():
    if run({}, "import sys; print([int(sys.version_info >= (3, 11))])", [0]) != [1]:
        raise ValueError("sandbox requires system Python 3.11+")


def run(files: dict[str, bytes], program: str, inputs: list, *, seconds=10) -> list:
    """Run isolated Python with a JSON array on stdin. Require one observation per input."""
    if type(seconds) is not int or not 1 <= seconds <= 60:
        raise ValueError("invalid sandbox timeout")
    if type(program) is not str or not program.strip() or type(inputs) is not list or not inputs:
        raise ValueError("invalid sandbox input")
    try:
        code = program.encode("utf8")
        cases = json.dumps(inputs, allow_nan=False).encode("ascii")
        if len(code) > 65536 or len(cases) > MIB:
            raise ValueError("sandbox input too large")
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            work = Path(temp)
            command = _command(work, seconds, len(code))
            _export(work, files)
            values = _observe(command, code + cases, seconds)
    except subprocess.TimeoutExpired:
        raise ValueError("sandbox timed out") from None
    except (OSError, UnicodeError, RecursionError, TypeError, OverflowError):
        raise ValueError("sandbox unavailable or invalid input") from None
    if (type(values) is not list or len(values) != len(inputs) or
            any(type(v) not in (int, str, bool) for v in values)):
        raise ValueError("expected one integer, string or boolean per case")
    return values
