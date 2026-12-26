"""Opt-in Linux process evidence. Never attach, trust a PID, or execute a hook payload."""
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time

from . import attribution, scope
from .storage import atomic, digest, encode, preferences, read, session_lock

TRACER = Path("/usr/bin/strace")
TAG = re.compile(r"[0-9a-f]{24}")
RECEIPT = re.compile(r"(?m)^assured-trace-([0-9a-f]{32})[ \t]*\r?$")
WINDOW = 300
CAP = 32
# -xx escapes every path byte. Parse only complete, successful, positive writes.
WRITE = re.compile(rb"\d+\s+(\d+)\.(\d{9}) (?:write|writev|pwrite64|pwritev|pwritev2)\(\d+<((?:\\x[0-9a-f]{2})+)>, .*\)\s+= [1-9]\d*\n")


def collect(argv, roots):
    """Stream descriptor metadata through a private pipe, separate from the child's output."""
    found = {}
    overflow = threading.Event()
    reader, writer = os.pipe()

    def drain():
        with os.fdopen(reader, "rb") as stream:
            while line := stream.readline(65536):
                if not line.endswith(b"\n"):
                    overflow.set()
                if overflow.is_set():
                    continue
                match = WRITE.fullmatch(line)
                if match:
                    raw = bytes.fromhex(match[3].replace(b"\\x", b"").decode("ascii"))
                    path = Path(os.fsdecode(raw))
                    if (path.is_absolute() and ".." not in path.parts
                            and any(path.is_relative_to(root) for root in roots)):
                        stamp = int(match[1]) * 10**9 + int(match[2])
                        found[path] = max(stamp, found.get(path, 0))
                        if len(found) > attribution.LIMIT:
                            overflow.set()

    thread = threading.Thread(target=drain)
    thread.start()
    try:
        # Keep the pipe descriptors out of the traced tree. Never mix program stderr
        # with trace records. No file data or raw syscall log goes to disk.
        result = subprocess.run([str(TRACER), "-f", "-qq", "-s", "0", "-y", "-xx",
                                 "--absolute-timestamps=unix,ns",
                                 "-e", "trace=write,pwrite64,writev,pwritev,pwritev2",
                                 "-e", "status=successful", "-o", f"/proc/{os.getpid()}/fd/{writer}",
                                 "--", *argv])
    finally:
        os.close(writer)
        thread.join()
    if overflow.is_set():
        print("assurance: trace limit exceeded, attribution unavailable", file=sys.stderr)
        found.clear()
    return result.returncode, found


def configure_turn(state, roots, prefs, event):
    if sys.platform != "linux" or state.get("isolated"):
        return
    selected = [str(p) for p in roots if str(p) in prefs.get("trace", [])]
    if selected:
        state["trace"] = dict(tag=secrets.token_hex(12), roots=selected,
                              session=digest(encode([state["provider"], event.session]))[:12])


def file(home, tag):
    if not TAG.fullmatch(tag):
        raise ValueError("invalid trace handle")
    return home / "sessions" / (tag + ".trace")


def forget(home, state):
    if state and "trace" in state:
        file(home, state["trace"]["tag"]).unlink(missing_ok=True)


def signature(cwd, argv):
    return digest(encode([str(cwd), argv]))


def request(event, tag):
    if not event.command.startswith(f"assurance trace {tag} -- "):
        return None
    try:
        words = shlex.split(event.command)
    except ValueError:
        return None
    if len(words) < 5 or shlex.join(words) != event.command:
        return None
    cwd = scope.locate(Path.home(), event.cwd, event.tool_cwd).resolve()
    return signature(cwd, words[4:])


def arm(home, path, state, event):
    """Only a live PreToolUse hook may register an invocation. No argv is retained."""
    if "trace" not in state:
        return
    tag = state["trace"]["tag"]
    key = request(event, tag)
    if not key:
        return
    dest = file(home, tag)
    book = read(dest, {"session":path.stem, "armed":[], "ready":{}})
    now = time.time()
    book["armed"] = [row for row in book["armed"] if now - row[1] < WINDOW]
    if len(book["armed"]) < CAP:
        book["armed"].append([key, now])
        atomic(dest, encode(book))


