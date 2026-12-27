"""Private, local state. Readers see either the old file or the new file."""
import hashlib
import json
import os
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path


def data_home():
    base = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_DATA_HOME")
    default = Path(base) if base else Path.home() / ".local/share"
    path = Path(os.environ.get("ASSURANCE_HOME", default / "hekswerk-assured")).expanduser()
    if not path.is_absolute():
        raise ValueError("ASSURANCE_HOME must be absolute")
    return path.resolve()


def digest(value):
    if isinstance(value, str):
        value = value.encode("utf8", "surrogatepass")
    return hashlib.sha256(value).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def patiently(action, *args):
    """Windows refuses to open, replace or delete a file another process has open.

    Hooks read each other's records without a lock, an instant at a time.
    """
    deadline = time.monotonic() + 2
    while True:
        try:
            return action(*args)
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def remove(path):
    patiently(path.unlink, True)


def read(path, default=None):
    try:
        return json.loads(patiently(path.read_bytes), object_pairs_hook=unique)
    except FileNotFoundError:
        return default


def atomic(path, content, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".assured-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        patiently(os.replace, tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def locked(path):
    """Short, non-waiting process lock. Kernel releases it even on a crash."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except PermissionError as error:  # How Windows reports a taken lock.
                raise BlockingIOError(*error.args) from None
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@contextmanager
def session_lock(path, *, wait):
    """Wait only for acquisition. Never retry work done inside the lock."""
    deadline = time.monotonic() + 15
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(locked(path.with_suffix(".lock")))
                break
            except BlockingIOError:
                if not wait or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
        yield


def preferences(home):
    settings = read(home / "preferences.json", {})
    return {"enabled": True, "policy": "standard", "exclude": [], **settings}
