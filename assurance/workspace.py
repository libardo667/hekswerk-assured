"""Read-only workspace snapshots. Never invoke a build, pager, filter or project hook."""
import hashlib
import os
import threading
from pathlib import Path
import stat
import subprocess
import time

from .storage import digest, encode

SKIP = {".git", ".hg", ".svn", ".venv", "node_modules", "__pycache__", ".tox"}
MAX_FILES = 60000
MAX_BYTES = 512 * 1024**2


def has_git(root):
    marker = root / ".git"
    return not marker.is_symlink() and (marker.is_file() or (marker / "HEAD").is_file())


def discover(cwd):
    path = Path(cwd)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("missing workspace")
    path = path.resolve()
    for parent in (path, *path.parents):
        if has_git(parent):
            path = parent
            break
    if path == path.parent or path == Path.home().resolve():
        raise ValueError("refusing a filesystem or home root")
    return path


def git(root, executable, *args, read_excludes=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1", GIT_PAGER="")
    if not read_excludes:
        env["GIT_CONFIG_GLOBAL"] = os.devnull
    command = [executable, "--no-pager",
               "--work-tree=" + str(root), "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=" + os.devnull, "-c", "core.untrackedCache=false", *args]
    with subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        timer = threading.Timer(4, child.kill)
        timer.start()
        try:
            output = child.stdout.read(16 * 1024**2 + 1)
            if len(output) > 16 * 1024**2:
                child.kill()
                raise ValueError("Git inventory too large")
            code = child.wait()
        finally:
            timer.cancel()
    if code:
        if code == 1 and (args[0] == "rev-parse" or read_excludes):  # unborn branch or unset key
            return b""
        raise ValueError("Git inventory failed")
    return output


def inventory(root, executable, deadline, depth=0):
    if has_git(root):
        if not executable or not Path(executable).is_absolute():
            raise ValueError("Git unavailable at install")
        index = git(root, executable, "ls-files", "-z", "--stage")
        # Ask Git only for the effective ignore file, including user config.
        # Keep global execution settings out of the inventory commands.
        excludes = git(root, executable, "config", "-z", "--path", "--get",
                       "core.excludesFile", read_excludes=True)
        override = ["-c", "core.excludesFile=" + os.fsdecode(excludes.removesuffix(b"\0"))] if excludes else []
        others = git(root, executable, *override, "ls-files", "-z", "--others", "--exclude-standard")
        if index.count(b"\0") + others.count(b"\0") > MAX_FILES:
            raise ValueError("file limit")
        head = git(root, executable, "rev-parse", "--verify", "--quiet", "--end-of-options", "HEAD")
        entries = {}
        for record in index.split(b"\0"):
            if record:
                meta, name = record.split(b"\t", 1)
                name = os.fsdecode(name)
                entries[name] = entries.get(name, "") + meta.decode("ascii")
        entries.update((os.fsdecode(n), "") for n in others.split(b"\0") if n)
        # Git reports embedded repositories as a directory or gitlink. Include
        # their own index and HEAD without following links outside this root.
        for name, metadata in list(entries.items()):
            if not (name.endswith("/") or metadata.startswith("160000 ")):
                continue
            nested = safe(root, name)
            if nested.is_symlink() or not nested.is_dir() or not has_git(nested):
                continue
            if time.monotonic() > deadline:
                raise ValueError("snapshot time limit")
            if depth >= 3:
                raise ValueError("nested repository limit")
            children, tip = inventory(nested, executable, deadline, depth + 1)
            entries[name] += tip
            entries.update((name.rstrip("/") + "/" + key, value) for key, value in children.items())
            if len(entries) > MAX_FILES:
                raise ValueError("file limit")
        return entries, head.strip().decode("ascii")
    entries = {}
    def fail(error):
        raise error
    start = time.monotonic()
    for folder, dirs, names in os.walk(root, onerror=fail, followlinks=False):
        if time.monotonic() - start > 10:
            raise ValueError("snapshot time limit")
        base = Path(folder)
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in names + [d for d in dirs if (base / d).is_symlink()]:
            entries[(base / name).relative_to(root).as_posix()] = ""
        if len(entries) > MAX_FILES:
            raise ValueError("file limit")
    return entries, ""


def safe(root, name):
    rel = Path(name)
    if rel.anchor or ".." in rel.parts:
        raise ValueError("unsafe index path")
    path = root / rel
    if path.parent.resolve() != path.parent:
        raise ValueError("indirect parent")
    return path


def content(path, size, *, fingerprint=None):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("not a file")
        if fingerprint is None:
            return stream.read(size)
        while size:
            block = stream.read(min(size, 1024**2))
            if not block:
                break
            fingerprint.update(block)
            size -= len(block)
        if size != 1:
            raise ValueError("file changed while reading")
        return fingerprint.hexdigest()


def snapshot(root, executable, *, contents=None):
    start = time.monotonic()
    files, head = inventory(root, executable, start + 10)
    if len(files) > MAX_FILES:
        raise ValueError("file limit")
    remaining = MAX_BYTES
    plain = {}
    for name, staged in files.items():
        path = safe(root, name)
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            value = "deleted"
        else:
            if stat.S_ISLNK(info.st_mode):
                value = "link:" + digest(os.readlink(path))
            elif stat.S_ISREG(info.st_mode):
                remaining -= info.st_size
                if remaining < 0:
                    raise ValueError("snapshot byte limit")
                data = content(path, info.st_size + 1, fingerprint=hashlib.sha256())
                if path.lstat().st_mtime_ns != info.st_mtime_ns:
                    raise ValueError("file changed while reading")
                if contents is not None:
                    contents[digest(str(path))] = data
                value = str(info.st_mode & 0o111) + data
            else:
                value = "special"
        files[name] = digest(staged + "|" + value)
        if value == "special" and not has_git(path):
            value += staged  # A submodule that is not checked out. Its revision is all there is.
        if value != "deleted":
            plain[name.rstrip("/")] = value
        if time.monotonic() - start > 12:
            raise ValueError("snapshot time limit")
    # The id also covers the index and revision. The content is only what the files say.
    return {"files": files, "head": head, "id": digest(encode([head, files])), "content": digest(encode(plain))}


def same(before, after):
    """Whether the files read the same. Staging or committing them changes nothing to review."""
    return before["id"] == after["id"] or before.get("content") == after["content"]


def changes(before, after):
    left, right = before["files"], after["files"]
    return sorted(p for p in left.keys() | right.keys() if left.get(p) != right.get(p))