def binding(home, path, tag):
    from . import installation, lifecycle

    state = lifecycle.load(path)
    config = read(home / "install.json", {})
    prefs = preferences(home)
    if (not state or state["status"] != "tracking" or state.get("isolated")
            or state.get("trace", {}).get("tag") != tag
            or state["generation"] != read(path.with_suffix(".current"))
            or state["generation"] in (read(path.with_suffix(".cancel")), read(path.with_suffix(".lost")))
            or state["provider"] not in config.get("providers", {})
            or state["build"] != config.get("archive") or state["build"] != digest(installation.package())
            or state["preferences"] != digest(encode([prefs,read(home / "epoch")]))
            or time.time() - state["started"] > lifecycle.TTL):
        raise ValueError("inactive trace handle")
    roots = [Path(p) for p in state["trace"]["roots"]]
    for root in roots:
        if (str(root) not in prefs.get("trace", ()) or
                not attribution.eligible(Path.home().resolve(), root, home, prefs)
                or attribution.identity(root) != prefs["observe"].get(str(root))):
            raise ValueError("inactive trace checkout")
    return roots


def run(home, tag, argv):
    """A foreground launcher. The caller supplies its own command under normal permissions."""
    if sys.platform != "linux" or not argv:
        raise ValueError("trace requires Linux and a command")
    dest = file(home, tag)
    session = read(dest, {}).get("session", "")
    if not re.fullmatch(r"[a-f0-9]{64}", session):
        raise ValueError("no matching native pre-tool request")
    path = dest.with_name(session + ".json")
    key = signature(Path.cwd(), argv)
    with session_lock(path, wait=True):
        roots = binding(home, path, tag)
        book = read(dest)
        permit = next((row for row in book["armed"]
                       if row[0] == key and 0 <= time.time()-row[1] < WINDOW), None)
        if permit is None:
            raise ValueError("missing or expired pre-tool request for this command and directory")
        book["armed"].remove(permit)
        atomic(dest, encode(book))
    status, paths = collect(argv, roots)
    if status or not paths:
        return status if status >= 0 else 128 - status
    nonce = secrets.token_hex(16)
    try:
        with session_lock(path, wait=True):
            binding(home, path, tag)
            book = read(dest)
            if len(book["ready"]) >= CAP:
                raise ValueError("receipt limit")
            # A different session may have started while this script was running.
            written = [digest(str(root)) for root in roots if any(p.is_relative_to(root) for p in paths)]
            book["ready"][nonce] = [key, {digest(str(p)):t for p,t in paths.items()}, written]
            atomic(dest, encode(book))
    except (ValueError, OSError, TypeError, KeyError, RuntimeError):
        # The command already ran. Do not invite a second execution on evidence loss.
        print("assurance: command finished, session evidence unavailable", file=sys.stderr)
        return status
    print("\nassured-trace-" + nonce)
    return status


def accept(home, epoch, state, event):
    """Join the one-use receipt with the host's own session and turn, never with a claimed PID."""
    if event.failed or "trace" not in state:
        return
    link = state["trace"]
    key = request(event, link["tag"])
    matches = RECEIPT.findall(event.output)
    if not key or len(matches) != 1:
        return
    dest = file(home, link["tag"])
    book = read(dest, {})
    row = book.get("ready", {}).get(matches[0])
    if not row or row[0] != key:
        return
    del book["ready"][matches[0]]
    atomic(dest, encode(book))
    attribution.append(home, epoch, [[stamp, name, state["provider"], state["generation"]["id"],
                                      "process:" + link["session"]] for name, stamp in row[1].items()])
    if "heads" in state["baseline"]:
        base = Path.home().resolve()
        for name in state["baseline"]["heads"]:
            if digest(str(base/name)) in row[2]:
                scope.work_in(state, name)
        return True
